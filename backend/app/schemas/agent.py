"""问答 Agent 的出入参模型。"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.schemas.market import MarketKey, Period


class AgentChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000, description="用户的自然语言需求")
    thread_id: str | None = Field(default=None, description="多轮对话线程标识，可复用上下文")
    market: MarketKey | None = None
    symbol: str | None = None
    period: Period | None = None
    bars: int | None = Field(default=None, ge=50, le=5000)
    name: str | None = Field(default=None, max_length=120, description="可选：生成的策略名称")
    auto_backtest: bool | None = None
    save_strategy: bool | None = None


class AgentStatus(BaseModel):
    enabled: bool
    configured: bool
    framework: str = "deepagents"
    framework_version: str = ""
    provider: str = "custom"
    provider_label: str = "自定义 / OpenAI 兼容"
    model: str = ""
    base_url: str = ""
    auto_backtest: bool = True
    auto_save_strategy: bool = True
    default_bars: int = 500
    hint: str = ""


class AgentTurnRecord(BaseModel):
    """会话里的一轮：问题 + 助手产出（前端直接回读渲染）。"""

    seq: int
    question: str
    status: str
    payload: dict[str, Any]
    created_at: datetime


class AgentSessionSummary(BaseModel):
    """历史会话列表项。"""

    id: int
    thread_id: str
    title: str
    market: str = ""
    symbol: str = ""
    period: str = ""
    mode: str = ""
    turn_count: int = 0
    preview: str = ""
    created_at: datetime
    updated_at: datetime


class AgentSessionDetail(AgentSessionSummary):
    """历史会话详情：含全部回合。"""

    turns: list[AgentTurnRecord] = Field(default_factory=list)


class AgentSessionCleared(BaseModel):
    removed: int = 0
