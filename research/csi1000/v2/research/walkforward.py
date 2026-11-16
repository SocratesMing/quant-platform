"""中证1000 多因子择时 v2：滚动 walk-forward 严格样本外评估。

研究纪律
--------
1. 因子全部为 **因果** 计算（只用 t 日收盘及更早的数据）：
   - 动量状态机沿用 v1（10 日动量 >1% 入场、跌破 0 空仓，滞回）；
   - 其余因子（量能/大盘量能/趋势/波动/折溢价）只做门控（AND），不改变主信号状态机；
   - 滚动分位数/滚动中位数都是 trailing window，不使用未来数据，也不对测试窗做整体统计。
   - `causality_check()` 用「截断前缀重算」证明 t 日信号只依赖 <=t 的数据。
2. 成交口径与平台 `DomesticEventEngine` 完全一致：t 日收盘出信号、t+1 开盘成交，
   佣金 0.03%（最低 5 元）、滑点 1bp、ETF 免印花税、95% 仓位、100 股整手、T+1。
   `run_engine` 是引擎的轻量等价实现；`validate_replica()` 用平台引擎（harness.py）
   逐项对照，年化/回撤差异 < 0.3pp、交易数 <=2 才算通过。
3. walk-forward：train 504 / test 126 / step 126，起点 2021-10-28（研究窗口第 0 根）。
   每折 **只在训练窗** 里按训练窗 Sharpe 选候选（要求训练窗交易 >= 4 笔），
   选中的变体原样应用到紧邻测试窗；测试窗严格晚于训练窗、互不重叠。
   跨标的 159845 复用 **完全相同的折日期**。
4. 反过拟合：除「逐折选择」的 v2 外，另给两个不依赖后续 OOS 信息的固定方案：
   - fixed_fold0：只用第 0 折训练窗选出的唯一候选，固定跑完全部 OOS；
   - ensemble_all：30 个候选信号等权投票（>50% 为多），完全不做选择。
   另给 oracle 诊断（每个候选固定跑 OOS 取事后最优）——**使用未来信息，仅作诊断**。
5. 预注册决策规则（见 report.md）：OOS 年化提升 >= 1pp 且回撤不劣化 > 1pp 且
   >= 60% 测试折不弱于 v1 且 159845 跨标的方向一致 → 才建议替换 v1，否则保留 v1。

输出：walkforward_results.json + oos_equity_<code>.csv + oos_equity_compare.png。
"""

from __future__ import annotations

import json
import math
import sys
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parents[1]          # research/csi1000/v2
ROOT = Path(__file__).resolve().parents[4]          # repo root
SRC = BASE / "data"
OUT_DIR = Path(__file__).resolve().parent
OUT_JSON = OUT_DIR / "walkforward_results.json"

SEED = 20261107

# ------------------------------------------------------------------ 研究窗口 / 成本
WINDOW_START = "2021-10-28"
WINDOW_END = "2026-10-27"
RF_ANNUAL = 0.02
BARS_PER_YEAR = 252

COST = dict(
    initial_capital=1_000_000.0,
    commission_rate=0.0003,
    min_commission=5.0,
    slippage_bps=1.0,
    stamp_duty=0.0,
    position_pct=0.95,
    lot_size=100,
    tick_size=0.001,
)

FOLD_VARIANTS = {
    "main_train504_test126": dict(train=504, test=126, step=126),
    "sens_train756_test63": dict(train=756, test=63, step=63),
    "sens_train378_test63": dict(train=378, test=63, step=63),
}

INSTRUMENTS = {"512100": "512100 中证1000ETF（南方）", "159845": "159845 中证1000ETF（华夏）"}


# ================================================================== 快速引擎（与平台一致）
def _round_price(value: float, tick: float) -> float:
    if tick <= 0:
        return value
    return round(math.floor(value / tick + 0.5) * tick, 8)


@dataclass
class BTResult:
    equity: np.ndarray
    exposure: np.ndarray
    trades: list[dict]

    def perf(self, start: int = 0, end: int | None = None) -> dict:
        eq = self.equity[start:end] if end is not None else self.equity[start:]
        if len(eq) < 2:
            return dict(bars=0, total_return=0.0, annual_return=0.0, max_drawdown=0.0,
                        sharpe=0.0, volatility=0.0, trades=0, avg_exposure=0.0)
        rets = np.empty(len(eq))
        rets[0] = 0.0
        rets[1:] = eq[1:] / eq[:-1] - 1.0
        n = len(eq)
        growth = eq[-1] / eq[0]
        ann = growth ** (BARS_PER_YEAR / n) - 1.0 if growth > 0 else -1.0
        peak = np.maximum.accumulate(eq)
        mdd = float((eq / peak - 1.0).min())
        sd = float(rets.std(ddof=1)) if n > 1 else 0.0
        sharpe = float((rets.mean() - RF_ANNUAL / BARS_PER_YEAR) / sd * math.sqrt(BARS_PER_YEAR)) if sd > 0 else 0.0
        trades = [t for t in self.trades if start <= t["open_idx"] and (end is None or t["open_idx"] < end)]
        return dict(
            bars=n,
            total_return=round(float(growth - 1.0), 6),
            annual_return=round(float(ann), 6),
            max_drawdown=round(mdd, 6),
            sharpe=round(sharpe, 4),
            volatility=round(sd * math.sqrt(BARS_PER_YEAR), 6),
            trades=len(trades),
            avg_exposure=round(float(np.mean(self.exposure[start:end])), 4),
        )


