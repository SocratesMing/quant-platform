"""综合信号：行情状态识别 + 多模型加权投票 + 一致性确认。

思路：
    - 趋势行情（ADX 高、趋势效率高）：趋势/波段模型权重更高；
    - 震荡行情（ADX 低、布林带宽收敛）：震荡模型权重更高；
    - 只有加权方向得分超过阈值、且至少 min_agree 个模型同向时才给出仓位，
      否则空仓 —— 宁可错过，不做低胜率的模糊信号。
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd

from .indicators import adx, boll, efficiency_ratio
from .models.base import BaseModel
from .signals import DailySignal, action_from_positions, position_from_score


class RegimeDetector:
    """行情状态识别：趋势 / 震荡。"""

    def __init__(self, adx_trend: float = 23.0, er_trend: float = 0.30, er_range: float = 0.22):
        self.adx_trend = adx_trend
        self.er_trend = er_trend
        self.er_range = er_range

    def frame(self, df: pd.DataFrame) -> pd.DataFrame:
        h, l, c = df["high"], df["low"], df["close"]
        adx14, pdi, mdi = adx(h, l, c, 14)
        er20 = efficiency_ratio(c, 20)
        _, _, _, bw, _ = boll(c, 20, 2.0)
        bw_rank = pd.Series(bw).rolling(60, min_periods=20).apply(
            lambda a: float((a <= a[-1]).mean()), raw=True
        ).to_numpy()
        trend = (adx14 >= self.adx_trend) & (er20 >= self.er_trend)
        soft_range = (adx14 < self.adx_trend) | (er20 <= self.er_range)
        regime = np.where(trend, "trend", np.where(soft_range, "range", "neutral"))
        return pd.DataFrame(
            {
                "date": df["date"].to_numpy(),
                "adx": adx14,
                "di_plus": pdi,
                "di_minus": mdi,
                "er20": er20,
                "bw": bw,
                "bw_rank": bw_rank,
                "regime": regime,
            }
        )

    def latest(self, df: pd.DataFrame) -> dict[str, Any]:
        f = self.frame(df)
        last = f.iloc[-1]
        label = {"trend": "趋势", "range": "震荡", "neutral": "过渡"}[str(last["regime"])]
        return {
            "regime": str(last["regime"]),
            "label": label,
            "adx": round(float(last["adx"]), 1) if not pd.isna(last["adx"]) else None,
            "er20": round(float(last["er20"]), 3) if not pd.isna(last["er20"]) else None,
            "bw_rank": round(float(last["bw_rank"]), 2) if not pd.isna(last["bw_rank"]) else None,
        }


class EnsembleModel(BaseModel):
    """综合信号模型：包装子模型，按行情状态加权。"""

    key = "ensemble"
    display_name = "综合信号"
    family = "组合"
    description = "行情状态识别（ADX/效率系数/带宽）→ 趋势/震荡切换权重 → 多模型加权投票 + 一致性确认"
    DEFAULT_PARAMS: dict[str, Any] = {
        "enter_threshold": 0.35,
        "min_agree": 2,
        "adx_trend": 23.0,
    }

    def __init__(
        self,
        models: dict[str, BaseModel],
        trend_weights: dict[str, float],
        range_weights: dict[str, float],
        params: dict[str, Any] | None = None,
    ):
        super().__init__(params)
        self.models = models
        self.trend_weights = dict(trend_weights)
        self.range_weights = dict(range_weights)
        self.regime_detector = RegimeDetector(adx_trend=self.params["adx_trend"])
        self._component_cache: tuple[pd.DataFrame, pd.DataFrame] | None = None

    # ---------------------------------------------------------------- 子模型
    def _components(self, df: pd.DataFrame) -> pd.DataFrame:
        """每个子模型的目标仓位与得分（缓存，避免重复计算）。"""
        if self._component_cache is not None and self._component_cache[0] is df:
            return self._component_cache[1]
        cols: dict[str, np.ndarray] = {}
        for name, model in self.models.items():
            out = model.run(df)
            cols[f"target_{name}"] = out["target"].to_numpy()
            cols[f"score_{name}"] = out["score"].to_numpy()
        comp = pd.DataFrame(cols)
        self._component_cache = (df, comp)
        return comp

    def _weights_for(self, regime: str) -> dict[str, float]:
        if regime == "neutral":
            # 过渡行情：趋势权重与震荡权重各半
            raw: dict[str, float] = {}
            for k in set(self.trend_weights) | set(self.range_weights):
                raw[k] = 0.5 * float(self.trend_weights.get(k, 0.0)) + 0.5 * float(
                    self.range_weights.get(k, 0.0)
                )
        else:
            raw = dict(self.trend_weights if regime == "trend" else self.range_weights)
        available = {
            k: float(v) for k, v in raw.items() if k in self.models and float(v) > 0.0
        }
        total = sum(available.values())
        if total <= 0:
            return {k: 1.0 / max(len(self.models), 1) for k in self.models}
        return {k: v / total for k, v in available.items()}

    # ---------------------------------------------------------------- 核心
    def targets(self, df: pd.DataFrame) -> pd.DataFrame:
        comp = self._components(df)
        regime = self.regime_detector.frame(df)
        n = len(df)
        target = np.zeros(n, dtype=int)
        score = np.zeros(n, dtype=float)
        reason: list[str] = [""] * n
        agree_count = np.zeros(n, dtype=int)
        threshold = float(self.params["enter_threshold"])
        min_agree = int(self.params["min_agree"])
        for i in range(n):
            reg = str(regime["regime"].iloc[i])
            w = self._weights_for(reg)
            s = 0.0
            votes = 0
            for name, weight in w.items():
                s += weight * float(comp[f"score_{name}"].iloc[i])
                votes += int(comp[f"target_{name}"].iloc[i])
            score[i] = float(np.clip(s, -1.0, 1.0))
            direction = position_from_score(score[i], threshold)
            same_side = sum(
                1
                for name in w
                if direction != 0 and int(comp[f"target_{name}"].iloc[i]) == direction
            )
            agree_count[i] = same_side
            if direction != 0 and same_side >= min_agree:
                target[i] = direction
            else:
                target[i] = 0
            if i == n - 1:
                cur = int(target[i - 1]) if i > 0 else 0
                act = action_from_positions(cur, int(target[i])).cn
                regime_cn = {"trend": "趋势", "range": "震荡", "neutral": "过渡"}[reg]
                reason[i] = (
                    f"行情={regime_cn}；加权得分={score[i]:+.2f}；"
                    f"同向模型={same_side}/{len(w)}；信号={act}"
                )
        return pd.DataFrame(
            {
                "date": df["date"].to_numpy(),
                "target": target,
                "score": score,
                "confidence": np.abs(score),
                "reason": reason,
                "regime": regime["regime"].to_numpy(),
                "agree": agree_count,
            }
        )

    # ---------------------------------------------------------------- 展示
    def components_latest(self, df: pd.DataFrame) -> list[dict[str, Any]]:
        """最新一根 bar 的各子模型观点（报告用）。"""
        regime = self.regime_detector.latest(df)
        rows = []
        for name, model in self.models.items():
            sig = model.latest_signal(df)
            rows.append(
                {
                    "model_key": name,
                    "display_name": model.display_name,
                    "family": model.family,
                    "current_position": sig.current_position,
                    "target_position": sig.target_position,
                    "action": sig.action.value,
                    "action_cn": sig.action.cn,
                    "score": round(sig.score, 3),
                    "reason": sig.reason,
                }
            )
        return rows

    def latest_signal(
        self,
        df: pd.DataFrame,
        *,
        generated_at: str | None = None,
        provisional: bool = False,
        data_cutoff: str = "",
        metrics: dict[str, Any] | None = None,
    ) -> DailySignal:
        sig = super().latest_signal(
            df, generated_at=generated_at, provisional=provisional,
            data_cutoff=data_cutoff, metrics=metrics,
        )
        sig.extras["regime"] = self.regime_detector.latest(df)
        sig.extras["components"] = self.components_latest(df)
        return sig
