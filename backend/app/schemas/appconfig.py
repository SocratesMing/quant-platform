"""设置页的出入参模型。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class SettingsFieldView(BaseModel):
    key: str
    label: str
    group: str
    kind: Literal["str", "bool", "int", "float", "enum", "date"]
    secret: bool = False
    value: Any = None
    configured: bool = False
    source: Literal["stored", "env", "default"] = "default"
    placeholder: str = ""
    description: str = ""
    choices: list[Any] = Field(default_factory=list)
    default: Any = None
    provider: str = ""
    section: str = ""


class SettingsGroupView(BaseModel):
    key: str
    label: str
    description: str = ""
    fields: list[SettingsFieldView] = Field(default_factory=list)


class SecurityInfo(BaseModel):
    encryption: str
    key_source: str
    key_file: str
    settings_file: str
    updated_at: str = ""


class LlmStatus(BaseModel):
    configured: bool = False
    provider: str = "custom"
    provider_label: str = "自定义 / OpenAI 兼容"
    base_url: str = ""
    model: str = ""


class LlmProviderView(BaseModel):
    id: str
    label: str
    description: str = ""
    base_url: str = ""
    models: list[str] = Field(default_factory=list)
    api_key_url: str = ""
    docs_url: str = ""
    badge: str = ""
    requires_api_key: bool = True


class SettingsView(BaseModel):
    groups: list[SettingsGroupView] = Field(default_factory=list)
    security: SecurityInfo
    llm: LlmStatus
    llm_providers: list[LlmProviderView] = Field(default_factory=list)
    stored_fields: list[str] = Field(default_factory=list)


class SettingsUpdate(BaseModel):
    """只提交需要改动的字段；``clear`` 用于显式清除某项。"""

    values: dict[str, Any] = Field(default_factory=dict)
    clear: list[str] = Field(default_factory=list)


class SettingsTestRequest(BaseModel):
    target: Literal[
        "llm",
        "akshare",
        "oanda",
        "polygon",
        "fuyao",
        "ib",
        "email",
        "feishu",
        "wecom",
    ]
    market: str | None = None
    symbol: str | None = None


class SettingsTestResult(BaseModel):
    target: str
    ok: bool
    message: str
    elapsed_ms: float = 0.0
    detail: dict[str, Any] = Field(default_factory=dict)
