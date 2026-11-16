"""行情数据集变更事件与 SSE 订阅。"""

from __future__ import annotations

import asyncio
import json
from collections import deque
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any


def dataset_key(market: str, symbol: str, period: str, adjust: str) -> str:
    return f"dataset:{market}:{symbol}:{period}:{adjust}"


@dataclass(slots=True)
class DataChangeEvent:
    seq: int
    job_id: str
    dataset: dict[str, str]
    revision: int
    changed_at: str

    def payload(self) -> dict[str, Any]:
        return asdict(self)


class DataRevisionHub:
    """只保留近期事件的轻量广播器；页面首次加载仍以 REST 快照为准。"""

    def __init__(self, history: int = 1000) -> None:
        self._seq = 0
        self._history: deque[DataChangeEvent] = deque(maxlen=history)
        self._subscribers: set[asyncio.Queue[int]] = set()

    def publish_many(self, job_id: str, rows: list[dict[str, Any]]) -> list[DataChangeEvent]:
        created: list[DataChangeEvent] = []
        changed_at = datetime.now().isoformat(timespec="seconds")
        for row in rows:
            if not row.get("ok") or not row.get("changed"):
                continue
            self._seq += 1
            event = DataChangeEvent(
                seq=self._seq,
                job_id=job_id,
                dataset={
                    "market": str(row.get("market") or ""),
                    "symbol": str(row.get("symbol") or ""),
                    "period": str(row.get("period") or ""),
                    "adjust": str(row.get("adjust") or ""),
                },
                revision=int(row.get("revision") or 0),
                changed_at=changed_at,
            )
            self._history.append(event)
            created.append(event)
            for queue in list(self._subscribers):
                queue.put_nowait(event.seq)
        return created

    async def stream(self, after: int = 0) -> AsyncIterator[str]:
        queue: asyncio.Queue[int] = asyncio.Queue()
        self._subscribers.add(queue)
        cursor = max(0, after)
        try:
            for event in list(self._history):
                if event.seq <= cursor:
                    continue
                yield self._encode(event)
                cursor = event.seq

            while True:
                try:
                    seq = await asyncio.wait_for(queue.get(), timeout=15.0)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                for event in list(self._history):
                    if cursor < event.seq <= seq:
                        yield self._encode(event)
                        cursor = event.seq
        finally:
            self._subscribers.discard(queue)

    @staticmethod
    def _encode(event: DataChangeEvent) -> str:
        data = json.dumps(event.payload(), ensure_ascii=False, separators=(",", ":"))
        return f"id: {event.seq}\nevent: dataset.changed\ndata: {data}\n\n"


data_events = DataRevisionHub()


def publish_changed_datasets(
    job_id: str,
    rows: list[dict[str, Any]],
) -> list[DataChangeEvent]:
    """广播实际变化的序列，并按数据集标签清理对应行情缓存。"""
    from app.core.cache import cache  # noqa: PLC0415

    events = data_events.publish_many(job_id, rows)
    for event in events:
        dataset = event.dataset
        cache.invalidate_tags(
            {
                dataset_key(
                    dataset["market"],
                    dataset["symbol"],
                    dataset["period"],
                    dataset["adjust"],
                ),
                f"quote:{dataset['market']}:{dataset['symbol']}",
            }
        )
    return events
