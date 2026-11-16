"""策略面板 / 策略管理相关结构。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.market import MarketKey, Period
from app.schemas.notify import SignalNotificationResponse

StrategyStatus = Literal["draft", "running", "stopped", "archived", "error"]


class ParamSpec(BaseModel):
    """策略参数元信息，驱动前端自动生成参数表单。"""

    name: str
    label: str = ""
    type: Literal["int", "float", "bool", "str", "enum"] = "float"
    default: Any = None
    min: float | None = None
    max: float | None = None
    step: float | None = None
    choices: list[Any] = Field(default_factory=list)
    description: str = ""


class StrategyDiagnostic(BaseModel):
    line: int = Field(default=1, ge=1)
    column: int = Field(default=1, ge=1)
    end_line: int | None = Field(default=None, ge=1)
    end_column: int | None = Field(default=None, ge=1)
    severity: Literal["error", "warning", "info"] = "error"
    source: str = "strategy"
    code: str = ""
    message: str


class StrategyAnalyzeRequest(BaseModel):
    code: str = ""


class StrategyAnalyzeResponse(BaseModel):
    ok: bool
    diagnostics: list[StrategyDiagnostic] = Field(default_factory=list)
    param_specs: list[ParamSpec] = Field(default_factory=list)
    definitions: list[str] = Field(default_factory=list)


class StrategyVersionRead(BaseModel):
    id: int
    version_no: int
    code: str
    params: dict[str, Any] = Field(default_factory=dict)
    note: str = ""
    created_at: datetime

    model_config = {"from_attributes": True}


class StrategyRead(BaseModel):
    id: int
    name: str
    description: str = ""
    market: MarketKey
    symbol: str = ""
    period: Period = Period.D1
    status: StrategyStatus = "draft"
    tags: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    latest_version: int = 0
    archived: bool = False
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class StrategyDetail(StrategyRead):
    code: str = ""
    param_specs: list[ParamSpec] = Field(default_factory=list)
    versions: list[StrategyVersionRead] = Field(default_factory=list)
    run_count: int = 0
    last_run_at: datetime | None = None


class StrategyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    description: str = ""
    market: MarketKey = MarketKey.A_SHARE
    symbol: str = ""
    period: Period = Period.D1
    tags: list[str] = Field(default_factory=list)
    params: dict[str, Any] = Field(default_factory=dict)
    code: str | None = None
    template: str | None = Field(default=None, description="使用内置模板：dual_ma / rsi_reversion / breakout")


class StrategyUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    market: MarketKey | None = None
    symbol: str | None = None
    period: Period | None = None
    tags: list[str] | None = None
    params: dict[str, Any] | None = None
    status: StrategyStatus | None = None


class StrategyVersionCreate(BaseModel):
    code: str
    params: dict[str, Any] = Field(default_factory=dict)
    note: str = ""

    @field_validator("code")
    @classmethod
    def _non_empty(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("策略代码不能为空")
        return value


class StrategyActionRequest(BaseModel):
    reason: str = ""


class StrategyFileEntry(BaseModel):
    """策略目录里的一个文件 / 子目录。"""

    path: str
    name: str
    kind: Literal["file", "dir"] = "file"
    parent: str = ""
    size: int = 0
    updated_at: datetime | None = None
    language: str = "text"
    editable: bool = False


class EditorOption(BaseModel):
    key: str
    label: str
    available: bool = False
    command: str = ""


class StrategyWorkspace(BaseModel):
    """策略工作目录视图（策略面板左侧的目录树）。"""

    strategy_id: int
    name: str = ""
    root: str
    relative_root: str = ""
    directory: str = ""
    exists: bool = True
    entries: list[StrategyFileEntry] = Field(default_factory=list)
    editors: list[EditorOption] = Field(default_factory=list)
    default_editor: str = ""
    editable_files: list[str] = Field(default_factory=list)
    updated_at: datetime | None = None


class StrategyFileContent(BaseModel):
    path: str
    content: str = ""
    language: str = "text"
    editable: bool = False
    truncated: bool = False
    size: int = 0
    updated_at: datetime | None = None


class StrategyFileWrite(BaseModel):
    path: str = Field(min_length=1, description="策略目录内的相对路径，目前只允许 strategy.py")
    content: str
    note: str = ""


class WorkspaceOpenRequest(BaseModel):
    editor: str | None = Field(
        default=None, description="explorer / vscode / cursor / pycharm / custom；空则用设置里的默认值"
    )
    path: str | None = Field(default=None, description="目录内的相对路径，空则打开策略目录本身")


class WorkspaceOpenResult(BaseModel):
    ok: bool
    editor: str = ""
    label: str = ""
    path: str = ""
    command: str = ""
    message: str = ""


class DebugRequest(BaseModel):
    code: str | None = None
    params: dict[str, Any] = Field(default_factory=dict)
    market: MarketKey | None = None
    symbol: str | None = None
    period: Period | None = None
    limit: int = Field(default=300, ge=30, le=2000)
    preview_bars: int = Field(default=120, ge=20, le=1000)
    persist: bool = Field(default=False, description="调试通过后是否把代码保存为新版本")


class DebugSignal(BaseModel):
    time: str
    signal: int
    price: float
    reason: str = ""


class DebugResult(BaseModel):
    ok: bool
    message: str = ""
    errors: list[str] = Field(default_factory=list)
    metrics: dict[str, float] = Field(default_factory=dict)
    signals: list[DebugSignal] = Field(default_factory=list)
    tail_equity: list[dict[str, Any]] = Field(default_factory=list)
    param_specs: list[ParamSpec] = Field(default_factory=list)
    saved_version: int | None = None
    notification: SignalNotificationResponse | None = None
    elapsed_ms: float = 0.0
