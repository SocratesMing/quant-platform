"""生猪（LH）反转趋势策略：多趋势指标共振 + 反转确认 + 仓单过滤。

策略思想
--------
生猪期货趋势性强（上涨/下跌都能走出较长趋势），但直接追涨杀跌容易被震荡打脸。
本策略用 5 个趋势指标（EMA 快慢、MACD、ADX/DMI、唐奇安通道、回归斜率）合成方向分数：
    - 分数向上突破 +entry_threshold 且至少 min_agree 个指标同向、并且是「从弱转强」的
      反转（前一日分数仍在阈值下方）→ 做多；
    - 分数向下突破 -entry_threshold、多个指标同向、前一日仍在阈值上方 → 做空；
    - 持仓后趋势分数回落到 ±exit_threshold 以内、跌破 ATR 移动止损、或长周期方向过滤
      不再支持 → 平仓空仓；
    - 没有形成反转确认时保持空仓（不追涨杀跌）。

仓单数据
--------
注册仓单高/增加 → 可交割供给压力偏空；仓单低/减少 → 偏多。仓单分数以 receipt_weight
并入方向分数，并用 receipt_gate 做过滤（例如仓单极端偏空时不允许做多）。
仓单数据默认滞后 1 个交易日使用，避免收盘后公布数据被当日信号提前使用。

参数
----
见 :class:`ReversalParams`；所有参数在 IS 上做随机搜索寻优，OOS 只报告。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from . import indicators as ind
from .receipts import align_receipts


@dataclass
class ReversalParams:
    # ---- 趋势指标 ----
    ema_fast: int = 20
    ema_slow: int = 60
    macd_fast: int = 12
    macd_slow: int = 26
    macd_signal: int = 9
    adx_n: int = 14
    adx_min: float = 12.0
    don_n: int = 20
    slope_n: int = 20
    # ---- 反转 / 持仓 ----
    entry_threshold: float = 0.35
    exit_threshold: float = 0.15
    min_agree: int = 3
    confirm_days: int = 2
    atr_n: int = 14
    atr_stop: float = 4.0
    ma_filter_n: int = 0          # 0=关闭；否则用 EMA(n) 做多空方向过滤
    # ---- 仓单 ----
    receipt_weight: float = 0.20
    receipt_gate: float = 0.60    # 多头要求 receipt_score >= -gate；空头 <= gate
    receipt_lag: int = 1
    # ---- 指标权重（固定，保证可解释） ----
    weights: dict[str, float] = field(
        default_factory=lambda: {"ema": 0.25, "macd": 0.15, "dmi": 0.20, "don": 0.20, "slope": 0.20}
    )

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if k != "weights"} | {"weights": dict(self.weights)}


def _component_signals(df: pd.DataFrame, p: ReversalParams) -> dict[str, np.ndarray]:
    # 参数可能来自 pandas/numpy（寻优结果），统一转成 Python int/float
    atr_n, ema_fast, ema_slow = int(p.atr_n), int(p.ema_fast), int(p.ema_slow)
    macd_fast, macd_slow, macd_sig_n = int(p.macd_fast), int(p.macd_slow), int(p.macd_signal)
    adx_n, don_n, slope_n = int(p.adx_n), int(p.don_n), int(p.slope_n)
    ma_filter_n = int(p.ma_filter_n)
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    atr14 = ind.atr(high, low, close, atr_n)
    atr_pct = np.where(close > 0, atr14 / close, np.nan)

    ema_f, ema_s = ind.ema(close, ema_fast), ind.ema(close, ema_slow)
    ema_sig = np.clip((ema_f - ema_s) / (2.0 * atr14), -1.0, 1.0)

    _, _, hist = ind.macd(close, macd_fast, macd_slow, macd_sig_n)
    macd_sig = np.clip(hist / (2.0 * atr14), -1.0, 1.0)

    adx14, pdi, mdi = ind.adx(high, low, close, adx_n)
    dmi_sig = np.clip((pdi - mdi) / 30.0, -1.0, 1.0)

    don_up, don_dn = ind.donchian(high, low, don_n)
    width = np.where((don_up - don_dn) > 1e-12, don_up - don_dn, np.nan)
    don_sig = np.clip(2.0 * (close - don_dn) / width - 1.0, -1.0, 1.0)

    slope = ind.slope(close, slope_n)
    slope_unit = np.where(atr_pct > 1e-12, atr_pct / np.sqrt(slope_n), np.nan)
    slope_sig = np.clip(slope / (2.0 * slope_unit), -1.0, 1.0)

    return {
        "ema": ema_sig,
        "macd": macd_sig,
        "dmi": dmi_sig,
        "don": don_sig,
        "slope": slope_sig,
        "atr": atr14,
        "atr_pct": atr_pct,
        "adx": adx14,
        "pdi": pdi,
        "mdi": mdi,
        "ema_fast": ema_f,
        "ema_slow": ema_s,
        "ma": ind.ema(close, ma_filter_n) if ma_filter_n and ma_filter_n > 0 else np.full(len(close), np.nan),
    }


def _combine(components: dict[str, np.ndarray], p: ReversalParams, receipt_score: np.ndarray,
             receipt_available: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    names = ("ema", "macd", "dmi", "don", "slope")
    total_w = sum(p.weights[k] for k in names)
    stacked = np.vstack([components[k] for k in names])
    valid = np.isfinite(stacked)
    weighted = np.zeros(len(stacked[0]))
    for j, k in enumerate(names):
        weighted += np.nan_to_num(components[k], nan=0.0) * p.weights[k]
    base = weighted / total_w
    base[~valid.any(axis=0)] = np.nan

    # 仓单并入：无仓单数据时按可用权重重新归一，不给仓单凭空加权
    combined = base.copy()
    w = float(np.clip(p.receipt_weight, 0.0, 0.8))
    use_rec = receipt_available.astype(bool) & np.isfinite(receipt_score)
    combined[use_rec] = (1.0 - w) * base[use_rec] + w * receipt_score[use_rec]

    long_agree = np.zeros(len(base), dtype=int)
    short_agree = np.zeros(len(base), dtype=int)
    for j, k in enumerate(names):
        sig = components[k]
        long_agree += (sig > 0.05).astype(int)
        short_agree += (sig < -0.05).astype(int)
    return np.clip(combined, -1.0, 1.0), base, long_agree, short_agree


def generate_reversal_signals(
    df: pd.DataFrame,
    receipts: pd.DataFrame | None = None,
    params: ReversalParams | None = None,
) -> pd.DataFrame:
    """生成逐日目标仓位与决策明细（target[T] 在 T+1 开盘执行）。"""
    p = params or ReversalParams()
    n = len(df)
    comp = _component_signals(df, p)
    close = df["close"].to_numpy(float)
    high = df["high"].to_numpy(float)
    low = df["low"].to_numpy(float)
    atr = comp["atr"]

    rec = align_receipts(df["date"].tolist(), receipts, lag_days=p.receipt_lag) if receipts is not None else None
    if rec is not None:
        receipt_score = rec["receipt_score"].to_numpy(float)
        receipt_available = rec["receipt_available"].to_numpy(bool)
        receipt_level = rec["receipt"].to_numpy(float)
        receipt_pct = rec["receipt_pct"].to_numpy(float)
        receipt_chg20 = rec["receipt_chg_20"].to_numpy(float)
    else:
        receipt_score = np.zeros(n)
        receipt_available = np.zeros(n, dtype=bool)
        receipt_level = np.full(n, np.nan)
        receipt_pct = np.full(n, np.nan)
        receipt_chg20 = np.full(n, np.nan)

    score, base, long_agree, short_agree = _combine(comp, p, receipt_score, receipt_available)
    adx14, ma = comp["adx"], comp["ma"]
    ma_on = p.ma_filter_n and p.ma_filter_n > 0

    target = np.zeros(n, dtype=int)
    state = 0
    anchor = 0.0
    pending_dir = 0
    pending_count = 0
    entry_price = 0.0
    stop_price = np.nan
    state_log = np.zeros(n, dtype=int)

    for i in range(n):
        c = close[i]
        a = atr[i]
        if (not np.isfinite(score[i]) or not np.isfinite(adx14[i]) or not np.isfinite(a)
                or not np.isfinite(comp["ema_slow"][i]) or not np.isfinite(comp["don"][i])):
            target[i] = 0
            state = 0
            state_log[i] = 0
            continue

        s = float(score[i])
        s_prev = float(score[i - 1]) if i > 0 and np.isfinite(score[i - 1]) else 0.0

        # 1) ATR 移动止损
        if state > 0:
            anchor = max(anchor, c)
            stop_price = anchor - p.atr_stop * a
            if c < stop_price:
                state = 0
        elif state < 0:
            anchor = min(anchor, c)
            stop_price = anchor + p.atr_stop * a
            if c > stop_price:
                state = 0

        # 2) 趋势衰减 / 长周期过滤离场
        if state > 0 and s < p.exit_threshold:
            state = 0
        elif state < 0 and s > -p.exit_threshold:
            state = 0
        if ma_on:
            if state > 0 and c < ma[i]:
                state = 0
            elif state < 0 and c > ma[i]:
                state = 0

        # 3) 反转确认条件
        ma_ok_long = (not ma_on) or c > ma[i]
        ma_ok_short = (not ma_on) or c < ma[i]
        rec_ok_long = (not receipt_available[i]) or receipt_score[i] >= -p.receipt_gate
        rec_ok_short = (not receipt_available[i]) or receipt_score[i] <= p.receipt_gate
        adx_ok = adx14[i] >= p.adx_min

        long_base = bool(s >= p.entry_threshold and long_agree[i] >= p.min_agree
                         and ma_ok_long and rec_ok_long and adx_ok)
        short_base = bool(s <= -p.entry_threshold and short_agree[i] >= p.min_agree
                          and ma_ok_short and rec_ok_short and adx_ok)
        # 反转确认：首次上穿/下穿阈值开始计数，之后只要仍满足条件就继续累计
        if long_base:
            if pending_dir == 1:
                pending_count += 1
            elif s_prev < p.entry_threshold:
                pending_dir, pending_count = 1, 1
            else:
                pending_dir, pending_count = 0, 0
        elif short_base:
            if pending_dir == -1:
                pending_count += 1
            elif s_prev > -p.entry_threshold:
                pending_dir, pending_count = -1, 1
            else:
                pending_dir, pending_count = 0, 0
        else:
            pending_dir, pending_count = 0, 0

        confirmed = pending_count >= max(1, int(p.confirm_days))

        # 4) 开仓 / 反手
        if confirmed and pending_dir == 1 and state != 1:
            state = 1
            anchor = c
            stop_price = c - p.atr_stop * a
            entry_price = c
            pending_dir, pending_count = 0, 0
        elif confirmed and pending_dir == -1 and state != -1:
            state = -1
            anchor = c
            stop_price = c + p.atr_stop * a
            entry_price = c
            pending_dir, pending_count = 0, 0

        target[i] = state
        state_log[i] = state

    out = pd.DataFrame(
        {
            "date": df["date"].to_numpy(),
            "target": target,
            "score": score,
            "base_score": base,
            "receipt_score": receipt_score,
            "receipt_available": receipt_available,
            "receipt": receipt_level,
            "receipt_pct": receipt_pct,
            "receipt_chg_20": receipt_chg20,
            "long_agree": long_agree,
            "short_agree": short_agree,
            "adx": adx14,
            "atr": atr,
            "atr_pct": comp["atr_pct"],
            "pdi": comp["pdi"],
            "mdi": comp["mdi"],
            "ema_fast": comp["ema_fast"],
            "ema_slow": comp["ema_slow"],
            "ma_filter": ma,
            "ema_sig": comp["ema"],
            "macd_sig": comp["macd"],
            "dmi_sig": comp["dmi"],
            "don_sig": comp["don"],
            "slope_sig": comp["slope"],
            "state": state_log,
        }
    )
    return out


def latest_snapshot(df: pd.DataFrame, receipts: pd.DataFrame | None, params: ReversalParams,
                    idx: int | None = None) -> dict[str, Any]:
    """生成最新一根/指定 bar 的信号快照（含开平仓动作、指标与仓单状态）。"""
    signals = generate_reversal_signals(df, receipts, params)
    i = len(df) - 1 if idx is None else int(idx)
    row = signals.iloc[i]
    prev_target = int(signals["target"].iloc[i - 1]) if i > 0 else 0
    target = int(row["target"])

    if target == prev_target:
        action = "flat" if target == 0 else ("hold_long" if target > 0 else "hold_short")
    elif target == 0:
        action = "close"
    else:
        action = "open_long" if target > 0 else "open_short"
    return {
        "date": str(row["date"]),
        "close": float(df["close"].iloc[i]),
        "target": target,
        "prev_target": prev_target,
        "action": action,
        "score": round(float(row["score"]), 4),
        "base_score": round(float(row["base_score"]), 4),
        "receipt_score": round(float(row["receipt_score"]), 4),
        "receipt_available": bool(row["receipt_available"]),
        "receipt": None if pd.isna(row["receipt"]) else float(row["receipt"]),
        "receipt_pct": None if pd.isna(row["receipt_pct"]) else round(float(row["receipt_pct"]), 3),
        "receipt_chg_20": None if pd.isna(row["receipt_chg_20"]) else float(row["receipt_chg_20"]),
        "adx": round(float(row["adx"]), 2),
        "atr_pct": round(float(row["atr_pct"]) * 100, 2),
        "pdi": round(float(row["pdi"]), 2),
        "mdi": round(float(row["mdi"]), 2),
        "long_agree": int(row["long_agree"]),
        "short_agree": int(row["short_agree"]),
        "components": {
            "ema": round(float(row["ema_sig"]), 3),
            "macd": round(float(row["macd_sig"]), 3),
            "dmi": round(float(row["dmi_sig"]), 3),
            "don": round(float(row["don_sig"]), 3),
            "slope": round(float(row["slope_sig"]), 3),
        },
        "params": params.to_dict(),
        "signals": signals,
    }
