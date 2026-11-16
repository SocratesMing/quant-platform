"""WebSocket 行情推送。"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import MarketKey
from app.services.market.quote_hub import quote_hub
from app.services.market.service import market_service, normalize_symbols

router = APIRouter(tags=["行情推送"])
MAX_SYMBOLS_PER_MARKET = 50
MAX_ORDERBOOKS_PER_CLIENT = 10


def _parse_subscriptions(
    rows: Any,
    *,
    fallback_market: MarketKey,
) -> dict[MarketKey, list[str]]:
    """解析多市场订阅，忽略非法市场和空标的。"""
    subscriptions: dict[MarketKey, list[str]] = {}
    if not isinstance(rows, list):
        return subscriptions
    for row in rows[: len(MarketKey)]:
        if not isinstance(row, dict):
            continue
        try:
            market = MarketKey(str(row.get("market") or fallback_market.value))
        except ValueError:
            continue
        symbols = normalize_symbols(row.get("symbols") or [])[:MAX_SYMBOLS_PER_MARKET]
        if symbols:
            subscriptions[market] = symbols
    return subscriptions


def _subscription_payload(subscriptions: dict[MarketKey, list[str]]) -> list[dict[str, Any]]:
    return [
        {"market": market.value, "symbols": symbols}
        for market, symbols in subscriptions.items()
    ]


def _parse_orderbooks(
    rows: Any,
    *,
    fallback_market: MarketKey,
) -> dict[MarketKey, dict[str, int]]:
    books: dict[MarketKey, dict[str, int]] = {}
    if not isinstance(rows, list):
        return books
    count = 0
    for row in rows:
        if count >= MAX_ORDERBOOKS_PER_CLIENT or not isinstance(row, dict):
            break
        try:
            market = MarketKey(str(row.get("market") or fallback_market.value))
        except ValueError:
            continue
        symbol = str(row.get("symbol") or "").strip()
        if not symbol:
            continue
        try:
            depth = max(1, min(int(row.get("depth", 5)), 10))
        except (TypeError, ValueError):
            depth = 5
        books.setdefault(market, {})[symbol] = depth
        count += 1
    return books


def _orderbook_payload(books: dict[MarketKey, dict[str, int]]) -> list[dict[str, Any]]:
    return [
        {"market": market.value, "symbol": symbol, "depth": depth}
        for market, market_books in books.items()
        for symbol, depth in market_books.items()
    ]


@router.websocket("/ws/quotes")
async def quotes_stream(websocket: WebSocket) -> None:
    """兼容单市场旧协议，并支持一条连接动态订阅多个市场。

    旧协议：``?market=a_share&symbols=600519,000001``
    多市场：客户端发送
    ``{"type":"set","subscriptions":[{"market":"a_share","symbols":["600519"]}]}``
    """
    await websocket.accept()
    params = websocket.query_params
    try:
        fallback_market = MarketKey(params.get("market", "a_share"))
    except ValueError:
        await websocket.send_json({"type": "error", "message": "无效的 market 参数"})
        await websocket.close(code=1008)
        return

    try:
        interval = float(params.get("interval", settings.quote_push_interval))
    except ValueError:
        interval = settings.quote_push_interval
    interval = max(0.5, min(interval, 60.0))

    initial_symbols = normalize_symbols(params.get("symbols", ""))
    subscriptions: dict[MarketKey, list[str]] = {}
    if params.get("wait") != "1":
        subscriptions[fallback_market] = (
            initial_symbols
            or market_service.get_market(fallback_market).default_symbols[:5]
        )

    client = quote_hub.register(interval=interval, subscriptions=subscriptions)
    quote_hub.enqueue(
        client,
        {
            "type": "subscribed",
            "interval": interval,
            "subscriptions": _subscription_payload(subscriptions),
            "orderbooks": [],
        },
    )

    async def read_control() -> None:
        nonlocal subscriptions
        while True:
            try:
                message = await websocket.receive_json()
            except WebSocketDisconnect:
                return
            except Exception:  # noqa: BLE001 - 客户端异常断开时安静退出
                return
            if not isinstance(message, dict):
                continue
            message_type = str(message.get("type") or "")
            if message_type == "ping":
                quote_hub.enqueue(client, {"type": "pong"})
                continue
            if message_type == "set":
                subscriptions = _parse_subscriptions(
                    message.get("subscriptions"),
                    fallback_market=fallback_market,
                )
                orderbooks = _parse_orderbooks(
                    message.get("orderbooks"),
                    fallback_market=fallback_market,
                )
                quote_hub.update_subscriptions(
                    client,
                    subscriptions,
                    orderbooks,
                )
                quote_hub.enqueue(
                    client,
                    {
                        "type": "subscribed",
                        "market": fallback_market.value,
                        "subscriptions": _subscription_payload(subscriptions),
                        "orderbooks": _orderbook_payload(orderbooks),
                    },
                )
                continue
            if isinstance(message.get("symbols"), list):
                symbols = normalize_symbols(message["symbols"])[:MAX_SYMBOLS_PER_MARKET]
                subscriptions = {fallback_market: symbols} if symbols else {}
                quote_hub.update_subscriptions(client, subscriptions)
                quote_hub.enqueue(
                    client,
                    {
                        "type": "subscribed",
                        "market": fallback_market.value,
                        "symbols": symbols,
                    },
                )

    async def send_messages() -> None:
        while True:
            payload = await client.queue.get()
            await websocket.send_json(payload)

    control = asyncio.create_task(read_control(), name="quote-control")
    sender = asyncio.create_task(send_messages(), name="quote-sender")
    try:
        done, pending = await asyncio.wait(
            {control, sender},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in done:
            with contextlib.suppress(asyncio.CancelledError, WebSocketDisconnect):
                task.result()
    except WebSocketDisconnect:
        logger.debug("行情订阅断开：{}", list(subscriptions))
    except Exception as exc:  # noqa: BLE001
        logger.warning("行情推送异常：{}", exc)
    finally:
        quote_hub.unregister(client)
        for task in (control, sender):
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, RuntimeError):
                await task
