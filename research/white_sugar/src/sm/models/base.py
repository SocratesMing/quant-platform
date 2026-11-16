"""模型基类与统一输出契约。

每个模型必须实现::

    targets(df) -> DataFrame
        行数与 df 完全一致（按日期升序），至少包含列：
        - target: int，-1/0/1，表示「该交易日收盘后希望持有的仓位」（次日开盘执行）
        - score : float，[-1, 1]，方向置信度（正=偏多，负=偏空），供综合模型加权
        - reason: str，该交易日的简短中文决策理由（最新一根会展示在日报）
        - confidence: float，[0, 1]，可选，默认取 abs(score)

关键约束（会被测试检查）：
    1. target[t] 只能使用 t 及之前的数据，不能出现未来函数；
    2. target 取值只能是 -1/0/1，且不得为 NaN；
    3. 历史序列与逐日重算结果一致（截断未来数据不改变过去信号）。
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, ClassVar

import numpy as np
import pandas as pd

from ..signals import DailySignal, action_from_positions, validate_target_series


@dataclass
class ModelMeta:
    """模型元信息（日报展示用）。"""

    key: str
    display_name: str
    family: str          # 趋势 / 波段 / 震荡 / 机器学习
    description: str     # 一句话策略逻辑
    params: dict[str, Any]


class BaseModel(ABC):
    """所有日频模型的基类。"""

    key: ClassVar[str] = "base"
    display_name: ClassVar[str] = "基类"
    family: ClassVar[str] = "基类"
    description: ClassVar[str] = ""
    DEFAULT_PARAMS: ClassVar[dict[str, Any]] = {}

    def __init__(self, params: dict[str, Any] | None = None):
        self.params: dict[str, Any] = {**self.DEFAULT_PARAMS, **(params or {})}
        self._cache: tuple[int, pd.DataFrame] | None = None

    # ------------------------------------------------------------ 核心接口
    @abstractmethod
    def targets(self, df: pd.DataFrame) -> pd.DataFrame:
        """返回逐日目标仓位 DataFrame（见模块 docstring）。"""

    def run(self, df: pd.DataFrame) -> pd.DataFrame:
        """调用 targets 并做统一校验 / 标准化。"""
        out = self.targets(df)
        out = self._standardize(df, out)
        return out

    def _standardize(self, df: pd.DataFrame, out: pd.DataFrame) -> pd.DataFrame:
        if out is None or len(out) != len(df):
            raise ValueError(f"{self.key}: targets 返回行数 {0 if out is None else len(out)} != {len(df)}")
        out = out.copy()
        if "date" not in out.columns:
            out["date"] = df["date"].to_numpy()
        out["target"] = pd.to_numeric(out["target"], errors="coerce").fillna(0).round().astype(int)
        validate_target_series(out["target"].to_numpy(), len(df))
        if "score" not in out.columns:
            out["score"] = out["target"].astype(float)
        out["score"] = pd.to_numeric(out["score"], errors="coerce").fillna(0.0)
        out["score"] = out["score"].clip(-1.0, 1.0)
        if "reason" not in out.columns:
            out["reason"] = ""
        out["reason"] = out["reason"].fillna("").astype(str)
        if "confidence" not in out.columns:
            out["confidence"] = out["score"].abs()
        out["confidence"] = pd.to_numeric(out["confidence"], errors="coerce").fillna(0.0).clip(0.0, 1.0)
        base_cols = ["date", "target", "score", "confidence", "reason"]
        extra_cols = [c for c in out.columns if c not in base_cols]
        return out[base_cols + extra_cols].reset_index(drop=True)

    # ------------------------------------------------------------ 最新信号
    def signals(self, df: pd.DataFrame) -> pd.DataFrame:
        """在标准输出上增加 current_position / action 列（逐日信号）。"""
        out = self.run(df)
        current = out["target"].shift(1).fillna(0).astype(int)
        out["current_position"] = current
        out["action"] = [
            action_from_positions(int(c), int(t)).value for c, t in zip(current, out["target"])
        ]
        return out

    def latest_signal(
        self,
        df: pd.DataFrame,
        *,
        generated_at: str | None = None,
        provisional: bool = False,
        data_cutoff: str = "",
        metrics: dict[str, Any] | None = None,
    ) -> DailySignal:
        """生成最新一根 bar 的 DailySignal。"""
        out = self.signals(df)
        last = out.iloc[-1]
        prev = int(out["target"].iloc[-2]) if len(out) > 1 else 0
        current = prev
        target = int(last["target"])
        action = action_from_positions(current, target)
        return DailySignal(
            model_key=self.key,
            display_name=self.display_name,
            family=self.family,
            signal_date=str(last["date"]),
            generated_at=generated_at or "",
            current_position=current,
            target_position=target,
            action=action,
            score=float(last["score"]),
            reason=str(last["reason"]),
            last_price=float(df["close"].iloc[-1]),
            data_cutoff=data_cutoff,
            provisional=provisional,
            extras={
                "confidence": round(float(last["confidence"]), 4),
                "params": {k: (v if isinstance(v, (int, float, str, bool)) else str(v))
                           for k, v in self.params.items()},
            },
            metrics=metrics or {},
        )

    # ------------------------------------------------------------ 元信息
    @property
    def meta(self) -> ModelMeta:
        return ModelMeta(self.key, self.display_name, self.family, self.description, dict(self.params))

    def describe_rules(self) -> str:
        """自然语言规则说明（日报 / README 使用）。"""
        return self.description

    # ------------------------------------------------------------ 工具
    @staticmethod
    def _reason(parts: list[str]) -> str:
        return "；".join([p for p in parts if p])

    @staticmethod
    def _round(x: float | None, nd: int = 2) -> float:
        if x is None or (isinstance(x, float) and (math.isnan(x) or math.isinf(x))):
            return float("nan")
        return round(float(x), nd)


def safe_series(df: pd.DataFrame, col: str) -> np.ndarray:
    return pd.to_numeric(df[col], errors="coerce").to_numpy(dtype="float64")
