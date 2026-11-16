"""大模型提供商预设。

平台使用 OpenAI Chat Completions 兼容协议。这里只收录可直接通过该协议访问
的服务；非兼容原生协议可通过 OpenAI-compatible 网关或「自定义 URL」接入。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class LlmProvider:
    id: str
    label: str
    description: str
    base_url: str = ""
    models: tuple[str, ...] = field(default_factory=tuple)
    api_key_url: str = ""
    docs_url: str = ""
    badge: str = ""
    requires_api_key: bool = True

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["models"] = list(self.models)
        return data


PROVIDERS: tuple[LlmProvider, ...] = (
    LlmProvider(
        id="openai",
        label="OpenAI",
        description="OpenAI 官方 API，OpenAI Chat Completions 兼容。",
        base_url="https://api.openai.com/v1",
        models=("gpt-4.1-mini", "gpt-4.1", "o4-mini"),
        api_key_url="https://platform.openai.com/api-keys",
        docs_url="https://platform.openai.com/docs",
        badge="官方",
    ),
    LlmProvider(
        id="deepseek",
        label="DeepSeek",
        description="DeepSeek 官方 API，适合策略代码生成与推理。",
        base_url="https://api.deepseek.com/v1",
        models=("deepseek-chat", "deepseek-reasoner"),
        api_key_url="https://platform.deepseek.com/api_keys",
        docs_url="https://api-docs.deepseek.com/",
        badge="推荐",
    ),
    LlmProvider(
        id="opencode_go",
        label="OpenCode Go",
        description="OpenCode Go / Go Plus / Go Teams 套餐，支持 Kimi、GLM、DeepSeek、Qwen 等。",
        base_url="https://opencode.ai/inference/go/openai/v1",
        models=(
            "deepseek-v4.1-flash",
            "deepseek-v4-pro",
            "kimi-k3",
            "kimi-k3.1-pro",
            "glm-5.3-flash",
            "glm-5.3",
            "minimax-m3",
            "qwen3.8-flash",
            "gpt-6-luna",
        ),
        api_key_url="https://opencode.ai/console",
        docs_url="https://opencode.ai/docs/console/go/",
        badge="套餐",
    ),
    LlmProvider(
        id="openrouter",
        label="OpenRouter",
        description="一个 Key 切换多个模型提供商，适合对比不同模型。",
        base_url="https://openrouter.ai/api/v1",
        models=(
            "deepseek/deepseek-chat",
            "openai/gpt-4.1-mini",
            "anthropic/claude-sonnet-4",
            "qwen/qwen3-coder",
        ),
        api_key_url="https://openrouter.ai/keys",
        docs_url="https://openrouter.ai/docs",
    ),
    LlmProvider(
        id="dashscope",
        label="阿里云百炼 · 通义千问",
        description="阿里云 DashScope OpenAI 兼容模式。",
        base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        models=("qwen-plus", "qwen-max", "qwen3-coder-plus"),
        api_key_url="https://bailian.console.aliyun.com/",
        docs_url="https://help.aliyun.com/zh/model-studio/compatibility-of-openai-with-dashscope",
    ),
    LlmProvider(
        id="moonshot",
        label="Moonshot · Kimi",
        description="月之暗面 Kimi 官方 OpenAI 兼容接口。",
        base_url="https://api.moonshot.cn/v1",
        models=("kimi-k2.5", "kimi-k2-0905-preview", "moonshot-v1-8k"),
        api_key_url="https://platform.moonshot.cn/console/api-keys",
        docs_url="https://platform.moonshot.cn/docs",
    ),
    LlmProvider(
        id="zhipu",
        label="智谱 GLM",
        description="智谱 BigModel 开放平台 OpenAI 兼容接口。",
        base_url="https://open.bigmodel.cn/api/paas/v4",
        models=("glm-4.5", "glm-4.5-air", "glm-4-plus"),
        api_key_url="https://bigmodel.cn/usercenter/apikeys",
        docs_url="https://open.bigmodel.cn/dev/api",
    ),
    LlmProvider(
        id="siliconflow",
        label="硅基流动",
        description="SiliconFlow 模型广场，支持 DeepSeek、Qwen、Kimi 等。",
        base_url="https://api.siliconflow.cn/v1",
        models=(
            "deepseek-ai/DeepSeek-V3",
            "Qwen/Qwen3-235B-A22B",
            "moonshotai/Kimi-K2-Instruct",
        ),
        api_key_url="https://cloud.siliconflow.cn/account/ak",
        docs_url="https://docs.siliconflow.cn/",
    ),
    LlmProvider(
        id="volcengine",
        label="火山方舟",
        description="火山引擎 Ark OpenAI 兼容接口，模型 ID 通常需要填写推理接入点。",
        base_url="https://ark.cn-beijing.volces.com/api/v3",
        models=("doubao-seed-1-6-250615", "deepseek-v3-250324"),
        api_key_url="https://console.volcengine.com/ark",
        docs_url="https://www.volcengine.com/docs/82379",
    ),
    LlmProvider(
        id="groq",
        label="Groq",
        description="Groq 高速推理 OpenAI 兼容接口，适合低延迟实验。",
        base_url="https://api.groq.com/openai/v1",
        models=("openai/gpt-oss-120b", "llama-3.3-70b-versatile", "qwen/qwen3-32b"),
        api_key_url="https://console.groq.com/keys",
        docs_url="https://console.groq.com/docs",
    ),
    LlmProvider(
        id="together",
        label="Together AI",
        description="Together AI OpenAI 兼容推理平台。",
        base_url="https://api.together.xyz/v1",
        models=("meta-llama/Llama-3.3-70B-Instruct-Turbo", "deepseek-ai/DeepSeek-V3"),
        api_key_url="https://api.together.xyz/settings/api-keys",
        docs_url="https://docs.together.ai/",
    ),
    LlmProvider(
        id="ollama",
        label="Ollama",
        description="本机 Ollama OpenAI 兼容接口；允许不填写 API Key。",
        base_url="http://127.0.0.1:11434/v1",
        models=("qwen3:8b", "llama3.2:3b", "deepseek-r1:7b"),
        docs_url="https://docs.ollama.com/api/openai-compatibility",
        badge="本地",
        requires_api_key=False,
    ),
    LlmProvider(
        id="custom",
        label="自定义 / OpenAI 兼容",
        description="公司网关、vLLM、LM Studio、One API 或任意 OpenAI 兼容地址。",
        badge="自定义",
        requires_api_key=True,
    ),
)

PROVIDER_MAP: dict[str, LlmProvider] = {item.id: item for item in PROVIDERS}


def provider_list() -> list[dict[str, Any]]:
    return [item.to_dict() for item in PROVIDERS]


def get_provider(provider_id: str | None) -> LlmProvider:
    return PROVIDER_MAP.get(str(provider_id or "custom"), PROVIDER_MAP["custom"])


def provider_requires_api_key(provider_id: str | None) -> bool:
    return get_provider(provider_id).requires_api_key


def provider_label(provider_id: str | None) -> str:
    return get_provider(provider_id).label
