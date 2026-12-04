"""设置页的连通性自检：大模型 ping 与单个数据通道取数。

akshare 是内置通道（免费、无密钥），其余是可选的第三方源。
"""

from __future__ import annotations

import asyncio
from typing import Any

from app.core.config import settings
from app.core.logging import logger

PROVIDER_MARKET: dict[str, str] = {
    "akshare": "a_share",
    "fuyao": "a_share",
    "oanda": "forex",
    "polygon": "us_stock",
    "ib": "us_stock",
}


async def probe(
    target: str, *, market: str | None = None, symbol: str | None = None
) -> tuple[bool, str, dict[str, Any]]:
    if target == "llm":
        return await probe_llm()
    if target in {"email", "feishu", "wecom", "local"}:
        from app.services.notify import probe_channel  # noqa: PLC0415

        return await probe_channel(target)
    return await probe_provider(target, market=market, symbol=symbol)


async def probe_llm() -> tuple[bool, str, dict[str, Any]]:
    from app.services.agent.model import build_chat_model  # noqa: PLC0415

    try:
        model = build_chat_model(max_tokens=16, timeout=30.0)
    except Exception as exc:  # noqa: BLE001
        return False, f"大模型配置不完整：{exc}", {}

    from langchain_core.messages import HumanMessage  # noqa: PLC0415

    try:
        reply = await asyncio.wait_for(model.ainvoke([HumanMessage(content="ping，只回复 pong")]), timeout=45)
    except TimeoutError:
        return False, "大模型响应超时（45s），请检查 Base URL / 网络 / 代理", {}
    except Exception as exc:  # noqa: BLE001
        return False, f"大模型调用失败：{type(exc).__name__}: {exc}", {}

    content = reply.content if isinstance(reply.content, str) else str(reply.content)
    return True, "大模型连通，已收到响应", {"model": settings.llm_model, "reply": content[:200]}


async def probe_provider(
    target: str, *, market: str | None = None, symbol: str | None = None
) -> tuple[bool, str, dict[str, Any]]:
    from app.schemas.market import MarketKey, Period  # noqa: PLC0415
    from app.services.market.catalog import MARKET_INFO  # noqa: PLC0415

    if target == "akshare":
        from app.services.market.akshare_source import AkshareAdapter, availability  # noqa: PLC0415

        available, reason = availability()
        if not available:
            return False, reason, {"available": False}
        market_key = _safe_market(market) or MarketKey.A_SHARE
        info = MARKET_INFO[market_key]
        adapter = AkshareAdapter(market_key, info)
    else:
        from app.services.market.providers import PROVIDERS  # noqa: PLC0415

        spec = PROVIDERS.get(target)
        if spec is None:
            return False, f"未知数据源 {target}", {}
        supported, factory, check = spec
        available, reason = check()
        if not available:
            return False, reason, {"available": False}
        market_key = _safe_market(market)
        if market_key is None or market_key not in supported:
            market_key = next(iter(sorted(supported, key=lambda item: item.value)))
        info = MARKET_INFO[market_key]
        try:
            adapter = factory(market_key, info)
        except Exception as exc:  # noqa: BLE001
            return False, f"数据源初始化失败：{exc}", {}
        if adapter is None:
            return False, reason, {"available": False}

    probe_symbol = symbol or info.default_symbols[0]
    try:
        response = await asyncio.wait_for(adapter.kline(probe_symbol, Period.D1, limit=5), timeout=45)
    except TimeoutError:
        return False, f"{target} 取数超时（45s）", {"market": market_key.value, "symbol": probe_symbol}
    except Exception as exc:  # noqa: BLE001
        logger.info("数据源自检失败 {}：{}", target, exc)
        return False, f"{target} 取数失败：{exc}", {"market": market_key.value, "symbol": probe_symbol}

    return (
        True,
        f"{target} 可用，{probe_symbol} 返回 {len(response.bars)} 根 K 线",
        {
            "market": market_key.value,
            "symbol": probe_symbol,
            "bars": len(response.bars),
            "source": response.source,
            "last_close": response.bars[-1].close if response.bars else None,
        },
    )


def _safe_market(raw: str | None):
    from app.schemas.market import MarketKey  # noqa: PLC0415

    if not raw:
        return None
    try:
        return MarketKey(str(raw))
    except ValueError:
        return None
