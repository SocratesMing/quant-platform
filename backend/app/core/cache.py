"""轻量异步 TTL 缓存，用于行情接口去抖与降级。

除常规 TTL 外还支持「过期先返回旧值 + 后台刷新」（stale-while-revalidate）：
行情快照这类要取十几秒、但短时间内不会大变的数据，先给用户上一份旧值，
再在后台补新值，前端就不会出现「一直转圈」的体感。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Generic, TypeVar

from app.core.logging import logger

T = TypeVar("T")


@dataclass(slots=True)
class _Entry(Generic[T]):
    value: T
    expires_at: float
    stale_until: float
    tags: frozenset[str]


class TTLCache:
    """带单飞（single-flight）合并与 stale-while-revalidate 的进程内缓存。"""

    def __init__(self, maxsize: int = 2048) -> None:
        self._store: dict[str, _Entry[Any]] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._refreshing: set[str] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._global_lock = asyncio.Lock()
        self._maxsize = maxsize

    @staticmethod
    def make_key(namespace: str, *parts: Any, **kwargs: Any) -> str:
        payload = json.dumps([parts, sorted(kwargs.items())], default=str, ensure_ascii=False)
        digest = hashlib.md5(payload.encode("utf-8")).hexdigest()[:16]
        return f"{namespace}:{digest}"

    def get(self, key: str) -> Any | None:
        """只返回仍在有效期内的值（严格 TTL 语义）。"""
        entry = self._store.get(key)
        if entry is None:
            return None
        if entry.expires_at < time.monotonic():
            if entry.stale_until < time.monotonic():
                self._store.pop(key, None)
            return None
        return entry.value

    def set(
        self,
        key: str,
        value: Any,
        ttl: float,
        *,
        stale_ttl: float = 0.0,
        tags: set[str] | frozenset[str] | None = None,
    ) -> None:
        if len(self._store) >= self._maxsize:
            self._evict()
        now = time.monotonic()
        self._store[key] = _Entry(
            value=value,
            expires_at=now + ttl,
            stale_until=now + ttl + max(0.0, stale_ttl),
            tags=frozenset(tags or ()),
        )

    def invalidate(self, prefix: str | None = None) -> int:
        if prefix is None:
            count = len(self._store)
            self._store.clear()
            return count
        keys = [key for key in self._store if key.startswith(prefix)]
        for key in keys:
            self._store.pop(key, None)
        return len(keys)

    def invalidate_tags(self, tags: set[str] | frozenset[str]) -> int:
        """删除带有任一标签的缓存项。"""
        wanted = set(tags)
        if not wanted:
            return 0
        keys = [key for key, entry in self._store.items() if entry.tags & wanted]
        for key in keys:
            self._store.pop(key, None)
        return len(keys)

    def _evict(self) -> None:
        now = time.monotonic()
        for key in [k for k, entry in self._store.items() if entry.stale_until < now]:
            self._store.pop(key, None)
        if len(self._store) >= self._maxsize:
            oldest = sorted(self._store.items(), key=lambda item: item[1].stale_until)
            for key, _ in oldest[: self._maxsize // 4]:
                self._store.pop(key, None)

    async def _lock_for(self, key: str) -> asyncio.Lock:
        async with self._global_lock:
            lock = self._locks.get(key)
            if lock is None:
                lock = asyncio.Lock()
                self._locks[key] = lock
            return lock

    async def get_or_set(
        self,
        key: str,
        ttl: float,
        factory: Callable[[], Awaitable[T]],
        *,
        stale_ttl: float = 0.0,
        tags: set[str] | frozenset[str] | None = None,
    ) -> T:
        """命中新鲜值直接返回；命中「过期但可复用」的旧值时先返回旧值、后台刷新。

        ``stale_ttl=0`` 时退化为标准 TTL 语义。后台刷新与前台计算共用同一把
        单飞锁，同一份数据不会被重复计算。
        """
        cached = self.get(key)
        if cached is not None:
            return cached

        entry = self._store.get(key)
        now = time.monotonic()
        if entry is not None and entry.stale_until >= now:
            self._spawn_refresh(key, ttl, stale_ttl, factory, tags)
            return entry.value
        if entry is not None:
            self._store.pop(key, None)

        lock = await self._lock_for(key)
        async with lock:
            entry = self._store.get(key)
            now = time.monotonic()
            if entry is not None and entry.stale_until >= now:
                if entry.expires_at >= now:
                    return entry.value
                self._spawn_refresh(key, ttl, stale_ttl, factory, tags)
                return entry.value
            value = await factory()
            self.set(key, value, ttl, stale_ttl=stale_ttl, tags=tags)
            return value

    # ------------------------------------------------------------------ 后台刷新
    def _spawn_refresh(
        self,
        key: str,
        ttl: float,
        stale_ttl: float,
        factory: Callable[[], Awaitable[Any]],
        tags: set[str] | frozenset[str] | None,
    ) -> None:
        """同一个 key 只排一个后台刷新任务，重复请求继续复用旧值。"""
        if key in self._refreshing:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # 没有事件循环时放弃后台刷新
            return
        self._refreshing.add(key)
        task = loop.create_task(self._refresh(key, ttl, stale_ttl, factory, tags))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _refresh(
        self,
        key: str,
        ttl: float,
        stale_ttl: float,
        factory: Callable[[], Awaitable[Any]],
        tags: set[str] | frozenset[str] | None,
    ) -> None:
        try:
            lock = await self._lock_for(key)
            async with lock:
                value = await factory()
                self.set(key, value, ttl, stale_ttl=stale_ttl, tags=tags)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 后台刷新失败不能影响前台
            logger.warning("后台刷新缓存 {} 失败：{}", key, exc)
        finally:
            self._refreshing.discard(key)

    def stats(self) -> dict[str, int]:
        now = time.monotonic()
        alive = sum(1 for entry in self._store.values() if entry.expires_at >= now)
        return {
            "size": len(self._store),
            "alive": alive,
            "locks": len(self._locks),
            "refreshing": len(self._refreshing),
        }


cache = TTLCache()
