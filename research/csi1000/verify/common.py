"""独立验证公共库：数据装载、独立回测实现、指标计算。

本文件刻意 **不 import** research/csi1000/harness.py，也不 import 平台引擎，
独立回测按「信号 t 根收盘生成 → t+1 根开盘撮合」的文字规格从零实现；
只有在 check_independent.py 里为了拿「主口径基线」才 import harness 做对照。
"""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path

import numpy as np
import pandas as pd

VERIFY_DIR = Path(__file__).resolve().parent
C1000_DIR = VERIFY_DIR.parent
DATA_DIR = C1000_DIR / "data"
RESULTS_DIR = C1000_DIR / "results"
STRATEGY_PATH = C1000_DIR / "strategy.py"
OUT_DIR = VERIFY_DIR / "out"
ETF_CSV = DATA_DIR / "csi1000_etf_512100_qfq.csv"
ETF_RAW_CSV = DATA_DIR / "csi1000_etf_512100.csv"
INDEX_CSV = DATA_DIR / "csi1000_index_000852.csv"
STORE_PARQUET = C1000_DIR.parents[1] / "backend" / "data" / "store" / "a_share" / "512100" / "1d.parquet"

START = "2021-10-28"
END = "2026-10-28"  # harness 的 END，ETF 数据只到 2026-10-27，故实际 1210 根

# ---------------------------------------------------------------------------
# 独立数据源参考值（来自 TDX MCP：mcp__tdx__stock_kline market=1 period=9）
# TDX 指数价格为 10 倍定点（close/10），ETF 为原价。抓取时间 2026-10-28。
# 只抽了少量日期，用 start=offset / count=5 的窗口抓取，按 datetime 对上号。
# ---------------------------------------------------------------------------
TDX_INDEX_SAMPLES = {
    "2020-01-02": 5676.56,
    "2020-12-31": 6646.47,
    "2021-10-28": 7267.85,
    "2022-09-05": 6791.09,
    "2023-06-30": 6602.04,
    "2024-09-27": 5136.44,
    "2025-04-07": 5496.44,
    "2026-01-19": 8265.65,
    "2026-10-27": 6427.17,
}
TDX_ETF_SAMPLES = {
    # 日期: (TDX 原始收盘价, 备注)
    "2016-11-04": (1.000, "上市首日，量价与 amount/volume 一致"),
    "2020-01-02": (0.728, "折算前原始价"),
    "2021-10-28": (1.057, "主口径首根"),
    "2022-09-01": (0.982, "份额折算前最后一根；09-02 停牌（TDX 为零量 bar）"),
    "2024-09-27": (2.172, "折算后"),
    "2026-10-27": (2.612, "主口径末根"),
}
TDX_SPLIT_DAY = ("2022-09-05", 2.698, 2.713)  # 折算后首日：开盘 2.698，收盘 2.713