def run_engine(
    open_: np.ndarray,
    close: np.ndarray,
    volume: np.ndarray,
    targets: np.ndarray,
    *,
    initial: float = COST["initial_capital"],
    commission: float = COST["commission_rate"],
    min_comm: float = COST["min_commission"],
    slip_bps: float = COST["slippage_bps"],
    stamp: float = COST["stamp_duty"],
    position_pct: float = COST["position_pct"],
    lot: int = COST["lot_size"],
    tick: float = COST["tick_size"],
    t_plus_one: bool = True,
) -> BTResult:
    """与 DomesticEventEngine 等价的轻量实现（单标的、只做多、无涨跌停限制）。

    ``targets[i]`` = 第 i 根 K 线开盘时希望持有的方向（0/1），语义与平台引擎
    ``positions.iloc[index-1]`` 一致。本策略配置下（allow_short=False,
    enforce_price_limit=False, lot_size=100, t_plus_one=True, 期末强制平仓）
    逐条复刻；validate_replica() 做对照验证。
    """
    n = len(close)
    slip = slip_bps / 10_000.0
    cash = float(initial)
    qty = 0.0
    entry_idx = -1
    entry_price = 0.0
    entry_fee = 0.0
    trades: list[dict] = []
    equity = np.empty(n)
    exposure = np.zeros(n)

    for i in range(n):
        can_trade = open_[i] > 0 and close[i] > 0 and volume[i] > 0
        target = 1 if targets[i] > 0.5 else 0

        if qty > 0.0 and target != 1:  # ---- 平仓
            blocked = t_plus_one and i <= entry_idx
            if can_trade and not blocked:
                fill = _round_price(open_[i] * (1.0 - slip), tick)
                notional = fill * qty
                fee = max(notional * commission, min_comm) + notional * stamp
                cash += notional - fee
                pnl = (fill - entry_price) * qty - entry_fee - fee
                trades.append(dict(open_idx=entry_idx, close_idx=i, pnl=round(float(pnl), 2),
                                   open_price=round(entry_price, 6), close_price=round(fill, 6),
                                   holding_bars=i - entry_idx, exit_reason="signal",
                                   fee=round(float(entry_fee + fee), 2)))
                qty = 0.0
                entry_idx = -1
                entry_price = 0.0
                entry_fee = 0.0

        if qty == 0.0 and target == 1 and can_trade:  # ---- 开仓
            fill = _round_price(open_[i] * (1.0 + slip), tick)
            budget = max(0.0, cash) * position_pct
            lots = math.floor(budget / (fill * lot)) if fill > 0 else 0
            new_qty = float(lots * lot)
            if new_qty > 0:
                notional = fill * new_qty
                fee = max(notional * commission, min_comm)
                cash -= notional + fee
                qty = new_qty
                entry_idx = i
                entry_price = fill
                entry_fee = fee

        equity[i] = cash + qty * close[i]
        exposure[i] = (qty * close[i] / equity[i]) if equity[i] > 0 else 0.0

    if qty > 0.0:  # ---- 期末强制平仓（end_of_data）
        fill = _round_price(close[-1] * (1.0 - slip), tick)
        notional = fill * qty
        fee = max(notional * commission, min_comm) + notional * stamp
        cash += notional - fee
        pnl = (fill - entry_price) * qty - entry_fee - fee
        trades.append(dict(open_idx=entry_idx, close_idx=n - 1, pnl=round(float(pnl), 2),
                           open_price=round(entry_price, 6), close_price=round(fill, 6),
                           holding_bars=n - 1 - entry_idx, exit_reason="end_of_data",
                           fee=round(float(entry_fee + fee), 2)))
        equity[-1] = max(0.0, cash)
        exposure[-1] = 0.0

    return BTResult(equity=equity, exposure=exposure, trades=trades)


def targets_from_signal(signal: np.ndarray, first_target: float = 0.0) -> np.ndarray:
    """signal[t] 是 t 日收盘后的状态；平台引擎在 t+1 开盘按 signal[t] 成交。"""
    out = np.zeros(len(signal))
    if len(signal) > 1:
        out[1:] = signal[:-1]
    out[0] = first_target
    return out


# ================================================================== 因子与候选
def _safe_div(a: pd.Series, b: pd.Series) -> pd.Series:
    return a / b.replace(0, np.nan)


def adx(high: pd.Series, low: pd.Series, close: pd.Series, n: int = 14) -> pd.Series:
    """Wilder ADX（因果，ewm 平滑）。"""
    up = high.diff()
    down = -low.diff()
    plus_dm = np.where((up > down) & (up > 0), up, 0.0)
    minus_dm = np.where((down > up) & (down > 0), down, 0.0)
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    alpha = 1.0 / n
    atr = tr.ewm(alpha=alpha, adjust=False, min_periods=n).mean()
    plus = pd.Series(plus_dm, index=high.index).ewm(alpha=alpha, adjust=False, min_periods=n).mean()
    minus = pd.Series(minus_dm, index=high.index).ewm(alpha=alpha, adjust=False, min_periods=n).mean()
    plus_di = 100.0 * _safe_div(plus, atr)
    minus_di = 100.0 * _safe_div(minus, atr)
    dx = 100.0 * _safe_div((plus_di - minus_di).abs(), plus_di + minus_di)
    return dx.ewm(alpha=alpha, adjust=False, min_periods=n).mean()


