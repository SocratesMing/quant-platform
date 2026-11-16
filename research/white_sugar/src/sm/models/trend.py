"""趋势模型（trend）：多周期 EMA 定方向 + ADX 趋势过滤 + 唐奇安突破确认 + 吊灯止损退出。

逐日状态机（只使用当日及之前的数据，target[t] 在 t+1 开盘执行）：

    入场（多）: EMA(快) > EMA(慢)
               且 ADX14 >= adx_min（趋势强度足够）
               且 N 日 OLS 斜率 > 0（价格斜率确认为上行）
               且 收盘价 > 唐奇安上轨（前 DONCH_N 日最高价，不含当日）→ 目标 +1
    入场（空）: 镜像条件 → 目标 -1
    离场（多）: 收盘价跌破吊灯止损（最近 CHAND_N 日最高价 - chand_mult × ATR14）
               或收盘价跌破 EMA(慢)；
               min_hold 根 K 线内不因止损离场（给趋势启动留空间）
    离场（空）: 镜像条件
    反手     : 空头持仓时出现多头入场条件（或反之）直接反手；止损离场当根不反手。

参数只允许用样本内 IS（2019-01-02~2022-12-31）网格标定，OOS 仅用于报告。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from ..indicators import adx, atr, chandelier, donchian, ema, rolling_slope
from .base import BaseModel, safe_series


class TrendModel(BaseModel):
    key = "trend"
    display_name = "趋势模型"
    family = "趋势"
    description = (
        "EMA 多周期定方向 + ADX14 趋势过滤 + 唐奇安20日突破确认入场，"
        "吊灯止损/EMA 跌破离场，持仓数周"
    )
    DEFAULT_PARAMS: dict[str, Any] = {
        "ema_fast": 30,
        "ema_slow": 90,
        "adx_min": 18.0,
        "chand_mult": 5.0,
        "slope_n": 20,
        "min_hold": 3,
    }

    # 固定参数（不参与 config 标定）
    ADX_N: int = 14
    ATR_N: int = 14
    DONCH_N: int = 20
    CHAND_N: int = 22

    # ------------------------------------------------------------------ 指标
    def _frames(self, df: pd.DataFrame) -> dict[str, np.ndarray]:
        p = self.params
        high = safe_series(df, "high")
        low = safe_series(df, "low")
        close = safe_series(df, "close")
        adx14, pdi, mdi = adx(high, low, close, self.ADX_N)
        atr14 = atr(high, low, close, self.ATR_N)
        don_up, don_dn = donchian(high, low, self.DONCH_N)
        long_stop, short_stop = chandelier(
            high, low, close, self.CHAND_N, float(p["chand_mult"])
        )
        return {
            "close": close,
            "ema_fast": ema(close, int(p["ema_fast"])),
            "ema_slow": ema(close, int(p["ema_slow"])),
            "adx": adx14,
            "pdi": pdi,
            "mdi": mdi,
            "atr": atr14,
            "don_up": don_up,
            "don_dn": don_dn,
            "long_stop": long_stop,
            "short_stop": short_stop,
            "slope": rolling_slope(close, int(p["slope_n"])),
        }

    # ------------------------------------------------------------------ 工具
    @staticmethod
    def _strength(spread_atr: float, adx_val: float) -> float:
        """方向强度 ∈ [0.05, 1]：ADX 越高、EMA 间距越大，方向越强。"""
        adx_part = float(np.clip((adx_val - 15.0) / 25.0, 0.0, 1.0))
        spread_part = float(np.clip(spread_atr / 3.0, 0.0, 1.0))
        return float(np.clip(0.35 + 0.65 * (0.5 * adx_part + 0.5 * spread_part), 0.05, 1.0))

    def _flat_reason(self, i: int, f: dict[str, np.ndarray]) -> str:
        p = self.params
        c = f["close"][i]
        ef, es = f["ema_fast"][i], f["ema_slow"][i]
        adx_v = f["adx"][i]
        slope = f["slope"][i]
        fast_n, slow_n = int(p["ema_fast"]), int(p["ema_slow"])
        if ef > es:
            if adx_v < float(p["adx_min"]):
                return f"空仓观望：ADX={adx_v:.1f}<{float(p['adx_min']):.0f}，趋势强度不足"
            if slope <= 0:
                return f"空仓观望：EMA{fast_n}>EMA{slow_n} 但日斜率{slope:+.2%}转弱"
            return f"空仓观望：未突破唐奇安上轨{f['don_up'][i]:.0f}（收盘{c:.0f}）"
        if es > ef:
            if adx_v < float(p["adx_min"]):
                return f"空仓观望：ADX={adx_v:.1f}<{float(p['adx_min']):.0f}，趋势强度不足"
            if slope >= 0:
                return f"空仓观望：EMA{fast_n}<EMA{slow_n} 但日斜率{slope:+.2%}转强"
            return f"空仓观望：未跌破唐奇安下轨{f['don_dn'][i]:.0f}（收盘{c:.0f}）"
        return f"空仓观望：EMA{fast_n}/EMA{slow_n} 缠绕，趋势未明"

    # ------------------------------------------------------------------ 核心
    def targets(self, df: pd.DataFrame) -> pd.DataFrame:
        n = len(df)
        if n == 0:
            return pd.DataFrame(
                columns=["date", "target", "score", "confidence", "reason"]
            )
        f = self._frames(df)
        p = self.params
        close = f["close"]
        ema_f, ema_s = f["ema_fast"], f["ema_slow"]
        adx14, atr14 = f["adx"], f["atr"]
        don_up, don_dn = f["don_up"], f["don_dn"]
        long_stop, short_stop = f["long_stop"], f["short_stop"]
        slope = f["slope"]

        fast_n, slow_n = int(p["ema_fast"]), int(p["ema_slow"])
        adx_min = float(p["adx_min"])
        min_hold = max(int(p["min_hold"]), 0)

        target = np.zeros(n, dtype=int)
        score = np.zeros(n, dtype=float)
        reason: list[str] = [""] * n

        pos = 0          # 上一交易日收盘后的模型持仓
        entry_i = 0      # 开仓 bar 序号

        for i in range(n):
            c = close[i]
            a = atr14[i]
            if (
                np.isnan(adx14[i]) or np.isnan(a) or np.isnan(slope[i])
                or np.isnan(don_up[i]) or np.isnan(don_dn[i])
                or np.isnan(long_stop[i])
            ):
                reason[i] = "指标预热中，保持空仓"
                continue

            # ---------- 1) 离场检查（持仓满 min_hold 根才允许止损） ----------
            if pos > 0 and (i - entry_i) >= min_hold:
                if c < long_stop[i]:
                    reason[i] = f"多头平仓：收盘{c:.0f}跌破吊灯止损{long_stop[i]:.0f}"
                    pos = 0
                    target[i] = 0
                    continue
                if c < ema_s[i]:
                    reason[i] = f"多头平仓：收盘{c:.0f}跌破EMA{slow_n}={ema_s[i]:.0f}"
                    pos = 0
                    target[i] = 0
                    continue
            elif pos < 0 and (i - entry_i) >= min_hold:
                if c > short_stop[i]:
                    reason[i] = f"空头平仓：收盘{c:.0f}升破吊灯止损{short_stop[i]:.0f}"
                    pos = 0
                    target[i] = 0
                    continue
                if c > ema_s[i]:
                    reason[i] = f"空头平仓：收盘{c:.0f}升破EMA{slow_n}={ema_s[i]:.0f}"
                    pos = 0
                    target[i] = 0
                    continue

            # ---------- 2) 入场 / 反手 ----------
            long_ok = (
                ema_f[i] > ema_s[i]
                and adx14[i] >= adx_min
                and slope[i] > 0
                and c > don_up[i]
            )
            short_ok = (
                ema_s[i] > ema_f[i]
                and adx14[i] >= adx_min
                and slope[i] < 0
                and c < don_dn[i]
            )
            strength = self._strength(abs(ema_f[i] - ema_s[i]) / max(a, 1e-9), adx14[i])

            if long_ok and pos != 1:
                if pos < 0:
                    reason[i] = f"空头反手做多：EMA{fast_n}>EMA{slow_n}，ADX={adx14[i]:.1f}"
                else:
                    reason[i] = (
                        f"多头开仓：EMA{fast_n}>{ema_f[i]:.0f}>EMA{slow_n}，"
                        f"ADX={adx14[i]:.1f}，突破上轨{don_up[i]:.0f}"
                    )
                pos = 1
                entry_i = i
                target[i] = 1
                score[i] = strength
                continue
            if short_ok and pos != -1:
                if pos > 0:
                    reason[i] = f"多头反手做空：EMA{fast_n}<EMA{slow_n}，ADX={adx14[i]:.1f}"
                else:
                    reason[i] = (
                        f"空头开仓：EMA{fast_n}={ema_f[i]:.0f}<EMA{slow_n}={ema_s[i]:.0f}，"
                        f"ADX={adx14[i]:.1f}，跌破下轨{don_dn[i]:.0f}"
                    )
                pos = -1
                entry_i = i
                target[i] = -1
                score[i] = -strength
                continue

            # ---------- 3) 持有 / 空仓 ----------
            target[i] = pos
            if pos > 0:
                score[i] = self._strength((ema_f[i] - ema_s[i]) / max(a, 1e-9), adx14[i])
                reason[i] = (
                    f"多头持有第{i - entry_i}日：吊灯止损{long_stop[i]:.0f}，"
                    f"EMA{slow_n}={ema_s[i]:.0f}"
                )
            elif pos < 0:
                score[i] = -self._strength((ema_s[i] - ema_f[i]) / max(a, 1e-9), adx14[i])
                reason[i] = (
                    f"空头持有第{i - entry_i}日：吊灯止损{short_stop[i]:.0f}，"
                    f"EMA{slow_n}={ema_s[i]:.0f}"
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
            f"{self.description}。参数：EMA{p['ema_fast']}/EMA{p['ema_slow']}，"
            f"ADX14≥{p['adx_min']:.0f}，唐奇安{p['slope_n']}日斜率确认，"
            f"吊灯止损{p['chand_mult']:.1f}×ATR，最短持有{p['min_hold']}日。"
        )
