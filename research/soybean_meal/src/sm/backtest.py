"""期货逐日事件回测（日频信号，次日开盘成交）。

口径（与策略信号严格一致）：
    - 模型在 T 日收盘前（默认 14:45，回测以 T 日收盘价近似）给出 target[T]；
    - 回测在 T+1 日开盘按 target[T] 调仓（保守口径，避免收盘信号当日成交的乐观偏差）；
    - 1 手固定手数；单边手续费 = 费率×成交额 + 固定费用；单边滑点 = slippage_ticks×最小跳动；
    - 保证金不足时拒绝开仓；收盘权益低于维持保证金 85% 时强制平仓（强平）；
    - 被拒/强平后，同一方向的信号不会立刻重复尝试（blocked），直到信号反转或归零。

注意：不模拟盘中触价止损——本系统的风控是「收盘前决策」：模型在收盘信号里给出止损/离场，
次日开盘执行。这样信号、日报与回测口径完全一致，不会出现「回测里盘中止损、实盘却收盘才走」的偏差。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from .config import get


@dataclass(frozen=True)
class FuturesSpec:
    """合约与账户参数。"""

    multiplier: float = 10.0          # 合约乘数（吨/手）
    tick_size: float = 1.0            # 最小变动价位
    fee_rate_side: float = 0.000001   # 单边费率
    fee_fixed_side: float = 0.0       # 单边固定费用（元/手）
    margin_rate: float = 0.07         # 保证金率
    slippage_ticks: float = 0.5       # 单边滑点（跳）
    capital: float = 50000.0          # 初始权益
    lots: int = 1                     # 固定手数

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> "FuturesSpec":
        c = cfg.get("contract", {})
        a = cfg.get("account", {})
        return cls(
            multiplier=float(c.get("multiplier", 10)),
            tick_size=float(c.get("tick_size", 1.0)),
            fee_rate_side=float(c.get("fee_rate_side", 0.000001)),
            fee_fixed_side=float(c.get("fee_fixed_side", 0.0)),
            margin_rate=float(c.get("margin_rate", 0.07)),
            slippage_ticks=float(c.get("slippage_ticks", 0.5)),
            capital=float(a.get("capital", 50000.0)),
            lots=int(a.get("lots", 1)),
        )

    @property
    def slip_price(self) -> float:
        return self.slippage_ticks * self.tick_size

    def fee(self, price: float) -> float:
        return self.fee_rate_side * price * self.multiplier * self.lots + self.fee_fixed_side * self.lots

    def margin(self, price: float) -> float:
        return price * self.multiplier * self.margin_rate * self.lots


@dataclass
class Trade:
    direction: int
    entry_date: str
    entry_price: float
    exit_date: str
    exit_price: float
    pnl: float
    gross_pnl: float
    bars: int
    reason: str
    fees: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "direction": self.direction,
            "direction_cn": "多" if self.direction > 0 else "空",
            "entry_date": self.entry_date,
            "entry_price": round(self.entry_price, 2),
            "exit_date": self.exit_date,
            "exit_price": round(self.exit_price, 2),
            "pnl": round(self.pnl, 2),
            "gross_pnl": round(self.gross_pnl, 2),
            "bars": self.bars,
            "reason": self.reason,
            "fees": round(self.fees, 2),
        }


@dataclass
class BacktestResult:
    daily: pd.DataFrame
    trades: pd.DataFrame
    spec: FuturesSpec
    skipped_entries: int = 0
    margin_calls: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def equity(self) -> pd.Series:
        return pd.Series(self.daily["equity"].to_numpy(), index=self.daily["date"], name="equity")

    @property
    def dates(self) -> list[str]:
        return self.daily["date"].tolist()


def run_backtest(
    df: pd.DataFrame,
    targets,
    spec: FuturesSpec | None = None,
    *,
    name: str = "",
) -> BacktestResult:
    """执行逐日回测。

    参数
    ----
    df : 日线 DataFrame（date/open/high/low/close，按日期升序）
    targets : 目标仓位序列（int -1/0/1，与 df 等长，target[t] 在 t+1 开盘执行）
    spec : 合约/账户参数
    """
    spec = spec or FuturesSpec()
    if len(df) == 0:
        raise ValueError("行情为空，无法回测")
    o = pd.to_numeric(df["open"], errors="coerce").to_numpy(float)
    h = pd.to_numeric(df["high"], errors="coerce").to_numpy(float)
    l = pd.to_numeric(df["low"], errors="coerce").to_numpy(float)
    c = pd.to_numeric(df["close"], errors="coerce").to_numpy(float)
    dates = df["date"].astype(str).tolist()
    tgt = np.asarray(targets, dtype=int)
    if len(tgt) != len(df):
        raise ValueError(f"target 长度 {len(tgt)} 与行情 {len(df)} 不一致")
    if not set(np.unique(tgt).tolist()).issubset({-1, 0, 1}):
        raise ValueError("target 只能取 -1/0/1")

    n = len(df)
    cap = spec.capital
    slip = spec.slip_price
    mult = spec.multiplier
    lots = spec.lots

    realized = cap
    pos = 0
    entry_px = 0.0
    entry_i = 0
    entry_fee = 0.0
    blocked = 0
    skipped = 0
    margin_calls = 0
    trades: list[Trade] = []

    eq = np.full(n, cap, dtype=float)
    positions = np.zeros(n, dtype=int)
    desired_series = np.zeros(n, dtype=int)

    def close_position(i: int, price: float, reason: str) -> None:
        nonlocal realized, pos, entry_px, entry_fee
        exit_fee = spec.fee(price)
        gross = (price - entry_px) * mult * lots * pos
        # 入场手续费已在开仓时从 realized 扣除，这里只再扣平仓手续费，避免重复扣费。
        realized += gross - exit_fee
        trades.append(
            Trade(
                direction=pos,
                entry_date=dates[entry_i],
                entry_price=entry_px,
                exit_date=dates[i],
                exit_price=price,
                pnl=gross - entry_fee - exit_fee,  # 逐笔净盈亏含双边费用
                gross_pnl=gross,
                bars=i - entry_i,
                reason=reason,
                fees=entry_fee + exit_fee,
            )
        )
        pos = 0
        entry_px = 0.0
        entry_fee = 0.0

    for i in range(n):
        # 1) 开盘执行上一交易日收盘产生的目标仓位
        desired = int(tgt[i - 1]) if i > 0 else 0
        if blocked != 0:
            if desired == blocked:
                desired = 0
            else:
                blocked = 0
        desired_series[i] = desired
        if i > 0 and desired != pos:
            if pos != 0:
                px = o[i] - pos * slip
                close_position(i, px, "signal_exit")
            if desired != 0:
                px = o[i] + desired * slip
                fee = spec.fee(px)
                need = spec.margin(px)
                if realized - fee > need * 1.05:
                    realized -= fee
                    pos = desired
                    entry_px = px
                    entry_i = i
                    entry_fee = fee
                else:
                    skipped += 1
                    blocked = desired

        # 2) 收盘盯市
        equity = realized + (pos * (c[i] - entry_px) * mult * lots if pos else 0.0)

        # 3) 保证金不足强平（收盘价）
        if pos != 0 and equity < spec.margin(c[i]) * 0.85:
            margin_calls += 1
            px = c[i] - pos * slip
            close_position(i, px, "margin_call")
            blocked = desired if desired != pos else 0
            equity = realized

        eq[i] = equity
        positions[i] = pos

    # 4) 最后一个交易日收盘强制平仓，保证权益完整
    if pos != 0:
        px = c[-1] - pos * slip
        close_position(n - 1, px, "eod_close")
        eq[-1] = realized
        positions[-1] = 0

    daily = pd.DataFrame(
        {
            "date": dates,
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "target": desired_series,
            "position": positions,
            "equity": eq,
        }
    )
    daily["peak"] = daily["equity"].cummax()
    daily["drawdown"] = daily["equity"] / daily["peak"] - 1.0

    trades_df = pd.DataFrame([t.to_dict() for t in trades])
    if trades_df.empty:
        trades_df = pd.DataFrame(
            columns=[
                "direction", "direction_cn", "entry_date", "entry_price", "exit_date",
                "exit_price", "pnl", "gross_pnl", "bars", "reason", "fees",
            ]
        )
    return BacktestResult(
        daily=daily,
        trades=trades_df,
        spec=spec,
        skipped_entries=skipped,
        margin_calls=margin_calls,
        meta={"name": name, "bars": n, "start": dates[0], "end": dates[-1]},
    )


def buy_and_hold(df: pd.DataFrame, spec: FuturesSpec | None = None) -> BacktestResult:
    """基准：首个交易日开盘买入并持有 1 手（期末平仓）。"""
    spec = spec or FuturesSpec()
    tgt = np.ones(len(df), dtype=int)
    return run_backtest(df, tgt, spec, name="buy_and_hold")
