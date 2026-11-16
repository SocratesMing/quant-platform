"""Agent / 模型缓存的轻量容器。

单独放在这里是为了让配置模块可以清缓存，而不必导入 deepagents
（deepagents 首次导入较慢，不应拖慢应用启动）。
"""

from __future__ import annotations

from typing import Any

AGENT_CACHE: dict[str, Any] = {}


def invalidate_agent_cache() -> None:
    AGENT_CACHE.clear()
