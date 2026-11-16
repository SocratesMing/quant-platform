"""按运行时配置构造 OpenAI 兼容的 ChatModel。"""

from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import urlparse

from app.services.agent.providers import (
    get_provider,
    provider_requires_api_key,
)
from app.services.appconfig import app_config

_OPENCODE_SESSION_ID = uuid.uuid4().hex


class AgentNotConfigured(RuntimeError):
    """大模型未配置，无法调用。"""


def normalize_base_url(raw: str) -> str | None:
    """用户常直接粘贴 ``https://api.deepseek.com``，这里补上 ``/v1``。"""
    text = (raw or "").strip().rstrip("/")
    if not text:
        return None
    if not text.startswith(("http://", "https://")):
        local = text.lower().startswith(("localhost", "127.0.0.1", "[::1]"))
        text = f"{'http' if local else 'https'}://{text}"
    parsed = urlparse(text)
    if parsed.path in ("", "/"):
        text = f"{text}/v1"
    return text


def provider_headers(provider_id: str) -> dict[str, str]:
    headers = {
        "User-Agent": "Quant-Research-Platform/0.2.0",
    }
    if provider_id == "opencode_go":
        headers["x-opencode-session-id"] = _OPENCODE_SESSION_ID
    elif provider_id == "openrouter":
        headers["HTTP-Referer"] = "http://127.0.0.1:5175"
        headers["X-Title"] = "Quant Research Platform"
    return headers


def build_chat_model(
    *,
    max_tokens: int | None = None,
    timeout: float | None = None,
    temperature: float | None = None,
) -> Any:
    cfg = app_config.llm_config()
    provider = get_provider(cfg["provider"])
    if not cfg["api_key"] and provider_requires_api_key(cfg["provider"]):
        raise AgentNotConfigured(
            f"尚未配置 {provider.label} API Key，请在左下角「设置」中填写并保存"
        )
    if not cfg["model"]:
        raise AgentNotConfigured("尚未配置大模型名称，请在左下角「设置」中填写并保存")

    from langchain_openai import ChatOpenAI  # noqa: PLC0415

    return ChatOpenAI(
        model=cfg["model"],
        api_key=cfg["api_key"] or "ollama",
        base_url=normalize_base_url(cfg["base_url"] or provider.base_url),
        default_headers=provider_headers(cfg["provider"]),
        temperature=cfg["temperature"] if temperature is None else temperature,
        max_tokens=cfg["max_tokens"] if max_tokens is None else max_tokens,
        timeout=cfg["timeout"] if timeout is None else timeout,
        max_retries=1,
    )
