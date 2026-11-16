"""信号语义：把「目标仓位」转换成用户可读的 4 类每日信号。

用户口径（每日收盘前给出）：
    - 空仓信号   FLAT ：目标仓位为 0（含保持空仓）
    - 做多信号   LONG ：目标仓位为多（从空仓/空头变为多头）
    - 做空信号   SHORT：目标仓位为空（从空仓/多头变为空头）
    - 持仓不动   HOLD ：已有仓位且目标仓位与当前一致，继续持有

约定：
    position = 1 多头、-1 空头、0 空仓。
    target   = 信号产生后希望持有的仓位（下一交易日执行）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Action(str, Enum):
    """每日四类信号。"""

    FLAT = "flat"
    LONG = "long"
    SHORT = "short"
    HOLD = "hold"

    @property
    def cn(self) -> str:
        return ACTION_CN[self]


ACTION_CN: dict[Action, str] = {
    Action.FLAT: "空仓信号",
    Action.LONG: "做多信号",
    Action.SHORT: "做空信号",
    Action.HOLD: "持仓不动信号",
}

ACTION_EN: dict[Action, str] = {
    Action.FLAT: "FLAT",
    Action.LONG: "LONG",
    Action.SHORT: "SHORT",
    Action.HOLD: "HOLD",
}

ACTION_EMOJI: dict[Action, str] = {
    Action.FLAT: "⬜",
    Action.LONG: "🟥",
    Action.SHORT: "🟩",
    Action.HOLD: "🟦",
}

POS_CN: dict[int, str] = {1: "多头", -1: "空头", 0: "空仓"}
POS_SHORT_CN: dict[int, str] = {1: "多", -1: "空", 0: "空仓"}


def action_from_positions(current: int, target: int) -> Action:
    """根据「当前仓位 → 目标仓位」推断四类信号。"""
    if target == 0:
        return Action.FLAT
    if target == current:
        return Action.HOLD
    if target > 0:
        return Action.LONG
    return Action.SHORT


def position_from_score(score: float, threshold: float) -> int:
    """把 [-1, 1] 的方向得分映射为目标仓位。"""
    if score >= threshold:
        return 1
    if score <= -threshold:
        return -1
    return 0


def validate_target_series(targets: Any, n: int) -> None:
    """校验模型输出的目标仓位序列（-1/0/1、无缺失、长度匹配）。"""
    import numpy as np
    import pandas as pd

    t = np.asarray(targets)
    if len(t) != n:
        raise ValueError(f"target 序列长度 {len(t)} 与行情长度 {n} 不一致")
    if pd.isna(t).any():
        raise ValueError("target 序列含缺失值")
    uniq = set(np.unique(t).tolist())
    if not uniq.issubset({-1.0, 0.0, 1.0}):
        raise ValueError(f"target 只能取 -1/0/1，实际出现 {sorted(uniq)}")


@dataclass
class DailySignal:
    """单个模型在某个交易日的信号输出（日报 / JSON 的最小单元）。"""

    model_key: str
    display_name: str
    family: str
    signal_date: str                 # 决策所属交易日（YYYY-MM-DD）
    generated_at: str                # 信号生成时间（ISO）
    current_position: int            # 决策前（上一交易日收盘后）的模型理论仓位
    target_position: int             # 决策后的目标仓位
    action: Action
    score: float                     # 方向置信度 [-1, 1]
    reason: str                      # 中文决策理由
    last_price: float                # 决策时点价格（收盘价或 14:45 盘中价）
    data_cutoff: str = ""            # 行情数据截止时间（ISO）
    provisional: bool = False        # True=盘中预览（非收盘价）
    extras: dict[str, Any] = field(default_factory=dict)
    metrics: dict[str, Any] = field(default_factory=dict)

    @property
    def action_cn(self) -> str:
        return self.action.cn

    @property
    def action_en(self) -> str:
        return ACTION_EN[self.action]

    @property
    def current_position_cn(self) -> str:
        return POS_CN[self.current_position]

    @property
    def target_position_cn(self) -> str:
        return POS_CN[self.target_position]

    def to_dict(self) -> dict[str, Any]:
        return {
            "model_key": self.model_key,
            "display_name": self.display_name,
            "family": self.family,
            "signal_date": self.signal_date,
            "generated_at": self.generated_at,
            "current_position": self.current_position,
            "current_position_cn": self.current_position_cn,
            "target_position": self.target_position,
            "target_position_cn": self.target_position_cn,
            "action": self.action.value,
            "action_en": self.action_en,
            "action_cn": self.action_cn,
            "score": round(float(self.score), 4),
            "reason": self.reason,
            "last_price": round(float(self.last_price), 2),
            "data_cutoff": self.data_cutoff,
            "provisional": self.provisional,
            "extras": self.extras,
            "metrics": {k: (round(v, 6) if isinstance(v, float) else v)
                        for k, v in self.metrics.items()},
        }
