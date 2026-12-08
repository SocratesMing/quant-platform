"""大模型提供商预设与 URL 归一化。"""

from __future__ import annotations

from app.services.agent.model import normalize_base_url, provider_headers
from app.services.agent.providers import get_provider, provider_list


def test_provider_catalog_contains_mainstream_and_custom() -> None:
    from app.services.appconfig.schema import FIELD_MAP

    providers = {item["id"]: item for item in provider_list()}
    assert {"openai", "deepseek", "opencode_go", "openrouter", "ollama", "custom"} <= set(
        providers
    )
    assert providers["opencode_go"]["label"] == "OpenCode Go"
    assert providers["opencode_go"]["base_url"] == (
        "https://opencode.ai/inference/go/openai/v1"
    )
    assert "kimi-k3" in providers["opencode_go"]["models"]
    assert providers["ollama"]["requires_api_key"] is False
    assert providers["custom"]["base_url"] == ""
    assert set(FIELD_MAP["llm.provider"].choices) == set(providers)


def test_base_url_preserves_custom_paths_and_detects_local_http() -> None:
    assert normalize_base_url("api.deepseek.com") == "https://api.deepseek.com/v1"
    assert normalize_base_url("https://gateway.example.com/custom/v1/") == (
        "https://gateway.example.com/custom/v1"
    )
    assert normalize_base_url("127.0.0.1:8000/v1") == "http://127.0.0.1:8000/v1"
    assert normalize_base_url("localhost:11434") == "http://localhost:11434/v1"


def test_opencode_headers_identify_client_and_stable_session() -> None:
    first = provider_headers("opencode_go")
    second = provider_headers("opencode_go")
    assert first["User-Agent"].startswith("Quant-Research-Platform/")
    assert first["x-opencode-session"]
    assert first["x-opencode-session"] == second["x-opencode-session"]
    assert "x-opencode-session-id" not in first
    assert get_provider("openrouter").label == "OpenRouter"
