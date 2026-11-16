"""震荡模型（oscillation）：ADX 低区间内布林带 + RSI 均值回归。

逐日状态机（只使用当日及之前的数据，target[t] 在 t+1 开盘执行）：

    启用条件: ADX14 < adx_max（震荡/无趋势行情才做均值回归）。
    入场（多）: 收盘价触及/跌破布林下轨（boll_n, boll_k）且 RSI(rsi_n) <= rsi_low → +1；
    入场（空）: 收盘价触及/升破布林上轨且 RSI(rsi_n) >= rsi_high → -1。
    离场: 收盘价回到布林中轨（多：收盘 >= 中轨；空：收盘 <= 中轨）
          或持有满 max_hold 根 K 线（时间止损）
          或触及 ATR 止损（入场收盘价 ∓ atr_stop × ATR14）
          或 ADX14 回升到 adx_max 以上（趋势启动，均值回归失效）。

参数只允许用样本内 IS（2019-01-02~2022-12-31）网格标定，OOS 仅用于报告。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ..indicators import adx, atr, boll, rsi
from .base import BaseModel, safe_series


class OscillationModel(BaseModel):
    key = "oscillation"
    display_name = "震荡模型"
    family = "震荡"
    description = "ADX14 低位时布林带 + RSI(14) 超买超卖均值回归，回中轨/时间止损离场"
    DEFAULT_PARAMS: dict[str, Any] = {
        "boll_n": 15,
        "boll_k": 2.0,
        "rsi_n": 14,
        "rsi_low": 45.0,
        "rsi_high": 60.0,
        "adx_max": 30.0,
        "atr_stop": 2.0,
        "max_hold": 8,
    }

    ADX_N: int = 14
    ATR_N: int = 14

    # ------------------------------------------------------------------ 指标
    def _frames(self, df: pd.DataFrame) -> dict[str, np.ndarray]:
        p = self.params
        high = safe_series(df, "high")
        low = safe_series(df, "low")
        close = safe_series(df, "close")
        mid, upper, lower, bw, pct_b = boll(close, int(p["boll_n"]), float(p["boll_k"]))
        adx14, pdi, mdi = adx(high, low, close, self.ADX_N)
        return {
            "close": close,
            "high": high,
            "low": low,
            "mid": mid,
            "upper": upper,
            "lower": lower,
            "bw": bw,
            "pct_b": pct_b,
            "rsi": rsi(close, int(p["rsi_n"])),
            "adx": adx14,
            "pdi": pdi,
            "mdi": mdi,
            "atr": atr(high, low, close, self.ATR_N),
        }

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _strength(c: float, mid: float, lower: float, rsi_val: float, rsi_low: float) -> float:
        """多头强度 ∈ [0.05, 1]：越低于下轨、RSI 越超卖，强度越高。"""
        band = max(mid - lower, 1e-9)
        depth = float(np.clip((mid - c) / band, 0.0, 1.5))          # 0=中轨, 1=下轨
        rsi_part = float(np.clip((50.0 - rsi_val) / 20.0, 0.0, 1.0))
        return float(np.clip(0.30 + 0.70 * (0.5 * min(depth, 1.0) + 0.5 * rsi_part), 0.05, 1.0))

    def _flat_reason(self, i: int, f: dict[str, np.ndarray]) -> str:
        p = self.params
        c, mid, lower, upper = f["close"][i], f["mid"][i], f["lower"][i], f["upper"][i]
        lo = f["low"][i]
        rsi_v, adx_v = f["rsi"][i], f["adx"][i]
        if adx_v >= float(p["adx_max"]):
            return f"空仓观望：ADX={adx_v:.1f}≥{float(p['adx_max']):.0f}，趋势行情不做均值回归"
        if lo <= lower and rsi_v > float(p["rsi_low"]):
            return f"空仓观望：触及下轨{lower:.0f}但RSI={rsi_v:.1f}未超卖"
        if f["high"][i] >= upper and rsi_v < float(p["rsi_high"]):
            return f"空仓观望：触及上轨{upper:.0f}但RSI={rsi_v:.1f}未超买"
        return f"空仓观望：ADX={adx_v:.1f}，价格{mid:.0f}附近未触及布林轨道"

    # ------------------------------------------------------------------ 核心
    def targets(self, df: pd.DataFrame) -> pd.DataFrame:
        n = len(df)
        if n == 0:
            return pd.DataFrame(columns=["date", "target", "score", "confidence", "reason"])
        f = self._frames(df)
        p = self.params
        close = f["close"]
        high, low = f["high"], f["low"]
        mid, upper, lower = f["mid"], f["upper"], f["lower"]
        rsi_n = f["rsi"]
        adx14, atr14 = f["adx"], f["atr"]

        rsi_low, rsi_high = float(p["rsi_low"]), float(p["rsi_high"])
        adx_max = float(p["adx_max"])
        atr_mult = float(p["atr_stop"])
        max_hold = int(p["max_hold"])

        target = np.zeros(n, dtype=int)
        score = np.zeros(n, dtype=float)
        reason: list[str] = [""] * n

        pos = 0
        entry_i = 0
        entry_px = 0.0
        stop_px = 0.0

        for i in range(n):
            c = close[i]
            if (
                np.isnan(mid[i]) or np.isnan(upper[i]) or np.isnan(lower[i])
                or np.isnan(rsi_n[i]) or np.isnan(adx14[i]) or np.isnan(atr14[i])
            ):
                reason[i] = "指标预热中，保持空仓"
                continue

            # ---------- 1) 离场检查 ----------
            if pos > 0:
                if c >= mid[i]:
                    reason[i] = f"多头平仓：回归中轨{mid[i]:.0f}（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue
                if c <= stop_px:
                    reason[i] = f"多头平仓：触及ATR止损{stop_px:.0f}（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue
                if adx14[i] >= adx_max:
                    reason[i] = f"多头平仓：ADX={adx14[i]:.1f}≥{adx_max:.0f} 趋势启动"
                    pos = 0
                    target[i] = 0
                    continue
                if i - entry_i >= max_hold:
                    reason[i] = f"多头平仓：持有满{max_hold}日时间止损（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue
            elif pos < 0:
                if c <= mid[i]:
                    reason[i] = f"空头平仓：回归中轨{mid[i]:.0f}（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue
                if c >= stop_px:
                    reason[i] = f"空头平仓：触及ATR止损{stop_px:.0f}（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue
                if adx14[i] >= adx_max:
                    reason[i] = f"空头平仓：ADX={adx14[i]:.1f}≥{adx_max:.0f} 趋势启动"
                    pos = 0
                    target[i] = 0
                    continue
                if i - entry_i >= max_hold:
                    reason[i] = f"空头平仓：持有满{max_hold}日时间止损（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue

            # ---------- 2) 入场（仅在 ADX 低位的震荡市；日内触及轨道 + 收盘收回轨道内 + RSI 超买超卖） ----------
            regime_ok = adx14[i] < adx_max
            long_sig = (
                regime_ok and low[i] <= lower[i] and c > lower[i]
                and rsi_n[i] <= rsi_low
            )
            short_sig = (
                regime_ok and high[i] >= upper[i] and c < upper[i]
                and rsi_n[i] >= rsi_high
            )
            if pos == 0 and long_sig:
                pos = 1
                entry_i = i
                entry_px = c
                stop_px = c - atr_mult * atr14[i]
                target[i] = 1
                score[i] = self._strength(c, mid[i], lower[i], rsi_n[i], rsi_low)
                reason[i] = (
                    f"布林下轨做多：低点{low[i]:.0f}≤下轨{lower[i]:.0f}，"
                    f"RSI={rsi_n[i]:.1f}，ADX={adx14[i]:.1f}"
                )
                continue
            if pos == 0 and short_sig:
                pos = -1
                entry_i = i
                entry_px = c
                stop_px = c + atr_mult * atr14[i]
                target[i] = -1
                score[i] = -self._strength(2 * mid[i] - c, mid[i], lower[i], 100.0 - rsi_n[i], rsi_low)
                reason[i] = (
                    f"布林上轨做空：高点{high[i]:.0f}≥上轨{upper[i]:.0f}，"
                    f"RSI={rsi_n[i]:.1f}，ADX={adx14[i]:.1f}"
                )
                continue

            # ---------- 3) 持有 / 空仓 ----------
            target[i] = pos
            if pos > 0:
                score[i] = self._strength(c, mid[i], lower[i], rsi_n[i], rsi_low)
                reason[i] = (
                    f"多头持有第{i - entry_i}日：目标中轨{mid[i]:.0f}，"
                    f"RSI={rsi_n[i]:.1f}，止损{stop_px:.0f}"
                )
            elif pos < 0:
                score[i] = -self._strength(
                    2 * mid[i] - c, mid[i], lower[i], 100.0 - rsi_n[i], rsi_low
                )
                reason[i] = (
                    f"空头持有第{i - entry_i}日：目标中轨{mid[i]:.0f}，"
                    f"RSI={rsi_n[i]:.1f}，止损{stop_px:.0f}"
                )
            else:
                reason[i] = self._flat_reason(i, f)

        return pd.DataFrame(
            {
                "date": df["date"].to_numpy(),
                "target": target,
                "score": np.clip(score, -1.0, 1.0),
                "confidence": np.clip(np.abs(score), 0.0, 1.0),
                "reason": reason,
            }
        )

    # ------------------------------------------------------------------ 说明
    def describe_rules(self) -> str:
        p = self.params
        return (
            f"{self.description}。参数：布林({p['boll_n']},{p['boll_k']:.1f})，"
            f"RSI{p['rsi_n']} 超卖≤{p['rsi_low']:.0f}/超买≥{p['rsi_high']:.0f}，"
            f"ADX14<{p['adx_max']:.0f} 才启用，{p['atr_stop']:.1f}×ATR14 止损，"
            f"最长持有{p['max_hold']}日。"
        )
