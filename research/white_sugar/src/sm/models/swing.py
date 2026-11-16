"""波段模型（swing）：唐奇安突破入场 + ATR 止损 + 时间止损，持仓数天。

逐日状态机（只使用当日及之前的数据，target[t] 在 t+1 开盘执行）：

    入场（多）: 收盘价向上突破唐奇安上轨（前 entry 日最高价，不含当日）且为「新突破」
               （前一日收盘仍在通道内），ADX14 >= adx_min；
               若 trend_ma > 0，还要求收盘价位于 trend_ma 均线之上（顺趋势做多）。
    入场（空）: 镜像条件（跌破下轨、位于均线之下）。
    离场（多）: 收盘价跌破唐奇安出场通道下轨（前 exit 日最低价）
               或跌破入场时锁定的 ATR 止损价（入场收盘价 - atr_stop × ATR14）
               或持有满 max_hold 根 K 线（时间止损）。
    离场（空）: 镜像条件。

参数只允许用样本内 IS（2019-01-02~2022-12-31）网格标定，OOS 仅用于报告。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ..indicators import adx, atr, donchian, sma
from .base import BaseModel, safe_series


class SwingModel(BaseModel):
    key = "swing"
    display_name = "波段模型"
    family = "波段"
    description = (
        "唐奇安突破/趋势内入场 + ATR14 止损 + 时间止损，持仓数天"
    )
    DEFAULT_PARAMS: dict[str, Any] = {
        "entry": 20,
        "exit": 16,
        "atr_stop": 3.0,
        "max_hold": 20,
        "trend_ma": 120,
        "adx_min": 15.0,
    }

    ADX_N: int = 14
    ATR_N: int = 14

    # ------------------------------------------------------------------ 指标
    def _frames(self, df: pd.DataFrame) -> dict[str, np.ndarray]:
        p = self.params
        high = safe_series(df, "high")
        low = safe_series(df, "low")
        close = safe_series(df, "close")
        adx14, pdi, mdi = adx(high, low, close, self.ADX_N)
        en_up, en_dn = donchian(high, low, int(p["entry"]))
        ex_up, ex_dn = donchian(high, low, int(p["exit"]))
        trend_ma = int(p["trend_ma"])
        ma = sma(close, trend_ma) if trend_ma > 0 else sma(close, 20)
        return {
            "close": close,
            "adx": adx14,
            "pdi": pdi,
            "mdi": mdi,
            "atr": atr(high, low, close, self.ATR_N),
            "entry_up": en_up,
            "entry_dn": en_dn,
            "exit_up": ex_up,
            "exit_dn": ex_dn,
            "ma": ma,
        }

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _strength(spread_atr: float, adx_val: float) -> float:
        """方向强度 ∈ [0.05, 1]：均线偏离越大、ADX 越高，方向越强。"""
        spread_part = float(np.clip(spread_atr / 4.0, 0.0, 1.0))
        adx_part = float(np.clip((adx_val - 10.0) / 30.0, 0.0, 1.0))
        return float(np.clip(0.35 + 0.65 * (0.5 * spread_part + 0.5 * adx_part), 0.05, 1.0))

    def _flat_reason(self, i: int, f: dict[str, np.ndarray], has_prev: bool) -> str:
        p = self.params
        c = f["close"][i]
        adx_v = f["adx"][i]
        up, dn = f["entry_up"][i], f["entry_dn"][i]
        if adx_v < float(p["adx_min"]):
            return f"空仓观望：ADX={adx_v:.1f}<{float(p['adx_min']):.0f}，波动不足"
        ma = f["ma"][i]
        ma_n = int(p["trend_ma"]) if int(p["trend_ma"]) > 0 else 20
        if c > ma:
            return f"空仓观望：收盘{c:.0f}未创新高{up:.0f}，等待{int(p['entry'])}日突破"
        return f"空仓观望：收盘{c:.0f}位于MA{ma_n}={ma:.0f}下方，等待下破{dn:.0f}"

    # ------------------------------------------------------------------ 核心
    def targets(self, df: pd.DataFrame) -> pd.DataFrame:
        n = len(df)
        if n == 0:
            return pd.DataFrame(columns=["date", "target", "score", "confidence", "reason"])
        f = self._frames(df)
        p = self.params
        close = f["close"]
        adx14, atr14 = f["adx"], f["atr"]
        en_up, en_dn = f["entry_up"], f["entry_dn"]
        ex_up, ex_dn = f["exit_up"], f["exit_dn"]
        ma = f["ma"]

        entry_n = int(p["entry"])
        exit_n = int(p["exit"])
        atr_mult = float(p["atr_stop"])
        max_hold = int(p["max_hold"])
        trend_n = int(p["trend_ma"])
        adx_min = float(p["adx_min"])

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
                i < 1 or np.isnan(adx14[i]) or np.isnan(atr14[i]) or np.isnan(ma[i])
                or np.isnan(en_up[i]) or np.isnan(en_dn[i])
                or np.isnan(ex_up[i]) or np.isnan(ex_dn[i])
                or np.isnan(en_up[i - 1]) or np.isnan(en_dn[i - 1])
            ):
                reason[i] = "指标预热中，保持空仓"
                continue

            # ---------- 1) 离场检查 ----------
            if pos > 0:
                if c < ex_dn[i]:
                    reason[i] = f"多头平仓：跌破{exit_n}日低点{ex_dn[i]:.0f}（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue
                if c < stop_px:
                    reason[i] = f"多头平仓：触及ATR止损{stop_px:.0f}（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue
                if i - entry_i >= max_hold:
                    reason[i] = f"多头平仓：持有满{max_hold}日时间止损（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue
            elif pos < 0:
                if c > ex_up[i]:
                    reason[i] = f"空头平仓：升破{exit_n}日高点{ex_up[i]:.0f}（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue
                if c > stop_px:
                    reason[i] = f"空头平仓：触及ATR止损{stop_px:.0f}（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue
                if i - entry_i >= max_hold:
                    reason[i] = f"空头平仓：持有满{max_hold}日时间止损（收盘{c:.0f}）"
                    pos = 0
                    target[i] = 0
                    continue

            # ---------- 2) 入场（要求「新突破」且满足趋势/ADX 过滤） ----------
            trend_up = trend_n <= 0 or c > ma[i]
            trend_dn = trend_n <= 0 or c < ma[i]
            long_sig = (
                c > en_up[i] and close[i - 1] <= en_up[i - 1]
                and adx14[i] >= adx_min and trend_up
            )
            short_sig = (
                c < en_dn[i] and close[i - 1] >= en_dn[i - 1]
                and adx14[i] >= adx_min and trend_dn
            )
            if pos == 0 and long_sig:
                pos = 1
                entry_i = i
                entry_px = c
                stop_px = c - atr_mult * atr14[i]
                target[i] = 1
                score[i] = self._strength((c - ma[i]) / max(atr14[i], 1e-9), adx14[i])
                reason[i] = (
                    f"多头开仓：突破{entry_n}日高点{en_up[i]:.0f}，"
                    f"ADX={adx14[i]:.1f}，止损{stop_px:.0f}"
                )
                continue
            if pos == 0 and short_sig:
                pos = -1
                entry_i = i
                entry_px = c
                stop_px = c + atr_mult * atr14[i]
                target[i] = -1
                score[i] = -self._strength((ma[i] - c) / max(atr14[i], 1e-9), adx14[i])
                reason[i] = (
                    f"空头开仓：跌破{entry_n}日低点{en_dn[i]:.0f}，"
                    f"ADX={adx14[i]:.1f}，止损{stop_px:.0f}"
                )
                continue

            # ---------- 3) 持有 / 空仓 ----------
            target[i] = pos
            if pos > 0:
                score[i] = self._strength((c - ma[i]) / max(atr14[i], 1e-9), adx14[i])
                pnl = (c - entry_px) / entry_px if entry_px else 0.0
                reason[i] = (
                    f"多头持有第{i - entry_i}日：浮盈{pnl:+.1%}，"
                    f"止损{stop_px:.0f}/{exit_n}日低{ex_dn[i]:.0f}"
                )
            elif pos < 0:
                score[i] = -self._strength((ma[i] - c) / max(atr14[i], 1e-9), adx14[i])
                pnl = (entry_px - c) / entry_px if entry_px else 0.0
                reason[i] = (
                    f"空头持有第{i - entry_i}日：浮盈{pnl:+.1%}，"
                    f"止损{stop_px:.0f}/{exit_n}日高{ex_up[i]:.0f}"
                )
            else:
                reason[i] = self._flat_reason(i, f, i > 0)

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
        trend = f"MA{p['trend_ma']}" if int(p["trend_ma"]) > 0 else "无均线"
        return (
            f"{self.description}。参数：唐奇安{p['entry']}日突破入场，"
            f"{p['exit']}日出场所道，ADX14≥{p['adx_min']:.0f}，{trend} 顺势过滤，"
            f"{p['atr_stop']:.1f}×ATR14 止损，最长持有{p['max_hold']}日。"
        )
