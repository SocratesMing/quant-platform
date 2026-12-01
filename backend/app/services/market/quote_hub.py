"""跨 WebSocket 连接的行情订阅聚合。"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.core.logging import logger
from app.schemas.market import MarketKey, OrderBookResponse, QuoteSnapshot
from app.services.market.base import use_background_pool
from app.services.market.service import market_service

QuoteLoader = Callable[[MarketKey, list[str]], Awaitable[list[QuoteSnapshot]]]
BookLoader = Callable[[MarketKey, str, int], Awaitable[OrderBookResponse]]


@dataclass(slots=True)
class QuoteClient:
    client_id: int
    interval: float
    subscriptions: dict[MarketKey, list[str]]
    orderbooks: dict[MarketKey, dict[str, int]]
    queue: asyncio.Queue[dict[str, Any]] = field(
        default_factory=lambda: asyncio.Queue(maxsize=4)
    )
    last_sent_at: float = 0.0
    last_books: dict[tuple[MarketKey, str, int], str] = field(default_factory=dict)


class QuoteHub:
    """一个进程内只跑一条聚合轮询，向上游请求所有连接订阅的并集。"""

    def __init__(
        self,
        loader: QuoteLoader | None = None,
        book_loader: BookLoader | None = None,
        *,
        min_interval: float = 0.5,
        max_interval: float = 60.0,
    ) -> None:
        self._loader = loader or market_service.quotes
        self._book_loader = book_loader or market_service.orderbook
        self._min_interval = min_interval
        self._max_interval = max_interval
        self._clients: dict[int, QuoteClient] = {}
        self._task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self._next_id = 0
        # 市场连续取数失败时的退避表：避免挂掉的市场（如夜间超时的期货）每 2 秒打满线程池
        self._market_backoff: dict[MarketKey, tuple[int, float]] = {}

    @property
    def client_count(self) -> int:
        return len(self._clients)

    def stats(self) -> dict[str, object]:
        """返回 WS 行情聚合 Hub 的实时订阅与退避状态，供诊断接口使用。"""
        markets: dict[str, int] = {}
        orderbooks = 0
        for client in self._clients.values():
            for market, symbols in client.subscriptions.items():
                markets[market.value] = markets.get(market.value, 0) + len(symbols)
            orderbooks += sum(len(items) for items in client.orderbooks.values())
        return {
            "clients": len(self._clients),
            "running": self._task is not None and not self._task.done(),
            "subscribed_markets": markets,
            "orderbooks": orderbooks,
            "backoff_markets": {
                market.value: {"fails": fails}
                for market, (fails, _until) in self._market_backoff.items()
            },
        }

    def register(
        self,
        *,
        interval: float,
        subscriptions: dict[MarketKey, list[str]],
        orderbooks: dict[MarketKey, dict[str, int]] | None = None,
    ) -> QuoteClient:
        self._next_id += 1
        client = QuoteClient(
            client_id=self._next_id,
            interval=max(self._min_interval, min(float(interval), self._max_interval)),
            subscriptions={market: list(symbols) for market, symbols in subscriptions.items()},
            orderbooks={
                market: dict(books) for market, books in (orderbooks or {}).items()
            },
        )
        self._clients[client.client_id] = client
        self._ensure_loop()
        self._wake.set()
        return client

    def update_subscriptions(
        self,
        client: QuoteClient,
        subscriptions: dict[MarketKey, list[str]],
        orderbooks: dict[MarketKey, dict[str, int]] | None = None,
    ) -> None:
        client.subscriptions = {
            market: list(symbols) for market, symbols in subscriptions.items()
        }
        client.orderbooks = {
            market: dict(books) for market, books in (orderbooks or {}).items()
        }
        for market in client.subscriptions:
            self._market_backoff.pop(market, None)
        self._wake.set()

    def unregister(self, client: QuoteClient) -> None:
        self._clients.pop(client.client_id, None)
        self._wake.set()

    def enqueue(self, client: QuoteClient, payload: dict[str, Any]) -> bool:
        try:
            client.queue.put_nowait(payload)
            return True
        except asyncio.QueueFull:
            with contextlib.suppress(asyncio.QueueEmpty):
                client.queue.get_nowait()
            client.queue.put_nowait(payload)
            return True

    async def stop(self) -> None:
        task = self._task
        self._task = None
        self._clients.clear()
        self._market_backoff.clear()
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    def _ensure_loop(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._wake = asyncio.Event()
        self._task = asyncio.create_task(self._run(), name="quote-hub")

    @staticmethod
    def _book_signature(book: OrderBookResponse) -> str:
        return json.dumps(
            {
                "bids": [level.model_dump() for level in book.bids],
                "asks": [level.model_dump() for level in book.asks],
                "source": book.source,
            },
            sort_keys=True,
            ensure_ascii=False,
        )

    async def _run(self) -> None:
        try:
            while self._clients:
                started = asyncio.get_running_loop().time()
                clients = list(self._clients.values())
                tick = min(
                    (client.interval for client in clients),
                    default=self._min_interval,
                )
                tick = max(self._min_interval, min(tick, self._max_interval))

                union: dict[MarketKey, list[str]] = {}
                book_union: dict[tuple[MarketKey, str, int], None] = {}
                for client in clients:
                    for market, symbols in client.subscriptions.items():
                        bucket = union.setdefault(market, [])
                        bucket.extend(symbols)
                    for market, books in client.orderbooks.items():
                        for symbol, depth in books.items():
                            book_union[(market, symbol, depth)] = None
                union = {
                    market: list(dict.fromkeys(symbols))
                    for market, symbols in union.items()
                    if symbols
                }

                snapshots: dict[MarketKey, list[QuoteSnapshot]] = {}
                errors: dict[MarketKey, str] = {}
                books: dict[tuple[MarketKey, str, int], OrderBookResponse] = {}
                book_errors: dict[tuple[MarketKey, str, int], str] = {}
                quote_future = None
                book_future = None
                active_union: dict[MarketKey, list[str]] = {}
                for market, symbols in union.items():
                    backoff = self._market_backoff.get(market)
                    if backoff is not None and backoff[1] > started:
                        continue
                    active_union[market] = symbols
                if active_union:
                    with use_background_pool():
                        quote_future = asyncio.gather(
                            *(
                                self._loader(market, symbols)
                                for market, symbols in active_union.items()
                            ),
                            return_exceptions=True,
                        )
                if book_union:
                    with use_background_pool():
                        book_future = asyncio.gather(
                            *(
                                self._book_loader(market, symbol, depth)
                                for market, symbol, depth in book_union
                            ),
                            return_exceptions=True,
                        )

                if quote_future is not None:
                    outcomes = await quote_future
                    finished_at = asyncio.get_running_loop().time()
                    for (market, _symbols), outcome in zip(
                        active_union.items(), outcomes, strict=True
                    ):
                        if isinstance(outcome, BaseException):
                            errors[market] = str(outcome)
                            prev_fails = self._market_backoff.get(market, (0, 0.0))[0] + 1
                            delay = min(30.0, 5.0 * (2 ** min(prev_fails - 1, 3)))
                            self._market_backoff[market] = (prev_fails, finished_at + delay)
                        else:
                            items = list(outcome)
                            snapshots[market] = items
                            if items and all(item.status == "error" for item in items):
                                prev_fails = self._market_backoff.get(market, (0, 0.0))[0] + 1
                                delay = min(30.0, 5.0 * (2 ** min(prev_fails - 1, 3)))
                                self._market_backoff[market] = (prev_fails, finished_at + delay)
                            else:
                                self._market_backoff.pop(market, None)
                if book_future is not None:
                    outcomes = await book_future
                    for key, outcome in zip(book_union, outcomes, strict=True):
                        if isinstance(outcome, BaseException):
                            book_errors[key] = str(outcome)
                        else:
                            books[key] = outcome

                now = asyncio.get_running_loop().time()
                for client in clients:
                    if now - client.last_sent_at + 0.001 < client.interval:
                        continue
                    for market, symbols in client.subscriptions.items():
                        if market in errors:
                            self.enqueue(
                                client,
                                {
                                    "type": "error",
                                    "market": market.value,
                                    "message": errors[market],
                                },
                            )
                            continue
                        wanted = {symbol.upper() for symbol in symbols}
                        data = [
                            quote.model_dump()
                            for quote in snapshots.get(market, [])
                            if quote.symbol.upper() in wanted
                        ]
                        if data:
                            self.enqueue(
                                client,
                                {"type": "quotes", "market": market.value, "data": data},
                            )
                    book_frames: dict[MarketKey, list[dict[str, Any]]] = {}
                    changed_keys: list[tuple[MarketKey, str, int]] = []
                    for market, client_books in client.orderbooks.items():
                        for symbol, depth in client_books.items():
                            key = (market, symbol, depth)
                            if key in book_errors:
                                self.enqueue(
                                    client,
                                    {
                                        "type": "error",
                                        "market": market.value,
                                        "symbol": symbol,
                                        "message": book_errors[key],
                                    },
                                )
                                continue
                            book = books.get(key)
                            if book is None:
                                continue
                            signature = self._book_signature(book)
                            if client.last_books.get(key) == signature:
                                continue
                            book_frames.setdefault(market, []).append(book.model_dump())
                            changed_keys.append(key)
                    for market, data in book_frames.items():
                        if self.enqueue(
                            client,
                            {"type": "orderbook", "market": market.value, "data": data},
                        ):
                            for key in changed_keys:
                                if key[0] == market:
                                    client.last_books[key] = self._book_signature(books[key])
                    client.last_sent_at = now

                elapsed = asyncio.get_running_loop().time() - started
                try:
                    await asyncio.wait_for(
                        self._wake.wait(),
                        timeout=max(0.001, tick - elapsed),
                    )
                    self._wake.clear()
                except TimeoutError:
                    pass
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("行情聚合 Hub 异常：{}", exc)
        finally:
            if self._task is asyncio.current_task():
                self._task = None


quote_hub = QuoteHub()
