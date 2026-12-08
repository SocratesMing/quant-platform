"""生猪（LH）期货逐日事件回测（日频信号，T+1 开盘成交）。

口径
----
- T 日收盘产生目标仓位 target[T]（-1 / 0 / +1），T+1 日开盘执行；
- 1 手 = 16 吨；最小变动价位 5 元/吨；单边手续费 = max(费率×成交额, 最低手续费)；
- 单边滑点 = slippage_ticks × tick_size（买入向上、卖出向下，即不利方向）；
- 保证金不足时拒绝开仓（blocked 直到信号反转/归零）；收盘权益低于维持保证金 80% 时强平；
- 每日权益 = 初始本金 + 已实现净盈亏 + 浮动盈亏（浮动盈亏不计手续费，平仓时一次性扣双边费用）；
- 不模拟盘中触价止损：所有离场均来自收盘信号，T+1 开盘执行，与日报口径一致。

回测结果字段
------------
- result.equity  : DataFrame[date, equity, position, target_exec, drawdown]
- result.trades  : DataFrame[entry_date, exit_date, direction, entry_price, exit_price, lots, pnl, bars_held, exit_reason]
- result.metrics : dict(total_return, cagr, max_drawdown, sharpe, calmar, trades, win_rate, profit_factor,
                        avg_win, avg_loss, long_trades, short_trades, final_equity)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

TRADING_DAYS = 252


@dataclass(frozen=True)
class ContractSpec:
    """生猪期货合约与费用参数（默认值按大商所生猪公开口径近似）。"""

    multiplier: float = 16.0          # 合约乘数：16 吨/手
    tick_size: float = 5.0            # 最小变动价位：5 元/吨
    margin_rate: float = 0.12         # 保证金率（交易所+期货公司近似）
    fee_rate_side: float = 0.0001     # 单边手续费率（按成交额）
    fee_min_side: float = 1.0         # 单边最低手续费（元/手）
    slippage_ticks: float = 1.0       # 单边滑点（跳）

    @property
    def slip_price(self) -> float:
        return self.slippage_ticks * self.tick_size

    def fee(self, price: float, lots: int = 1) -> float:
        return max(self.fee_rate_side * price * self.multiplier * lots, self.fee_min_side * lots)

    def margin(self, price: float, lots: int = 1) -> float:
        return price * self.multiplier * self.margin_rate * lots


@dataclass
class Trade:
    entry_date: str
    exit_date: str
    direction: int
    entry_price: float
    exit_price: float
    lots: int
    pnl: float
    bars_held: int
    exit_reason: str = "signal"

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_date": self.entry_date,
            "exit_date": self.exit_date,
            "direction": self.direction,
            "entry_price": round(self.entry_price, 2),
            "exit_price": round(self.exit_price, 2),
            "lots": self.lots,
            "pnl": round(self.pnl, 2),
            "bars_held": self.bars_held,
            "exit_reason": self.exit_reason,
        }


@dataclass
class BacktestResult:
    equity: pd.DataFrame
    trades: pd.DataFrame
    metrics: dict[str, Any]
    spec: ContractSpec
    skipped_entries: int = 0
    margin_calls: int = 0
    meta: dict[str, Any] = field(default_factory=dict)


def _empty_result(spec: ContractSpec, capital: float) -> BacktestResult:
    eq = pd.DataFrame({"date": [], "equity": [], "position": [], "target_exec": [], "drawdown": []})
    return BacktestResult(
        equity=eq,
        trades=pd.DataFrame(
            columns=["entry_date", "exit_date", "direction", "entry_price", "exit_price",
                     "lots", "pnl", "bars_held", "exit_reason"]
        ),
        metrics={"total_return": 0.0, "cagr": 0.0, "max_drawdown": 0.0, "sharpe": 0.0,
                 "calmar": 0.0, "trades": 0, "win_rate": 0.0, "profit_factor": 0.0,
                 "avg_win": 0.0, "avg_loss": 0.0, "long_trades": 0, "short_trades": 0,
                 "final_equity": capital},
        spec=spec,
    )


def _metrics(daily: pd.DataFrame, trades: pd.DataFrame, capital: float) -> dict[str, Any]:
    if daily.empty:
        return {"total_return": 0.0, "cagr": 0.0, "max_drawdown": 0.0, "sharpe": 0.0,
                "calmar": 0.0, "trades": 0, "win_rate": 0.0, "profit_factor": 0.0,
                "avg_win": 0.0, "avg_loss": 0.0, "long_trades": 0, "short_trades": 0,
                "final_equity": capital}
    eq = daily["equity"].to_numpy(float)
    final = float(eq[-1])
    total_return = final / capital - 1.0 if capital else 0.0
    d0, d1 = pd.Timestamp(daily["date"].iloc[0]), pd.Timestamp(daily["date"].iloc[-1])
    days = max((d1 - d0).days, 1)
    cagr = (final / capital) ** (365.0 / days) - 1.0 if capital > 0 and final > 0 else -1.0
    peak = np.maximum.accumulate(eq)
    mdd = float((eq / peak - 1.0).min()) if len(eq) else 0.0
    rets = pd.Series(eq).pct_change().dropna()
    sharpe = float(rets.mean() / rets.std(ddof=1) * np.sqrt(TRADING_DAYS)) if len(rets) > 2 and rets.std(ddof=1) > 0 else 0.0
    calmar = cagr / abs(mdd) if mdd < 0 else 0.0

    if trades is None or trades.empty:
        win_rate = profit_factor = avg_win = avg_loss = 0.0
        long_trades = short_trades = 0
    else:
        pnl = trades["pnl"].to_numpy(float)
        wins, losses = pnl[pnl > 0], pnl[pnl < 0]
        win_rate = float(len(wins) / len(pnl))
        profit_factor = float(wins.sum() / abs(losses.sum())) if len(losses) else (float("inf") if len(wins) else 0.0)
        avg_win = float(wins.mean()) if len(wins) else 0.0
        avg_loss = float(losses.mean()) if len(losses) else 0.0
        long_trades = int((trades["direction"] > 0).sum())
        short_trades = int((trades["direction"] < 0).sum())
    return {
        "total_return": round(total_return, 6),
        "cagr": round(cagr, 6),
        "max_drawdown": round(mdd, 6),
        "sharpe": round(sharpe, 4),
        "calmar": round(calmar, 4),
        "trades": int(len(trades)) if trades is not None else 0,
        "win_rate": round(win_rate, 6),
        "profit_factor": round(profit_factor, 4),
        "avg_win": round(avg_win, 2),
        "avg_loss": round(avg_loss, 2),
        "long_trades": long_trades,
        "short_trades": short_trades,
        "final_equity": round(final, 2),
    }


def run_backtest(
    df: pd.DataFrame,
    targets,
    *,
    start_date: str | None = None,
    end_date: str | None = None,
    initial_capital: float = 250_000.0,
    lots: int = 1,
    spec: ContractSpec | None = None,
    params: dict[str, Any] | None = None,
) -> BacktestResult:
    """执行逐日事件回测。df 需含 date/open/high/low/close，targets 与 df 等长（-1/0/1）。"""
    spec = spec or ContractSpec()
    capital = float(initial_capital)
    lots = int(lots)
    if lots < 1:
        raise ValueError("lots 必须 >= 1")

    frame = df.copy()
    frame["date"] = pd.to_datetime(frame["date"]).dt.strftime("%Y-%m-%d")
    tgt = np.asarray(targets, dtype="int64")
    if len(tgt) != len(frame):
        raise ValueError(f"targets 长度 {len(tgt)} 与行情 {len(frame)} 不一致")
    if not set(np.unique(tgt).tolist()) <= {-1, 0, 1}:
        raise ValueError("targets 只能取 -1/0/1")

    if start_date:
        mask = frame["date"] >= start_date
        frame = frame[mask].reset_index(drop=True)
        tgt = tgt[mask.to_numpy()]
    if end_date:
        mask = frame["date"] <= end_date
        frame = frame[mask].reset_index(drop=True)
        tgt = tgt[mask.to_numpy()]
    if frame.empty:
        return _empty_result(spec, capital)

    dates = frame["date"].tolist()
    o = frame["open"].to_numpy(float)
    c = frame["close"].to_numpy(float)
    n = len(frame)
    mult = spec.multiplier
    slip = spec.slip_price

    realized = 0.0
    pos = 0
    entry_px = 0.0
    entry_i = 0
    entry_fee = 0.0
    entry_date = ""
    blocked = 0
    skipped = 0
    margin_calls = 0

    trades: list[Trade] = []
    eq = np.zeros(n)
    positions = np.zeros(n, dtype=int)
    target_exec = np.zeros(n, dtype=int)

    def close_position(i: int, price: float, reason: str) -> None:
        nonlocal realized, pos, entry_px, entry_fee, entry_date
        gross = pos * (price - entry_px) * mult * lots
        exit_fee = spec.fee(price, lots)
        net = gross - entry_fee - exit_fee
        realized += net
        trades.append(
            Trade(
                entry_date=entry_date,
                exit_date=dates[i],
                direction=pos,
                entry_price=entry_px,
                exit_price=price,
                lots=lots,
                pnl=net,
                bars_held=i - entry_i,
                exit_reason=reason,
            )
        )
        pos = 0
        entry_px = 0.0
        entry_fee = 0.0
        entry_date = ""

    for i in range(n):
        desired = int(tgt[i - 1]) if i > 0 else 0
        if blocked != 0 and desired == blocked:
            desired = 0
        if blocked != 0 and desired != blocked:
            blocked = 0
        target_exec[i] = desired

        # 1) 开盘执行上一交易日信号
        if i > 0 and desired != pos:
            px = o[i]
            if pos != 0:
                close_position(i, px - pos * slip, "signal")
            if desired != 0:
                fill = px + desired * slip
                fee = spec.fee(fill, lots)
                margin = spec.margin(fill, lots)
                available = capital + realized
                if available - fee >= margin * 1.02:
                    pos = desired
                    entry_px = fill
                    entry_i = i
                    entry_fee = fee
                    entry_date = dates[i]
                else:
                    skipped += 1
                    blocked = desired

        # 2) 收盘盯市
        unreal = pos * (c[i] - entry_px) * mult * lots if pos != 0 else 0.0
        equity = capital + realized + unreal

        # 3) 保证金不足强平（收盘）
        if pos != 0 and equity < spec.margin(c[i], lots) * 0.80:
            margin_calls += 1
            close_position(i, c[i] - pos * slip, "margin_call")
            equity = capital + realized
            blocked = desired if desired != pos else 0

        eq[i] = equity
        positions[i] = pos

    # 4) 期末强制平仓（按收盘价，扣滑点与手续费）
    if pos != 0:
        close_position(n - 1, c[-1] - pos * slip, "eod_close")
        eq[-1] = capital + realized
        positions[-1] = 0

    daily = pd.DataFrame(
        {
            "date": dates,
            "equity": eq,
            "position": positions,
            "target_exec": target_exec,
        }
    )
    daily["drawdown"] = daily["equity"] / np.maximum.accumulate(daily["equity"]) - 1.0
    trades_df = pd.DataFrame([t.to_dict() for t in trades])
    metrics = _metrics(daily, trades_df, capital)
    return BacktestResult(
        equity=daily,
        trades=trades_df,
        metrics=metrics,
        spec=spec,
        skipped_entries=skipped,
        margin_calls=margin_calls,
        meta={"start": dates[0], "end": dates[-1], "bars": n, "capital": capital, "lots": lots,
              "params": params or {}},
    )