# ---------------------------------------------------------------------------
# 策略
# ---------------------------------------------------------------------------
def load_strategy_module():
    spec = importlib.util.spec_from_file_location("csi1000_strategy_verify", STRATEGY_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def default_params(module) -> dict:
    return {item["name"]: item["default"] for item in module.PARAMS}


# ---------------------------------------------------------------------------
# 数据
# ---------------------------------------------------------------------------
def load_etf(start: str = START, end: str = END) -> pd.DataFrame:
    frame = pd.read_csv(ETF_CSV, parse_dates=["date"])
    frame = frame[(frame["date"] >= start) & (frame["date"] <= end)].reset_index(drop=True)
    frame["time"] = frame["date"].dt.strftime("%Y-%m-%dT00:00")
    return frame[["time", "date", "open", "high", "low", "close", "volume", "amount"]]


def load_index(start: str = START, end: str = END) -> pd.DataFrame:
    frame = pd.read_csv(INDEX_CSV, parse_dates=["date"])
    frame = frame[(frame["date"] >= start) & (frame["date"] <= end)].reset_index(drop=True)
    frame["time"] = frame["date"].dt.strftime("%Y-%m-%dT00:00")
    return frame[["time", "date", "open", "high", "low", "close", "volume"]]


def load_etf_full() -> pd.DataFrame:
    return load_etf("1900-01-01", "2100-01-01")


# ---------------------------------------------------------------------------
# 独立回测（事件驱动，逐根 K 线）
# ---------------------------------------------------------------------------
def round_tick(value: float, tick: float) -> float:
    """与交易所最小变动价位对齐；平台引擎用 floor(x/tick+0.5)*tick。"""
    if tick <= 0:
        return value
    return round(math.floor(value / tick + 0.5) * tick, 8)


def make_cfg(**overrides) -> dict:
    base = dict(
        initial_capital=1_000_000.0,
        commission_rate=0.0003,
        min_commission=5.0,
        slippage_bps=1.0,
        stamp_duty=0.0,
        position_pct=0.95,
        lot_size=100,
        tick_size=0.001,
        enforce_price_limit=False,
        periods_per_year=252,
        risk_free_rate=0.02,
    )
    base.update(overrides)
    return base


def backtest(frame: pd.DataFrame, signals, cfg: dict | None = None) -> dict:
    """独立事件驱动回测。

    规格（与平台 DomesticEventEngine 的公开口径一致，但由本文件独立实现）：
    - 第 t 根收盘生成的目标仓位，在第 t+1 根 **开盘** 成交（signal[i-1] 决定 i 根动作）；
    - 买入价 = 开盘价 * (1 + 滑点)，卖出价 = 开盘价 * (1 - 滑点)，按 tick 取整；
    - 买入手续费 = max(金额*佣金率, 最低佣金)；卖出再加印花税；
    - 仓位 = 可用现金 * position_pct，按 100 股整手向下取整；
    - T+1：买入当日不可卖出；
    - 每日净值 = 现金 + 持仓 * 当日收盘；数据末尾按最后收盘价强制平仓。
    """
    cfg = cfg or make_cfg()
    n = len(frame)
    if n == 0:
        raise ValueError("空数据")
    o = frame["open"].to_numpy(float)
    h = frame["high"].to_numpy(float)
    lo = frame["low"].to_numpy(float)
    c = frame["close"].to_numpy(float)
    v = frame["volume"].to_numpy(float)
    dates = np.asarray([str(t)[:10] for t in frame["time"]], dtype=object)
    sig = np.asarray(list(signals), dtype=float)

    slip = cfg["slippage_bps"] / 10_000.0
    comm = cfg["commission_rate"]
    min_comm = cfg["min_commission"]
    stamp = cfg["stamp_duty"]
    lot = int(cfg["lot_size"])
    tick = float(cfg["tick_size"])
    pct = float(cfg["position_pct"])

    cash = float(cfg["initial_capital"])
    qty = 0.0
    entry_idx = -1
    entry_date = ""
    entry_fee = 0.0
    equity = np.zeros(n)
    pos_frac = np.zeros(n)
    trades: list[dict] = []
    total_fees = 0.0
    turnover = 0.0

    for i in range(n):
        target = int(round(sig[i - 1])) if i > 0 else 0
        can_trade = o[i] > 0 and c[i] > 0 and v[i] > 0

        # --- 先平仓（只用当日开盘价，不用当日收盘信息）
        if qty > 0 and target == 0:
            if can_trade and i > entry_idx:
                fill = round_tick(o[i] * (1 - slip), tick)
                gross = fill * qty
                fee = max(gross * comm, min_comm) + gross * stamp
                cash += gross - fee
                total_fees += fee
                turnover += gross / cfg["initial_capital"]
                trades.append(
                    {
                        "open_date": entry_date,
                        "close_date": dates[i],
                        "open_price": round(entry_price, 6),
                        "close_price": round(fill, 6),
                        "size": round(qty, 4),
                        "pnl": round((fill - entry_price) * qty - entry_fee - fee, 2),
                        "commission": round(entry_fee + fee, 2),
                        "holding_bars": int(i - entry_idx),
                    }
                )
                qty = 0.0
                entry_idx = -1

        # --- 再开仓
        if qty == 0 and target == 1 and can_trade:
            fill = round_tick(o[i] * (1 + slip), tick)
            budget = max(0.0, cash) * pct
            q = math.floor(budget / (fill * lot)) * lot
            if q > 0:
                notional = fill * q
                fee = max(notional * comm, min_comm)
                cash -= notional + fee
                total_fees += fee
                turnover += notional / cfg["initial_capital"]
                qty = float(q)
                entry_price = fill
                entry_idx = i
                entry_date = dates[i]
                entry_fee = fee

        equity[i] = cash + qty * c[i]
        pos_frac[i] = (qty * c[i] / equity[i]) if equity[i] > 0 else 0.0

    if qty > 0:
        fill = round_tick(c[-1] * (1 - slip), tick)
        gross = fill * qty
        fee = max(gross * comm, min_comm) + gross * stamp
        cash += gross - fee
        total_fees += fee
        turnover += gross / cfg["initial_capital"]
        trades.append(
            {
                "open_date": entry_date,
                "close_date": dates[-1],
                "open_price": round(entry_price, 6),
                "close_price": round(fill, 6),
                "size": round(qty, 4),
                "pnl": round((fill - entry_price) * qty - entry_fee - fee, 2),
                "commission": round(entry_fee + fee, 2),
                "holding_bars": int(n - 1 - entry_idx),
            }
        )
        equity[-1] = cash
        pos_frac[-1] = 0.0

    metrics = compute_stats(equity, cfg, trades, total_fees, turnover)
    return {
        "metrics": metrics,
        "trades": trades,
        "equity": equity,
        "position": pos_frac,
        "dates": dates,
    }


def compute_stats(equity: np.ndarray, cfg: dict, trades, total_fees: float, turnover: float) -> dict:
    initial = float(cfg["initial_capital"])
    final = float(equity[-1])
    total_return = final / initial - 1.0
    n = len(equity)
    years = n / cfg["periods_per_year"]
    annual = (1 + total_return) ** (1 / years) - 1 if total_return > -1 else -1.0
    rets = pd.Series(equity).pct_change().dropna()
    vol = float(rets.std(ddof=1) * math.sqrt(cfg["periods_per_year"])) if len(rets) > 1 else 0.0
    rf = cfg["risk_free_rate"] / cfg["periods_per_year"]
    sharpe = (
        float((rets.mean() - rf) / rets.std(ddof=1) * math.sqrt(cfg["periods_per_year"]))
        if len(rets) > 1 and rets.std(ddof=1) > 0
        else 0.0
    )
    peak = np.maximum.accumulate(equity)
    dd = equity / peak - 1.0
    mdd = float(dd.min())
    # 最长回撤持续
    longest = cur = 0
    for value in dd:
        if value < -1e-12:
            cur += 1
            longest = max(longest, cur)
        else:
            cur = 0
    wins = [t["pnl"] for t in trades if t["pnl"] > 0]
    losses = [t["pnl"] for t in trades if t["pnl"] < 0]
    bench = None
    return {
        "initial_capital": initial,
        "final_equity": round(final, 2),
        "total_return": round(total_return, 6),
        "annual_return": round(annual, 6),
        "annual_volatility": round(vol, 6),
        "sharpe_ratio": round(sharpe, 4),
        "max_drawdown": round(mdd, 6),
        "max_drawdown_duration": int(longest),
        "calmar_ratio": round(annual / abs(mdd), 4) if mdd else 0.0,
        "trade_count": len(trades),
        "win_rate": round(len(wins) / len(trades), 4) if trades else 0.0,
        "profit_factor": round(sum(wins) / abs(sum(losses)), 4) if losses else 0.0,
        "avg_holding_bars": round(float(np.mean([t["holding_bars"] for t in trades])), 2) if trades else 0.0,
        "turnover": round(turnover, 4),
        "total_commission": round(total_fees, 2),
        "years": round(years, 4),
        "_bench": bench,
    }


def buy_hold_metrics(frame: pd.DataFrame, cfg: dict | None = None) -> dict:
    return backtest(frame, np.ones(len(frame)), cfg)["metrics"]


def bars_in_window(frame: pd.DataFrame) -> int:
    return int(len(frame))


def save_json(path: Path, payload) -> None:
    import json

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
