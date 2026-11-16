"""v2 独立审计：公共工具（独立实现，不复用 v2 研究脚本的折选逻辑）。

设计要点：
- fast_backtest：逐 bar 向量化撮合，严格复刻平台 DomesticEventEngine 语义
  （信号 t 生成 → t+1 开盘成交；95% 仓位、100 股整手、佣金万三最低 5 元、
  1bp 滑点、ETF 免印花税、T+1 不可当日买卖）。用 v1 公开指标做回归校准。
- 特征计算全部因果（只用 t 及更早），滚动分位用 rolling window，绝不用全样本分位。
- 指标独立实现（年化 252、最大回撤、Sharpe rf=2%/年）。
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[4]
V2 = ROOT / "research" / "csi1000" / "v2"
FEATURES = V2 / "data"
V1_DATA = ROOT / "research" / "csi1000" / "data"
OUT = Path(__file__).resolve().parent

START = "2021-10-28"
END = "2026-10-27"
PERIODS_PER_YEAR = 252
RISK_FREE = 0.02


# --------------------------------------------------------------------------- 数据
def load_features(code: str = "512100") -> pd.DataFrame:
    frame = pd.read_csv(FEATURES / f"features_{code}.csv", parse_dates=["date"])
    return frame.sort_values("date").reset_index(drop=True)


def window(frame: pd.DataFrame, start: str = START, end: str = END) -> pd.DataFrame:
    out = frame[(frame["date"] >= start) & (frame["date"] <= end)].reset_index(drop=True)
    return out


# --------------------------------------------------------------------- 撮合（独立实现）
def _round_tick(price: float, tick: float = 0.001) -> float:
    return round(math.floor(price / tick + 0.5) * tick, 8)


def fast_backtest(
    frame: pd.DataFrame,
    signals,
    *,
    initial_capital: float = 1_000_000.0,
    commission_rate: float = 0.0003,
    min_commission: float = 5.0,
    slippage_bps: float = 1.0,
    stamp_duty: float = 0.0,
    position_pct: float = 0.95,
    lot_size: int = 100,
    tick_size: float = 0.001,
) -> dict:
    """逐 bar 撮合：第 i 根用第 i-1 根的信号，在第 i 根开盘成交。

    与 DomesticEventEngine 一致：开仓按 cash*position_pct 预算取整手；
    平仓按开盘价卖出；最后若仍持仓按最后收盘价平掉（end_of_data）。
    返回净值序列、逐日收益、成交明细。
    """
    n = len(frame)
    if n == 0:
        return {"equity": pd.Series(dtype=float), "returns": pd.Series(dtype=float), "trades": []}
    open_ = frame["open"].astype(float).to_numpy()
    close = frame["close"].astype(float).to_numpy()
    volume = frame.get("volume", pd.Series(np.ones(n))).astype(float).to_numpy()
    sig = np.asarray(list(signals), dtype=float)
    if len(sig) != n:
        raise ValueError(f"signal length {len(sig)} != frame {n}")

    slip = slippage_bps / 10_000.0
    cash = float(initial_capital)
    qty = 0.0
    entry_price = 0.0
    entry_idx = 0
    entry_fee = 0.0
    trades: list[dict] = []
    equity = np.empty(n, dtype=float)

    for i in range(n):
        raw_target = sig[i - 1] if i > 0 else 0.0
        target = 1 if raw_target > 0.5 else 0
        can_trade = open_[i] > 0 and close[i] > 0 and volume[i] > 0

        if qty > 0 and target == 0 and can_trade:
            fill = _round_tick(open_[i] * (1 - slip), tick_size)
            notional = fill * qty
            fee = max(notional * commission_rate, min_commission) + notional * stamp_duty
            cash += notional - fee
            gross = (fill - entry_price) * qty
            trades.append(
                {
                    "open_index": entry_idx,
                    "close_index": i,
                    "open_date": frame["date"].iloc[entry_idx].date(),
                    "close_date": frame["date"].iloc[i].date(),
                    "open_price": entry_price,
                    "close_price": fill,
                    "size": qty,
                    "pnl": gross - entry_fee - fee,
                    "fee": entry_fee + fee,
                    "holding_bars": i - entry_idx,
                }
            )
            qty = 0.0
            entry_price = 0.0
            entry_fee = 0.0

        if qty == 0 and target == 1 and can_trade:
            fill = _round_tick(open_[i] * (1 + slip), tick_size)
            budget = max(0.0, cash) * position_pct
            q = math.floor(budget / (fill * lot_size)) * lot_size
            if q > 0:
                notional = fill * q
                fee = max(notional * commission_rate, min_commission)
                cash -= notional + fee
                qty = float(q)
                entry_price = fill
                entry_idx = i
                entry_fee = fee

        equity[i] = cash + qty * close[i]

    if qty > 0:
        i = n - 1
        fill = _round_tick(close[i] * (1 - slip), tick_size)
        notional = fill * qty
        fee = max(notional * commission_rate, min_commission) + notional * stamp_duty
        cash += notional - fee
        gross = (fill - entry_price) * qty
        trades.append(
            {
                "open_index": entry_idx,
                "close_index": i,
                "open_date": frame["date"].iloc[entry_idx].date(),
                "close_date": frame["date"].iloc[i].date(),
                "open_price": entry_price,
                "close_price": fill,
                "size": qty,
                "pnl": gross - entry_fee - fee,
                "fee": entry_fee + fee,
                "holding_bars": i - entry_idx,
            }
        )
        equity[i] = cash

    equity_s = pd.Series(equity, index=frame.index)
    returns = equity_s.pct_change().fillna(0.0)
    return {"equity": equity_s, "returns": returns, "trades": trades}


# ------------------------------------------------------------------------- 指标（独立实现）
def max_drawdown(equity: pd.Series) -> float:
    if len(equity) == 0:
        return 0.0
    return float((equity / equity.cummax() - 1.0).min())


def summarize(
    equity: pd.Series,
    trades: list[dict],
    *,
    initial: float | None = None,
    bars: int | None = None,
    rf: float = RISK_FREE,
    ppy: int = PERIODS_PER_YEAR,
) -> dict:
    """equity 首元素必须代表区间起点资金（或用 initial 显式给出起点）。

    口径：total = 期末/起点 - 1；年化按 bars/252；Sharpe 用区间日收益（rf=2%/年）。
    """
    if len(equity) < 2:
        return {"total_return": 0.0, "annual_return": 0.0, "max_drawdown": 0.0, "sharpe": 0.0,
                "trades": 0, "win_rate": 0.0, "bars": len(equity)}
    base = float(equity.iloc[0]) if initial is None else float(initial)
    total = float(equity.iloc[-1] / base - 1.0)
    n_bars = len(equity) - 1 if bars is None else int(bars)
    if n_bars <= 0:
        n_bars = max(1, len(equity) - 1)
    years = n_bars / ppy
    annual = (1 + total) ** (1 / years) - 1 if years > 0 and total > -1 else total
    rets = equity.pct_change().dropna()
    std = float(rets.std(ddof=1)) if len(rets) > 1 else 0.0
    sharpe = float((rets.mean() - rf / ppy) / std * math.sqrt(ppy)) if std > 0 else 0.0
    eq_for_dd = pd.concat([pd.Series([base]), pd.Series(equity.to_numpy())], ignore_index=True)
    wins = [t for t in trades if t["pnl"] > 0]
    return {
        "total_return": total,
        "annual_return": float(annual),
        "max_drawdown": max_drawdown(eq_for_dd),
        "sharpe": sharpe,
        "trades": len(trades),
        "win_rate": (len(wins) / len(trades)) if trades else 0.0,
        "bars": n_bars,
    }



def compound_returns(rets: pd.Series) -> pd.Series:
    return (1.0 + rets.fillna(0.0)).cumprod()


# ------------------------------------------------------------------- 因果特征
def causal_features(frame: pd.DataFrame) -> pd.DataFrame:
    """所有滚动统计只用当下及历史（pandas rolling 默认因果）。"""
    f = frame.copy()
    close = f["close"]
    ret = close.pct_change()

    f["ma20"] = close.rolling(20, min_periods=20).mean()
    f["ma60"] = close.rolling(60, min_periods=60).mean()
    f["ma120"] = close.rolling(120, min_periods=120).mean()
    f["ma200"] = close.rolling(200, min_periods=200).mean()

    amount_ma20 = f["amount"].rolling(20, min_periods=20).mean()
    amount_ma60 = f["amount"].rolling(60, min_periods=60).mean()
    f["amt_ratio20"] = f["amount"] / amount_ma20
    f["amt_ratio60"] = f["amount"] / amount_ma60
    f["amt_ma5"] = f["amount"].rolling(5, min_periods=5).mean()

    iv_ma20 = f["index_volume"].rolling(20, min_periods=20).mean()
    iv_ma60 = f["index_volume"].rolling(60, min_periods=60).mean()
    f["iv_ratio20"] = f["index_volume"] / iv_ma20
    f["iv_ratio60"] = f["index_volume"] / iv_ma60

    f["vol20"] = ret.rolling(20, min_periods=20).std() * math.sqrt(252)
    f["vol20_med"] = f["vol20"].rolling(252, min_periods=60).median()
    f["vol20_q75"] = f["vol20"].rolling(252, min_periods=60).quantile(0.75)

    f["premium_chg5"] = f["premium"] - f["premium"].shift(5)
    f["premium_q80"] = f["premium"].rolling(252, min_periods=60).quantile(0.80)

    # Wilder ADX(14)
    high, low = f["high"], f["low"]
    up = high.diff()
    down = -low.diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = pd.concat(
        [(high - low), (high - close.shift(1)).abs(), (low - close.shift(1)).abs()], axis=1
    ).max(axis=1)
    atr = tr.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    plus_di = 100 * pd.Series(plus_dm, index=f.index).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / atr
    minus_di = 100 * pd.Series(minus_dm, index=f.index).ewm(alpha=1 / 14, adjust=False, min_periods=14).mean() / atr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    f["adx14"] = dx.ewm(alpha=1 / 14, adjust=False, min_periods=14).mean()
    return f


def momentum_state(close: pd.Series, lookback: int = 10, entry: float = 0.01, exit_: float = 0.0) -> np.ndarray:
    """v1 同款滞回动量状态（只依赖历史），返回 0/1 数组。"""
    mom = close.pct_change(lookback)
    state = np.zeros(len(close), dtype=int)
    pos = 0
    values = mom.to_numpy()
    for i, v in enumerate(values):
        if not np.isfinite(v):
            state[i] = 0
            continue
        if pos == 0:
            if v > entry:
                pos = 1
        elif v < exit_:
            pos = 0
        state[i] = pos
    return state


# ------------------------------------------------------------------ 候选因子库（≤30）
def candidate_specs() -> list[dict]:
    """返回 [{name, desc, build(features)->signal}]。全部因果。"""
    def mom(lookback=10, entry=0.01):
        def build(f):
            return momentum_state(f["close"], lookback, entry, 0.0)
        return build

    def momentum_and_filter(lookback, entry, filt_name):
        def build(f):
            base = momentum_state(f["close"], lookback, entry, 0.0)
            mask = FILTERS[filt_name](f)
            return (base * mask.astype(int))
        return build

    FILTERS = {
        "amt_r20_gt1.0": lambda f: (f["amt_ratio20"] > 1.0).to_numpy(),
        "amt_r20_gt1.2": lambda f: (f["amt_ratio20"] > 1.2).to_numpy(),
        "amt_r20_gt1.5": lambda f: (f["amt_ratio20"] > 1.5).to_numpy(),
        "amt_ma5_gt_ma20": lambda f: (f["amt_ma5"] > f["amount"].rolling(20, min_periods=20).mean()).to_numpy(),
        "iv_r20_gt1.0": lambda f: (f["iv_ratio20"] > 1.0).to_numpy(),
        "iv_r20_gt1.2": lambda f: (f["iv_ratio20"] > 1.2).to_numpy(),
        "close_gt_ma20": lambda f: (f["close"] > f["ma20"]).to_numpy(),
        "close_gt_ma60": lambda f: (f["close"] > f["ma60"]).to_numpy(),
        "close_gt_ma120": lambda f: (f["close"] > f["ma120"]).to_numpy(),
        "close_gt_ma200": lambda f: (f["close"] > f["ma200"]).to_numpy(),
        "ma20_gt_ma60": lambda f: (f["ma20"] > f["ma60"]).to_numpy(),
        "adx_gt20": lambda f: (f["adx14"] > 20).to_numpy(),
        "adx_gt25": lambda f: (f["adx14"] > 25).to_numpy(),
        "vol_lt_med": lambda f: (f["vol20"] < f["vol20_med"]).to_numpy(),
        "vol_lt_q75": lambda f: (f["vol20"] < f["vol20_q75"]).to_numpy(),
        "premium_gt0": lambda f: (f["premium"] > 0).to_numpy(),
        "premium_chg5_gt0": lambda f: (f["premium_chg5"] > 0).to_numpy(),
        "premium_lt_q80": lambda f: (f["premium"] < f["premium_q80"]).to_numpy(),
    }

    specs: list[dict] = [
        {"name": "M10_base", "desc": "v1 基准：10日动量>1%", "build": mom(10, 0.01)},
        {"name": "M5_e0.5", "desc": "5日动量>0.5%", "build": mom(5, 0.005)},
        {"name": "M10_e0.5", "desc": "10日动量>0.5%", "build": mom(10, 0.005)},
        {"name": "M10_e1.5", "desc": "10日动量>1.5%", "build": mom(10, 0.015)},
        {"name": "M20_e1.0", "desc": "20日动量>1%", "build": mom(20, 0.01)},
        {"name": "M10+amt_r20>1.0", "build": momentum_and_filter(10, 0.01, "amt_r20_gt1.0")},
        {"name": "M10+amt_r20>1.2", "build": momentum_and_filter(10, 0.01, "amt_r20_gt1.2")},
        {"name": "M10+amt_r20>1.5", "build": momentum_and_filter(10, 0.01, "amt_r20_gt1.5")},
        {"name": "M10+amt_ma5>ma20", "build": momentum_and_filter(10, 0.01, "amt_ma5_gt_ma20")},
        {"name": "M10+iv_r20>1.0", "build": momentum_and_filter(10, 0.01, "iv_r20_gt1.0")},
        {"name": "M10+iv_r20>1.2", "build": momentum_and_filter(10, 0.01, "iv_r20_gt1.2")},
        {"name": "M10+close>ma20", "build": momentum_and_filter(10, 0.01, "close_gt_ma20")},
        {"name": "M10+close>ma60", "build": momentum_and_filter(10, 0.01, "close_gt_ma60")},
        {"name": "M10+close>ma120", "build": momentum_and_filter(10, 0.01, "close_gt_ma120")},
        {"name": "M10+close>ma200", "build": momentum_and_filter(10, 0.01, "close_gt_ma200")},
        {"name": "M10+ma20>ma60", "build": momentum_and_filter(10, 0.01, "ma20_gt_ma60")},
        {"name": "M10+adx>20", "build": momentum_and_filter(10, 0.01, "adx_gt20")},
        {"name": "M10+adx>25", "build": momentum_and_filter(10, 0.01, "adx_gt25")},
        {"name": "M10+vol<med", "build": momentum_and_filter(10, 0.01, "vol_lt_med")},
        {"name": "M10+vol<q75", "build": momentum_and_filter(10, 0.01, "vol_lt_q75")},
        {"name": "M10+premium>0", "build": momentum_and_filter(10, 0.01, "premium_gt0")},
        {"name": "M10+premium_chg5>0", "build": momentum_and_filter(10, 0.01, "premium_chg5_gt0")},
        {"name": "M10+premium<q80", "build": momentum_and_filter(10, 0.01, "premium_lt_q80")},
        {"name": "M10+premium>0&close>ma20", "build": lambda f: (momentum_state(f["close"], 10, 0.01, 0.0)
                                                                  * (f["premium"] > 0).to_numpy().astype(int)
                                                                  * (f["close"] > f["ma20"]).to_numpy().astype(int))},
        {"name": "M10+amt_r20>1.2&close>ma60", "build": lambda f: (momentum_state(f["close"], 10, 0.01, 0.0)
                                                                   * (f["amt_ratio20"] > 1.2).to_numpy().astype(int)
                                                                   * (f["close"] > f["ma60"]).to_numpy().astype(int))},
        {"name": "M10+iv_r20>1.0&premium>0", "build": lambda f: (momentum_state(f["close"], 10, 0.01, 0.0)
                                                                * (f["iv_ratio20"] > 1.0).to_numpy().astype(int)
                                                                * (f["premium"] > 0).to_numpy().astype(int))},
    ]
    for spec in specs:
        spec.setdefault("desc", spec["name"])
    return specs


# --------------------------------------------------------------------- 折
def make_folds(n_bars: int, train: int = 504, test: int = 126, step: int = 126, start: int = 0) -> list[dict]:
    """滚动折：train 窗 [t0-start, t0)，test 窗 [t0, t0+test)。返回 (test_start, test_end)。"""
    folds = []
    t0 = start + train
    while t0 + test <= n_bars:
        folds.append({"train_start": t0 - train, "train_end": t0, "test_start": t0, "test_end": t0 + test})
        t0 += step
    # 末尾残余：若剩余 >= test//2，追加成折（显式标注 partial）；默认不追加，另用严格版对照
    return folds


def slice_stats(returns: pd.Series, equity_full: pd.Series, trades: list[dict], lo: int, hi: int) -> dict:
    """用全序列 run 的日收益切片计算 [lo, hi) 区间指标（保持连续持仓语境）。"""
    seg = returns.iloc[lo:hi]
    eq = equipment = compound_returns(seg) * 1_000_000.0
    seg_trades = [t for t in trades if lo <= t["open_index"] < hi]
    return summarize(eq, seg_trades)