def build_indicators(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    close, amount, idxvol = out["close"], out["amount"].astype(float), out["index_volume"].astype(float)
    ret = close.pct_change()
    for w in (20, 60, 120, 200):
        out[f"ma{w}"] = close.rolling(w, min_periods=w).mean()
    out["amt_ma5"] = amount.rolling(5, min_periods=5).mean()
    out["amt_ma20"] = amount.rolling(20, min_periods=20).mean()
    out["amt_ma60"] = amount.rolling(60, min_periods=60).mean()
    out["idxv_ma20"] = idxvol.rolling(20, min_periods=20).mean()
    out["idxv_ma60"] = idxvol.rolling(60, min_periods=60).mean()
    out["vol20"] = ret.rolling(20, min_periods=20).std() * math.sqrt(BARS_PER_YEAR)
    out["vol20_median252"] = out["vol20"].rolling(252, min_periods=126).median()
    out["vol20_q75_252"] = out["vol20"].rolling(252, min_periods=126).quantile(0.75)
    out["premium_q80_252"] = out["premium"].rolling(252, min_periods=126).quantile(0.80)
    out["premium_chg5"] = out["premium"].diff(5)
    out["adx14"] = adx(out["high"], out["low"], close, 14)
    return out


def momentum_signal(close: pd.Series, lookback: int = 10, entry: float = 0.01, exit_: float = 0.0) -> np.ndarray:
    """v1 的滞回状态机（逐点，只用 i 及更早）。NaN 预热期保持空仓。"""
    mom = close.pct_change(lookback).to_numpy()
    sig = np.zeros(len(mom))
    pos = 0
    for i, val in enumerate(mom):
        if val != val:
            pos = 0
        elif pos == 0:
            if val > entry:
                pos = 1
        elif val < exit_:
            pos = 0
        sig[i] = pos
    return sig


GATE_DEFS = {
    "amount_gt_ma20": lambda ind: ind["amount"] > ind["amt_ma20"],
    "amount_gt_ma60": lambda ind: ind["amount"] > ind["amt_ma60"],
    "amount_gt_1.2x_ma20": lambda ind: ind["amount"] > 1.2 * ind["amt_ma20"],
    "amount_gt_1.5x_ma20": lambda ind: ind["amount"] > 1.5 * ind["amt_ma20"],
    "amount_ma5_gt_ma20": lambda ind: ind["amt_ma5"] > ind["amt_ma20"],
    "indexvol_gt_ma20": lambda ind: ind["index_volume"] > ind["idxv_ma20"],
    "indexvol_gt_ma60": lambda ind: ind["index_volume"] > ind["idxv_ma60"],
    "close_gt_ma20": lambda ind: ind["close"] > ind["ma20"],
    "close_gt_ma60": lambda ind: ind["close"] > ind["ma60"],
    "close_gt_ma120": lambda ind: ind["close"] > ind["ma120"],
    "close_gt_ma200": lambda ind: ind["close"] > ind["ma200"],
    "ma20_gt_ma60": lambda ind: ind["ma20"] > ind["ma60"],
    "adx_gt20": lambda ind: ind["adx14"] > 20,
    "adx_gt25": lambda ind: ind["adx14"] > 25,
    "vol20_lt_median": lambda ind: ind["vol20"] < ind["vol20_median252"],
    "vol20_lt_q75": lambda ind: ind["vol20"] < ind["vol20_q75_252"],
    "premium_gt0": lambda ind: ind["premium"] > 0,
    "premium_chg5_gt0": lambda ind: ind["premium_chg5"] > 0,
    "premium_lt_q80": lambda ind: ind["premium"] < ind["premium_q80_252"],
    "amount20+close60": lambda ind: (ind["amount"] > ind["amt_ma20"]) & (ind["close"] > ind["ma60"]),
    "amount20+premium0": lambda ind: (ind["amount"] > ind["amt_ma20"]) & (ind["premium"] > 0),
    "close60+premium0": lambda ind: (ind["close"] > ind["ma60"]) & (ind["premium"] > 0),
    "indexvol20+close60": lambda ind: (ind["index_volume"] > ind["idxv_ma20"]) & (ind["close"] > ind["ma60"]),
    "amount12x+close20": lambda ind: (ind["amount"] > 1.2 * ind["amt_ma20"]) & (ind["close"] > ind["ma20"]),
    "lowvol+close60": lambda ind: (ind["vol20"] < ind["vol20_median252"]) & (ind["close"] > ind["ma60"]),
    "adx20+amount20": lambda ind: (ind["adx14"] > 20) & (ind["amount"] > ind["amt_ma20"]),
    "premium0+close120": lambda ind: (ind["premium"] > 0) & (ind["close"] > ind["ma120"]),
    "amount20+indexvol20": lambda ind: (ind["amount"] > ind["amt_ma20"]) & (ind["index_volume"] > ind["idxv_ma20"]),
    "ma20_60+amount20": lambda ind: (ind["ma20"] > ind["ma60"]) & (ind["amount"] > ind["amt_ma20"]),
}

# 30 个候选：c00 是 v1 原样（动量），其余 = 动量 AND 门控（不改变动量状态机）
CANDIDATE_SPECS: list[dict] = [
    dict(name="mom10_v1_base", label="v1 动量（无过滤）", gate=None),
    dict(name="vol_amount_gt_ma20", label="量能: amount>MA20", gate="amount_gt_ma20"),
    dict(name="vol_amount_gt_ma60", label="量能: amount>MA60", gate="amount_gt_ma60"),
    dict(name="vol_amount_gt_12x_ma20", label="量能: amount>1.2×MA20", gate="amount_gt_1.2x_ma20"),
    dict(name="vol_amount_gt_15x_ma20", label="量能: amount>1.5×MA20", gate="amount_gt_1.5x_ma20"),
    dict(name="vol_amount_ma5_gt_ma20", label="量能: amount MA5>MA20", gate="amount_ma5_gt_ma20"),
    dict(name="mkt_indexvol_gt_ma20", label="大盘量能: index_volume>MA20", gate="indexvol_gt_ma20"),
    dict(name="mkt_indexvol_gt_ma60", label="大盘量能: index_volume>MA60", gate="indexvol_gt_ma60"),
    dict(name="trend_close_gt_ma20", label="趋势: close>MA20", gate="close_gt_ma20"),
    dict(name="trend_close_gt_ma60", label="趋势: close>MA60", gate="close_gt_ma60"),
    dict(name="trend_close_gt_ma120", label="趋势: close>MA120", gate="close_gt_ma120"),
    dict(name="trend_close_gt_ma200", label="趋势: close>MA200", gate="close_gt_ma200"),
    dict(name="trend_ma20_gt_ma60", label="趋势: MA20>MA60", gate="ma20_gt_ma60"),
    dict(name="trend_adx_gt20", label="趋势: ADX14>20", gate="adx_gt20"),
    dict(name="trend_adx_gt25", label="趋势: ADX14>25", gate="adx_gt25"),
    dict(name="risk_vol20_lt_median", label="波动: vol20<滚动中位数", gate="vol20_lt_median"),
    dict(name="risk_vol20_lt_q75", label="波动: vol20<滚动75分位", gate="vol20_lt_q75"),
    dict(name="prem_premium_gt0", label="折溢价: premium>0", gate="premium_gt0"),
    dict(name="prem_premium_chg5_gt0", label="折溢价: premium 5日变化>0", gate="premium_chg5_gt0"),
    dict(name="prem_premium_lt_q80", label="折溢价: premium<滚动80分位", gate="premium_lt_q80"),
    dict(name="combo_amount20_close60", label="组合: amount>MA20 & close>MA60", gate="amount20+close60"),
    dict(name="combo_amount20_premium0", label="组合: amount>MA20 & premium>0", gate="amount20+premium0"),
    dict(name="combo_close60_premium0", label="组合: close>MA60 & premium>0", gate="close60+premium0"),
    dict(name="combo_indexvol20_close60", label="组合: index_volume>MA20 & close>MA60", gate="indexvol20+close60"),
    dict(name="combo_amount12x_close20", label="组合: amount>1.2×MA20 & close>MA20", gate="amount12x+close20"),
    dict(name="combo_lowvol_close60", label="组合: vol20<中位数 & close>MA60", gate="lowvol+close60"),
    dict(name="combo_adx20_amount20", label="组合: ADX>20 & amount>MA20", gate="adx20+amount20"),
    dict(name="combo_premium0_close120", label="组合: premium>0 & close>MA120", gate="premium0+close120"),
    dict(name="combo_amount20_indexvol20", label="组合: amount>MA20 & index_volume>MA20", gate="amount20+indexvol20"),
    dict(name="combo_ma20_60_amount20", label="组合: MA20>MA60 & amount>MA20", gate="ma20_60+amount20"),
]


def gate_series(ind: pd.DataFrame, key: str) -> np.ndarray:
    return GATE_DEFS[key](ind).fillna(False).to_numpy().astype(bool)


def build_candidates(ind: pd.DataFrame) -> tuple[list[dict], np.ndarray]:
    base = momentum_signal(ind["close"])
    cands = []
    for spec in CANDIDATE_SPECS:
        sig = base.copy() if spec["gate"] is None else base * gate_series(ind, spec["gate"]).astype(float)
        cands.append(dict(name=spec["name"], label=spec["label"], gate=spec["gate"], signal=sig))
    return cands, np.vstack([c["signal"] for c in cands])


# ================================================================== walk-forward 折
def make_date_folds(ref_dates: pd.Series, train: int, test: int, step: int, min_frac: float = 0.5) -> list[dict]:
    """在参考标的上按 bar 数切折，返回「日期边界」定义，供任何标的地图化。"""
    n = len(ref_dates)
    folds = []
    start, k = 0, 0
    while start + train < n:
        te0 = start + train
        te1 = min(te0 + test, n)
        if te1 - te0 >= max(1, int(test * min_frac)):
            folds.append(dict(idx=k,
                              train_start=str(ref_dates.iloc[start])[:10],
                              train_end=str(ref_dates.iloc[te0 - 1])[:10],
                              test_start=str(ref_dates.iloc[te0])[:10],
                              test_end=str(ref_dates.iloc[te1 - 1])[:10],
                              ref_train_bars=te0 - start, ref_test_bars=te1 - te0))
            k += 1
        start += step
    return folds


def map_folds(dates: pd.Series, date_folds: list[dict]) -> list[dict]:
    """把日期边界的折映射到某标的的实际 bar 下标（缺失交易日自动容忍）。"""
    d = pd.to_datetime(dates).to_numpy()
    folds = []
    for f in date_folds:
        tr0 = int(np.searchsorted(d, np.datetime64(f["train_start"]), side="left"))
        tr1 = int(np.searchsorted(d, np.datetime64(f["test_start"]), side="left"))
        te1 = int(np.searchsorted(d, np.datetime64(f["test_end"]), side="right"))
        if tr1 <= tr0 or te1 <= tr1:
            continue
        folds.append(dict(f, tr0=tr0, tr1=tr1, te0=tr1, te1=te1,
                          train_bars=tr1 - tr0, test_bars=te1 - tr1))
    return folds


def load_instrument(code: str) -> pd.DataFrame:
    """读特征 -> 全历史算指标（因子预热不受研究窗口截断）-> 截取研究窗口。"""
    raw = pd.read_csv(SRC / f"features_{code}.csv", parse_dates=["date"]).sort_values("date").reset_index(drop=True)
    ind = build_indicators(raw)
    mask = (ind["date"] >= WINDOW_START) & (ind["date"] <= WINDOW_END)
    return ind[mask].reset_index(drop=True)


def arrays(df: pd.DataFrame):
    return (df["open"].to_numpy(float), df["close"].to_numpy(float), df["volume"].to_numpy(float))


# ================================================================== 逐折选参 / OOS 拼接
def train_select(o, c, v, cands, matrix, fold) -> tuple[int, list[dict]]:
    tr0, tr1 = fold["tr0"], fold["tr1"]
    rows = []
    for j, cand in enumerate(cands):
        res = run_engine(o[tr0:tr1], c[tr0:tr1], v[tr0:tr1], targets_from_signal(matrix[j, tr0:tr1]))
        p = res.perf()
        rows.append(dict(idx=j, name=cand["name"], sharpe=p["sharpe"], annual=p["annual_return"],
                         mdd=p["max_drawdown"], trades=p["trades"], eligible=p["trades"] >= 4))
    eligible = [r for r in rows if r["eligible"]]
    pool = eligible if eligible else rows
    best = max(pool, key=lambda r: (r["sharpe"], r["annual"]))
    return best["idx"], rows


def build_oos_targets(n: int, folds: list[dict], matrix: np.ndarray, chosen: list[int]) -> np.ndarray:
    """把每折选中变体原样应用到其测试窗，拼成一条连续 target 序列。

    target[i] = 第 i 根开盘的目标仓位 = 前一根本折所选变体的 signal（平台引擎语义）。
    折边界用新变体在 te0-1 的 signal —— 该 signal 只用 <= te0-1 的数据，新变体也只由
    训练窗（<= te0-1）选出，因此在 te0 开盘成交不构成前视。
    """
    targets = np.zeros(n)
    for fold, j in zip(folds, chosen):
        te0, te1 = fold["te0"], fold["te1"]
        targets[te0] = matrix[j, te0 - 1]
        if te1 - 1 > te0:
            targets[te0 + 1:te1] = matrix[j, te0:te1 - 1]
    return targets


def fixed_targets(n: int, sig: np.ndarray, os_start: int) -> np.ndarray:
    """固定变体：OOS 之前空仓，OOS 起点按信号开仓（与 v2 同口径）。"""
    targets = targets_from_signal(sig)
    targets[:os_start] = 0.0
    return targets


def fold_stats(equity: np.ndarray, trades: list[dict], folds: list[dict]) -> tuple[list[float], list[float], list[int]]:
    rets, mdds, counts = [], [], []
    for f in folds:
        te0, te1 = f["te0"], f["te1"]
        base = equity[te0 - 1]
        rets.append(round(float(equity[te1 - 1] / base - 1.0), 6))
        seg = equity[te0 - 1:te1]
        mdds.append(round(float((seg / np.maximum.accumulate(seg) - 1.0).min()), 6))
        counts.append(len([t for t in trades if te0 <= t["open_idx"] < te1]))
    return rets, mdds, counts


def win_rate(rets_a: list[float], rets_b: list[float]) -> float:
    return sum(1 for a, b in zip(rets_a, rets_b) if a >= b - 1e-12) / len(rets_a)


def year_returns(equity: np.ndarray, dates: pd.Series, os_start: int, initial: float) -> dict:
    seg_eq = pd.Series(equity[os_start:], index=pd.to_datetime(dates.iloc[os_start:]))
    out, prev = {}, initial
    for year, block in seg_eq.groupby(seg_eq.index.year):
        out[str(year)] = round(float(block.iloc[-1] / prev - 1.0), 6)
        prev = block.iloc[-1]
    return out


def bootstrap_annual_diff(r2: np.ndarray, r1: np.ndarray, n_boot: int = 4000, seed: int = 42) -> dict:
    rng = np.random.default_rng(seed)
    n = len(r2)
    if n < 30:
        return dict(n=n, note="样本不足")
    idx = rng.integers(0, n, size=(n_boot, n))
    a2 = np.prod(1.0 + r2[idx], axis=1) ** (BARS_PER_YEAR / n) - 1.0
    a1 = np.prod(1.0 + r1[idx], axis=1) ** (BARS_PER_YEAR / n) - 1.0
    d = (a2 - a1) * 100.0
    return dict(n_obs=n, n_boot=n_boot, seed=seed,
                mean_diff_pp=round(float(d.mean()), 3),
                ci95=[round(float(np.percentile(d, 2.5)), 3), round(float(np.percentile(d, 97.5)), 3)],
                prob_v2_better=round(float((d > 0).mean()), 4))


# ================================================================== 单标的完整流程
def run_instrument(code: str, variant: str, date_folds: list[dict], keep_curve: bool = False) -> dict:
    df = load_instrument(code)
    cands, matrix = build_candidates(df)
    o, c, v = arrays(df)
    n = len(df)
    folds = map_folds(df["date"], date_folds)
    os_start, os_end = folds[0]["te0"], folds[-1]["te1"]

    # ---- 逐折：训练窗选参（测试窗完全不参与）
    chosen, fold_table = [], []
    for fold in folds:
        best_idx, rows = train_select(o, c, v, cands, matrix, fold)
        chosen.append(best_idx)
        best = rows[best_idx]
        fold_table.append(dict(
            fold=fold["idx"], train_start=fold["train_start"], train_end=fold["train_end"],
            test_start=fold["test_start"], test_end=fold["test_end"],
            train_bars=fold["train_bars"], test_bars=fold["test_bars"],
            selected=cands[best_idx]["name"], selected_label=cands[best_idx]["label"],
            train_sharpe=best["sharpe"], train_annual=best["annual"], train_mdd=best["mdd"],
            train_trades=best["trades"], train_eligible=best["eligible"],
            top3=[dict(name=r["name"], sharpe=r["sharpe"], trades=r["trades"], eligible=r["eligible"])
                  for r in sorted(rows, key=lambda x: -x["sharpe"])[:3]],
        ))

    # ---- v2（逐折选择拼接）
    v2_res = run_engine(o, c, v, build_oos_targets(n, folds, matrix, chosen))
    v2_rets, v2_mdds, v2_cnt = fold_stats(v2_res.equity, v2_res.trades, folds)
    for row, r, m, k in zip(fold_table, v2_rets, v2_mdds, v2_cnt):
        row.update(oos_return=r, oos_mdd=m, oos_trades=k)
    v2_oos = v2_res.perf(start=os_start)

    # ---- v1 固定对照（同 OOS、同口径）
    v1_res = run_engine(o, c, v, fixed_targets(n, matrix[0], os_start))
    v1_rets, v1_mdds, _ = fold_stats(v1_res.equity, v1_res.trades, folds)
    v1_oos = v1_res.perf(start=os_start)
    # ---- 固定方案 A：只用第 0 折训练窗选出的候选
    fixed_idx, _ = train_select(o, c, v, cands, matrix, folds[0])
    fx_res = run_engine(o, c, v, fixed_targets(n, matrix[fixed_idx], os_start))
    fx_rets, _, _ = fold_stats(fx_res.equity, fx_res.trades, folds)

    # ---- 固定方案 B：30 候选等权投票
    ens_sig = (matrix.mean(axis=0) > 0.5).astype(float)
    ens_res = run_engine(o, c, v, fixed_targets(n, ens_sig, os_start))
    ens_rets, _, _ = fold_stats(ens_res.equity, ens_res.trades, folds)

    # ---- 买入持有（OOS 区间）
    bh = run_engine(o, c, v, np.ones(n)).perf(start=os_start)

    # ---- v1 全窗口（同一标的、同一数据，作为 5 年口径参照）
    v1_full = run_engine(o, c, v, targets_from_signal(matrix[0])).perf()

    # ---- 全样本候选表（透明披露，不作为选择依据）
    selected_names = {cands[j]["name"] for j in chosen}
    full_table = []
    for j, cand in enumerate(cands):
        p = run_engine(o, c, v, targets_from_signal(matrix[j])).perf()
        full_table.append(dict(name=cand["name"], label=cand["label"],
                               annual=p["annual_return"], mdd=p["max_drawdown"], sharpe=p["sharpe"],
                               trades=p["trades"], avg_exposure=p["avg_exposure"],
                               selected=bool(cand["name"] in selected_names)))

    # ---- oracle 诊断：每个候选固定跑 OOS，取事后最优（使用了未来信息，仅诊断）
    oracle_rows = []
    for j, cand in enumerate(cands):
        p = run_engine(o, c, v, fixed_targets(n, matrix[j], os_start)).perf(start=os_start)
        oracle_rows.append(dict(name=cand["name"], annual=p["annual_return"], mdd=p["max_drawdown"],
                                sharpe=p["sharpe"], trades=p["trades"]))
    oracle_best = max(oracle_rows, key=lambda x: x["annual"])

    # ---- bootstrap：OOS 日收益配对重采样
    rr2 = np.diff(v2_res.equity[os_start:]) / v2_res.equity[os_start:-1]
    rr1 = np.diff(v1_res.equity[os_start:]) / v1_res.equity[os_start:-1]
    boot = bootstrap_annual_diff(rr2, rr1)

    out = dict(
        instrument=code, name=INSTRUMENT_NAMES.get(code, code), variant=variant,
        data=dict(rows=n, start=str(df["date"].iloc[0])[:10], end=str(df["date"].iloc[-1])[:10],
                  oos_start=str(df["date"].iloc[os_start])[:10], oos_end=str(df["date"].iloc[os_end - 1])[:10],
                  oos_bars=os_end - os_start),
        folds=fold_table,
        oos=dict(
            v2=v2_oos, v1=v1_oos, v1_full_window=v1_full,
            v2_vs_v1=dict(
                annual_diff_pp=round((v2_oos["annual_return"] - v1_oos["annual_return"]) * 100, 3),
                mdd_diff_pp=round((v2_oos["max_drawdown"] - v1_oos["max_drawdown"]) * 100, 3),
                sharpe_diff=round(v2_oos["sharpe"] - v1_oos["sharpe"], 4),
                trades_diff=v2_oos["trades"] - v1_oos["trades"],
            ),
            buy_hold=bh,
            fold_win_rate=round(win_rate(v2_rets, v1_rets), 4),
            v2_fold_returns=v2_rets, v1_fold_returns=v1_rets,
            v2_fold_mdd=v2_mdds, v1_fold_mdd=v1_mdds,
            v2_year_returns=year_returns(v2_res.equity, df["date"], os_start, COST["initial_capital"]),
            v1_year_returns=year_returns(v1_res.equity, df["date"], os_start, COST["initial_capital"]),
            bootstrap=boot,
        ),
        fixed_fold0=dict(candidate=cands[fixed_idx]["name"], label=cands[fixed_idx]["label"],
                         oos=fx_res.perf(start=os_start),
                         fold_win_rate=round(win_rate(fx_rets, v1_rets), 4), fold_returns=fx_rets),
        ensemble_all=dict(candidate="ensemble_all_30", oos=ens_res.perf(start=os_start),
                          fold_win_rate=round(win_rate(ens_rets, v1_rets), 4), fold_returns=ens_rets),
        oracle_diagnostic=dict(note="每个候选固定跑 OOS 后取事后最优；使用未来信息，仅用于诊断因子族上限，不参与决策",
                               best=oracle_best, rows=oracle_rows),
        full_sample_table=full_table,
        chosen_sequence=[cands[j]["name"] for j in chosen],
    )
    if keep_curve:
        out["_curve"] = dict(
            dates=[str(x)[:10] for x in df["date"].iloc[os_start:]],
            v2=v2_res.equity[os_start:], v1=v1_res.equity[os_start:], bh=bh_equity(o, c, v, n, os_start),
        )
    return out


INSTRUMENT_NAMES = dict(INSTRUMENTS)


def bh_equity(o, c, v, n, os_start):
    eq = run_engine(o, c, v, np.ones(n)).equity
    return eq[os_start:]


# ------------------------------------------------------------------ 因果性验证
def causality_check(code: str, n_probe: int = 10) -> dict:
    """截断前缀重算：只用 <= t 的数据重算全部候选在 t 日的信号，必须与全量结果一致。"""
    raw = pd.read_csv(SRC / f"features_{code}.csv", parse_dates=["date"]).sort_values("date").reset_index(drop=True)
    ind_full = build_indicators(raw)
    mask = (ind_full["date"] >= WINDOW_START) & (ind_full["date"] <= WINDOW_END)
    ind = ind_full[mask].reset_index(drop=True)
    _, matrix = build_candidates(ind)
    n = len(ind)
    probe = np.linspace(max(220, 10), n - 2, n_probe).astype(int)
    mismatches = []
    for t in probe:
        cut_row = raw.index[raw["date"] == ind["date"].iloc[t]][0]
        sub_ind = build_indicators(raw.iloc[:cut_row + 1].copy())
        sub_mask = (sub_ind["date"] >= WINDOW_START) & (sub_ind["date"] <= WINDOW_END)
        sub_win = sub_ind[sub_mask].reset_index(drop=True)
        if len(sub_win) == 0:
            continue
        _, sub_matrix = build_candidates(sub_win)
        t_sub = len(sub_win) - 1
        for j in range(matrix.shape[0]):
            if abs(float(matrix[j, t]) - float(sub_matrix[j, t_sub])) > 1e-12:
                mismatches.append(dict(bar=int(t), date=str(ind["date"].iloc[t])[:10],
                                       candidate=int(j), full=float(matrix[j, t]), truncated=float(sub_matrix[j, t_sub])))
    return dict(probe_bars=[int(x) for x in probe], n_candidates=int(matrix.shape[0]),
                mismatches=mismatches, passed=len(mismatches) == 0)


# ------------------------------------------------------------------ 平台引擎一致性验证
def validate_replica() -> dict:
    csi = ROOT / "research" / "csi1000"
    if str(csi) not in sys.path:
        sys.path.insert(0, str(csi))
    import harness  # noqa: PLC0415

    df = pd.read_csv(SRC / "features_512100.csv", parse_dates=["date"])
    df = df[(df["date"] >= WINDOW_START) & (df["date"] <= WINDOW_END)].reset_index(drop=True)
    frame = pd.DataFrame({
        "time": df["date"].dt.strftime("%Y-%m-%dT00:00"), "date": df["date"],
        "open": df["open"], "high": df["high"], "low": df["low"],
        "close": df["close"], "volume": df["volume"], "amount": df["amount"],
    })
    frame["open_interest"] = 0.0
    sig = momentum_signal(df["close"])
    platform = harness.run_backtest(frame, pd.Series(sig), harness.make_config())
    replica = run_engine(frame["open"].to_numpy(float), frame["close"].to_numpy(float),
                         frame["volume"].to_numpy(float), targets_from_signal(sig)).perf()
    pm = platform["metrics"]
    ok = (abs(pm["annual_return"] - replica["annual_return"]) < 0.003
          and abs(pm["max_drawdown"] - replica["max_drawdown"]) < 0.003
          and abs(pm["trade_count"] - replica["trades"]) <= 2)
    return dict(
        passed=bool(ok),
        platform=dict(annual_return=pm["annual_return"], max_drawdown=pm["max_drawdown"],
                      sharpe=pm["sharpe_ratio"], trades=pm["trade_count"],
                      total_return=pm["total_return"], final_equity=pm["final_equity"]),
        replica=dict(annual_return=replica["annual_return"], max_drawdown=replica["max_drawdown"],
                     sharpe=replica["sharpe"], trades=replica["trades"],
                     total_return=replica["total_return"]),
        note="平台引擎 = DomesticEventEngine（t 日信号、t+1 开盘成交、0.03% 佣金/最低5元、1bp 滑点、95% 仓位、100 股整手、T+1、期末强平）",
    )


# ------------------------------------------------------------------ 决策规则
def decide(primary: dict, cross: dict) -> dict:
    """严格按预注册规则判定。"""
    main = primary["oos"]
    ann_diff = main["v2_vs_v1"]["annual_diff_pp"]
    mdd_diff = main["v2_vs_v1"]["mdd_diff_pp"]
    fwr = main["fold_win_rate"]
    c_ann = cross["oos"]["v2_vs_v1"]["annual_diff_pp"]
    c_mdd = cross["oos"]["v2_vs_v1"]["mdd_diff_pp"]
    c_fwr = cross["oos"]["fold_win_rate"]

    c1 = ann_diff >= 1.0
    c2 = mdd_diff >= -1.0
    c3 = fwr >= 0.6
    # 跨标的：同样满足前两条 或 至少不劣化
    c4a = (c_ann >= 1.0 and c_mdd >= -1.0)
    c4b = (c_ann >= 0.0 and c_mdd >= -1.0 and c_fwr >= 0.5)
    c4 = bool(c4a or c4b)
    replace = bool(c1 and c2 and c3 and c4)
    return dict(
        rule=dict(
            annual_improve_pp_ge=1.0, mdd_not_worse_pp_ge=-1.0, fold_win_rate_ge=0.6,
            cross_instrument="159845 满足前两条 或 至少不劣化",
        ),
        checks=dict(
            c1_annual_improve=dict(passed=bool(c1), observed=ann_diff, threshold=">= +1.0pp"),
            c2_mdd_not_worse=dict(passed=bool(c2), observed=mdd_diff, threshold=">= -1.0pp"),
            c3_fold_win_rate=dict(passed=bool(c3), observed=fwr, threshold=">= 0.60"),
            c4_cross_instrument=dict(passed=c4, observed=dict(annual_diff_pp=c_ann, mdd_diff_pp=c_mdd,
                                                             fold_win_rate=c_fwr),
                                     detail=dict(passes_first_two=bool(c4a), not_worse=bool(c4b))),
        ),
        decision="替换 v1" if replace else "保留 v1",
        all_passed=replace,
    )


# ------------------------------------------------------------------ 主流程
# ------------------------------------------------------------------ 平台引擎 OOS 复算
def perf_of_equity(eq: np.ndarray) -> dict:
    eq = np.asarray(eq, float)
    if len(eq) < 2:
        return dict(bars=0, annual_return=0.0, max_drawdown=0.0, sharpe=0.0, total_return=0.0)
    rets = np.empty(len(eq))
    rets[0] = 0.0
    rets[1:] = eq[1:] / eq[:-1] - 1.0
    n = len(eq)
    growth = eq[-1] / eq[0]
    peak = np.maximum.accumulate(eq)
    sd = float(rets.std(ddof=1))
    return dict(bars=n, total_return=round(float(growth - 1.0), 6),
                annual_return=round(float(growth ** (BARS_PER_YEAR / n) - 1.0), 6),
                max_drawdown=round(float((eq / peak - 1.0).min()), 6),
                sharpe=round(float((rets.mean() - RF_ANNUAL / BARS_PER_YEAR) / sd * math.sqrt(BARS_PER_YEAR)), 4) if sd > 0 else 0.0)


def platform_oos_check(code: str, variant: str, chosen_names: list[str], replica_oos: dict) -> dict:
    """用平台 DomesticEventEngine 复算 v2（逐折选择拼接）与 v1 的 OOS 曲线，与轻量实现对照。"""
    csi = ROOT / "research" / "csi1000"
    if str(csi) not in sys.path:
        sys.path.insert(0, str(csi))
    import harness  # noqa: PLC0415

    df = load_instrument(code)
    cands, matrix = build_candidates(df)
    idx_of = {c["name"]: i for i, c in enumerate(cands)}
    chosen = [idx_of[n] for n in chosen_names]
    ref = load_instrument("512100")
    folds = map_folds(df["date"], make_date_folds(ref["date"], **FOLD_VARIANTS[variant]))
    n = len(df)
    os_start = folds[0]["te0"]
    frame = pd.DataFrame({
        "time": df["date"].dt.strftime("%Y-%m-%dT00:00"), "date": df["date"],
        "open": df["open"], "high": df["high"], "low": df["low"], "close": df["close"],
        "volume": df["volume"], "amount": df["amount"],
    })
    frame["open_interest"] = 0.0
    oos_date = str(df["date"].iloc[os_start])[:10]

    out = {}
    for label, targets in (("v2", build_oos_targets(n, folds, matrix, chosen)),
                           ("v1", fixed_targets(n, matrix[0], os_start))):
        sig = np.zeros(n)
        sig[:-1] = targets[1:]
        sig[-1] = targets[-1]
        res = harness.run_backtest(frame, pd.Series(sig), harness.make_config(symbol=code))
        eq = res["curve"]["equity"].to_numpy(float)
        p = perf_of_equity(eq[os_start:])
        p["oos_trades"] = len([t for t in res["trades"] if t["open_time"][:10] >= oos_date])
        rep = replica_oos[label]
        p["replica_annual_return"] = rep["annual_return"]
        p["replica_trades"] = rep["trades"]
        p["annual_diff_pp"] = round((p["annual_return"] - rep["annual_return"]) * 100, 3)
        p["trades_diff"] = p["oos_trades"] - rep["trades"]
        p["passed"] = bool(abs(p["annual_diff_pp"]) < 0.3 and abs(p["trades_diff"]) <= 2)
        out[label] = p
    out["passed"] = bool(out["v2"]["passed"] and out["v1"]["passed"])
    out["note"] = ("平台引擎 OOS 复算：把 v2 拼接 target / v1 target 转成平台 signal 序列，"
                   "用 harness.run_backtest（DomesticEventEngine）跑全窗口后取 OOS 段")
    return out


# ------------------------------------------------------------------ SVG 曲线对比（无第三方依赖）
def _svg_curve(cur: dict, path: Path) -> None:
    dates = pd.to_datetime(pd.Series(cur["dates"]))
    v2 = np.asarray(cur["v2"], float)
    v1 = np.asarray(cur["v1"], float)
    bh = np.asarray(cur["bh"], float)
    dd2 = v2 / np.maximum.accumulate(v2) - 1.0
    dd1 = v1 / np.maximum.accumulate(v1) - 1.0
    n = len(v2)
    W, H = 1120, 700
    ml, mr, mt = 78, 26, 74

    def xmap(i, width):
        return ml + i / max(1, n - 1) * width

    def panel(y0, h, series, ymin, ymax, title, fmt, colors, labels):
        pw = W - ml - mr
        out = [f'<text x="{ml}" y="{y0 - 10}" font-size="14" fill="#333">{title}</text>']
        # y 轴网格
        for k in range(5):
            val = ymin + (ymax - ymin) * k / 4
            y = y0 + h - (val - ymin) / (ymax - ymin) * h if ymax > ymin else y0 + h
            out.append(f'<line x1="{ml}" y1="{y:.1f}" x2="{W - mr}" y2="{y:.1f}" stroke="#e6e6e6" stroke-width="1"/>')
            out.append(f'<text x="{ml - 8}" y="{y + 4:.1f}" font-size="11" fill="#666" text-anchor="end">{fmt(val)}</text>')
        for s, col, lbl in zip(series, colors, labels):
            pts = " ".join(f"{xmap(i, pw):.1f},{y0 + h - (s[i] - ymin) / (ymax - ymin) * h:.1f}" for i in range(n))
            out.append(f'<polyline fill="none" stroke="{col}" stroke-width="1.7" points="{pts}"/>')
            lx = W - mr - 150 * (len(labels) - labels.index(lbl))
            out.append(f'<text x="{lx}" y="{y0 - 10}" font-size="12" fill="{col}">■ {lbl}</text>')
        out.append(f'<rect x="{ml}" y="{y0}" width="{pw}" height="{h}" fill="none" stroke="#bbb"/>')
        return out

    eq_min = min(v2.min(), v1.min(), bh.min())
    eq_max = max(v2.max(), v1.max(), bh.max())
    pad = (eq_max - eq_min) * 0.06
    eq_min, eq_max = eq_min - pad, eq_max + pad
    dd_min = min(dd2.min(), dd1.min()) * 1.08
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="Segoe UI, Arial, sans-serif">',
           f'<rect width="{W}" height="{H}" fill="#ffffff"/>',
           f'<text x="{ml}" y="34" font-size="17" font-weight="bold" fill="#222">'
           f'512100 C1000-MOM10 v2 (multi-factor) vs v1 (momentum only) — strict OOS (walk-forward train504/test126)</text>',
           f'<text x="{ml}" y="54" font-size="12" fill="#666">OOS {cur["dates"][0]} → {cur["dates"][-1]} · '
           f'{len(v2)} bars · costs: 0.03% commission/min 5 CNY, 1bp slippage, 95% position, t+1 open fill</text>']
    svg += panel(mt + 20, 330, [v2, v1, bh], eq_min, eq_max, "Equity (CNY)", lambda x: f"{x/1e6:.2f}M",
                 ["#1f77b4", "#ff7f0e", "#9e9e9e"], ["v2 walk-forward", "v1 momentum", "buy and hold"])
    svg += panel(520, 150, [dd2, dd1], dd_min, 0.0, "Drawdown (%)", lambda x: f"{x*100:.1f}",
                 ["#1f77b4", "#ff7f0e"], ["v2 DD", "v1 DD"])
    # x 轴年份标签
    years = {}
    for i, d in enumerate(dates):
        years.setdefault(d.year, i)
    pw = W - ml - mr
    for yr, i in years.items():
        x = xmap(i, pw)
        svg.append(f'<text x="{x:.1f}" y="{520 + 150 + 18}" font-size="11" fill="#666">{yr}</text>')
    svg.append("</svg>")
    path.write_text("\n".join(svg), encoding="utf-8")


def export_curve(primary: dict) -> None:
    cur = primary["_curve"]
    df = pd.DataFrame(dict(date=cur["dates"], v2_equity=cur["v2"], v1_equity=cur["v1"], buyhold_equity=cur["bh"]))
    for k in ("v2", "v1"):
        eq = df[f"{k}_equity"]
        df[f"{k}_drawdown"] = (eq / eq.cummax() - 1.0).round(6)
    df.to_csv(OUT_DIR / "oos_equity_512100.csv", index=False, encoding="utf-8-sig")
    _svg_curve(cur, OUT_DIR / "oos_equity_compare.svg")
    print("[plot] oos_equity_compare.svg")


def main() -> None:
    t0 = pd.Timestamp.now()
    ref = load_instrument("512100")
    ref_dates = ref["date"]
    date_folds_by_variant = {k: make_date_folds(ref_dates, **p) for k, p in FOLD_VARIANTS.items()}

    results: dict = dict(
        meta=dict(
            title="中证1000 多因子择时 v2 · 滚动 walk-forward 样本外评估",
            generated_at=str(t0)[:19], seed=SEED,
            window=[WINDOW_START, WINDOW_END], cost=COST, rf_annual=RF_ANNUAL,
            fold_variants=FOLD_VARIANTS,
            fold_calendar={k: v for k, v in date_folds_by_variant.items()},
            candidate_count=len(CANDIDATE_SPECS),
            candidates=[dict(name=s["name"], label=s["label"], gate=s["gate"]) for s in CANDIDATE_SPECS],
            decision_rule=dict(annual_improve_pp=1.0, mdd_not_worse_pp=1.0,
                               fold_win_rate_min=0.6,
                               cross_instrument="159845 满足前两条或至少不劣化"),
        ),
        replica_validation=validate_replica(),
        causality_check={},
        primary={}, sensitivity={}, cross_instrument={},
    )
    print("[validate] 平台引擎一致性:", results["replica_validation"]["passed"])
    for code in INSTRUMENTS:
        chk = causality_check(code)
        results["causality_check"][code] = chk
        print(f"[causality] {code} passed={chk['passed']} probes={len(chk['probe_bars'])}")

    # ---- 主标的 512100
    for variant in FOLD_VARIANTS:
        print(f"[run] 512100 {variant} ...")
        out = run_instrument("512100", variant, date_folds_by_variant[variant], keep_curve=(variant.startswith("main")))
        if variant == "main_train504_test126":
            results["primary"] = out
        else:
            results["sensitivity"][variant] = out
        o = out["oos"]
        print("   chosen:", out["chosen_sequence"])
        print("   OOS v2:", o["v2"])
        print("   OOS v1:", {k: o["v1"][k] for k in ("annual_return", "max_drawdown", "sharpe", "trades", "avg_exposure", "total_return")})
        print("   win_rate:", o["fold_win_rate"], "annual_diff_pp:", o["v2_vs_v1"]["annual_diff_pp"])

    # ---- 跨标的 159845（同一折日期）
    cross = {}
    for variant in FOLD_VARIANTS:
        print(f"[cross] 159845 {variant} ...")
        out = run_instrument("159845", variant, date_folds_by_variant[variant])
        cross[variant] = out
        o = out["oos"]
        print("   chosen:", out["chosen_sequence"])
        print("   OOS v2:", o["v2"]["annual_return"], o["v2"]["max_drawdown"], o["v2"]["sharpe"], o["v2"]["trades"])
        print("   OOS v1:", o["v1"]["annual_return"], o["v1"]["max_drawdown"], o["v1"]["sharpe"], o["v1"]["trades"])
        print("   win_rate:", o["fold_win_rate"], "annual_diff_pp:", o["v2_vs_v1"]["annual_diff_pp"])
    results["cross_instrument"] = cross

    # ---- 平台引擎 OOS 复算对照（严格验证轻量实现）
    results["platform_oos_validation"] = {}
    for code in INSTRUMENTS:
        src = results["primary"] if code == "512100" else cross["main_train504_test126"]
        results["platform_oos_validation"][code] = platform_oos_check(
            code, "main_train504_test126", src["chosen_sequence"], src["oos"])
        print(f"[platform-oos] {code} passed={results['platform_oos_validation'][code]['passed']}",
              {k: results["platform_oos_validation"][code][k]["annual_diff_pp"] for k in ("v2", "v1")})

    results["decision"] = decide(results["primary"], cross["main_train504_test126"])
    # 敏感性/固定方案的结论一致性
    results["decision"]["sensitivity_consistency"] = {
        v: dict(annual_diff_pp=results["sensitivity"][v]["oos"]["v2_vs_v1"]["annual_diff_pp"],
                mdd_diff_pp=results["sensitivity"][v]["oos"]["v2_vs_v1"]["mdd_diff_pp"],
                fold_win_rate=results["sensitivity"][v]["oos"]["fold_win_rate"],
                conclusion=("v2优" if results["sensitivity"][v]["oos"]["v2_vs_v1"]["annual_diff_pp"] >= 1.0 else "v2不优"))
        for v in results["sensitivity"]
    }
    results["decision"]["cross_variants"] = {
        v: dict(annual_diff_pp=cross[v]["oos"]["v2_vs_v1"]["annual_diff_pp"],
                mdd_diff_pp=cross[v]["oos"]["v2_vs_v1"]["mdd_diff_pp"],
                fold_win_rate=cross[v]["oos"]["fold_win_rate"])
        for v in cross
    }
    fx = results["primary"]["fixed_fold0"]
    results["decision"]["fixed_vs_v1"] = dict(
        candidate=fx["candidate"], annual_diff_pp=round((fx["oos"]["annual_return"] - results["primary"]["oos"]["v1"]["annual_return"]) * 100, 3),
        mdd_diff_pp=round((fx["oos"]["max_drawdown"] - results["primary"]["oos"]["v1"]["max_drawdown"]) * 100, 3),
        fold_win_rate=fx["fold_win_rate"])
    ens = results["primary"]["ensemble_all"]
    results["decision"]["ensemble_vs_v1"] = dict(
        annual_diff_pp=round((ens["oos"]["annual_return"] - results["primary"]["oos"]["v1"]["annual_return"]) * 100, 3),
        mdd_diff_pp=round((ens["oos"]["max_drawdown"] - results["primary"]["oos"]["v1"]["max_drawdown"]) * 100, 3),
        fold_win_rate=ens["fold_win_rate"])

    export_curve(results["primary"])
    results["primary"].pop("_curve", None)

    with open(OUT_JSON, "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=2, default=str)
    print("[decision]", json.dumps(results["decision"]["checks"], ensure_ascii=False))
    print("[decision]", results["decision"]["decision"])
    print(f"[done] {OUT_JSON} ({pd.Timestamp.now() - t0})")


if __name__ == "__main__":
    main()
