"""行情加载提速相关的行为测试：缓存过期先返回旧值、同一份数据只算一次。"""

from __future__ import annotations

import asyncio
import json
import time

import pandas as pd

from app.core.cache import TTLCache, cache
from app.schemas.market import MarketKey
from app.services.market import ashare, persist, sentiment


# ------------------------------------------------------------------ 缓存语义
def test_cache_reuses_fresh_value() -> None:
    async def run() -> list[int]:
        ttl_cache = TTLCache()
        calls: list[int] = []

        async def factory() -> int:
            calls.append(len(calls) + 1)
            return calls[-1]

        first = await ttl_cache.get_or_set("k", 60, factory, stale_ttl=60)
        second = await ttl_cache.get_or_set("k", 60, factory, stale_ttl=60)
        return [first, second, len(calls)]

    first, second, computed = asyncio.run(run())
    assert (first, second) == (1, 1)
    assert computed == 1


def test_cache_invalidates_by_dataset_tag() -> None:
    ttl_cache = TTLCache()
    ttl_cache.set("a", 1, 60, tags={"dataset:a"})
    ttl_cache.set("b", 2, 60, tags={"dataset:b"})

    assert ttl_cache.invalidate_tags({"dataset:a"}) == 1
    assert ttl_cache.get("a") is None
    assert ttl_cache.get("b") == 2


def test_cache_returns_stale_value_and_refreshes_in_background() -> None:
    """过期但仍在 stale 窗口内：前台立刻拿到旧值，后台补新值。"""

    async def run() -> tuple[str, int, int, bool]:
        ttl_cache = TTLCache()
        calls: list[int] = []

        async def factory() -> int:
            calls.append(len(calls) + 1)
            return calls[-1]

        # ttl 为负 -> 已过期；stale_ttl 为正 -> 仍可复用
        ttl_cache.set("k", "old", -1, stale_ttl=60)
        value = await ttl_cache.get_or_set("k", 60, factory, stale_ttl=60)
        during = len(calls)  # 前台不应该等取数
        await asyncio.sleep(0.05)
        return str(value), during, len(calls), ttl_cache.get("k") == 1

    value, during, after, refreshed = asyncio.run(run())
    assert value == "old"
    assert during == 0
    assert after == 1
    assert refreshed


def test_cache_merges_concurrent_stale_requests_into_one_refresh() -> None:
    async def run() -> int:
        ttl_cache = TTLCache()
        calls: list[int] = []

        async def factory() -> int:
            calls.append(len(calls) + 1)
            await asyncio.sleep(0.02)
            return calls[-1]

        ttl_cache.set("k", "old", -1, stale_ttl=60)
        await asyncio.gather(
            *(ttl_cache.get_or_set("k", 60, factory, stale_ttl=60) for _ in range(5))
        )
        await asyncio.sleep(0.1)
        return len(calls)

    assert asyncio.run(run()) == 1


def test_expired_beyond_stale_window_is_recomputed() -> None:
    async def run() -> tuple[int, int]:
        ttl_cache = TTLCache()
        calls: list[int] = []

        async def factory() -> int:
            calls.append(len(calls) + 1)
            return calls[-1]

        # ttl 与 stale_ttl 都为负 -> 旧值彻底不可用，只能重新计算
        ttl_cache.set("k", "old", -60, stale_ttl=-1)
        value = await ttl_cache.get_or_set("k", 60, factory, stale_ttl=60)
        return int(value), len(calls)

    assert asyncio.run(run()) == (1, 1)


# ------------------------------------------------------------------ 快照切片
def test_slice_snapshot_keeps_true_counts() -> None:
    payload = {
        "as_of": "2026-09-19T10:00:00",
        "indices": [{"code": "000001"}],
        "limit_up": {"count": 100, "items": list(range(100))},
        "limit_down": {"count": 3, "items": list(range(3))},
        "sectors": {"flow": list(range(50)), "industry": list(range(50)), "concept": list(range(50))},
    }
    sliced = ashare._slice_snapshot(payload, limit_up_limit=5, sector_limit=2)

    assert sliced["limit_up"]["count"] == 100  # 家数用真实总数，不受分页影响
    assert len(sliced["limit_up"]["items"]) == 5
    assert len(sliced["limit_down"]["items"]) == 3  # 不足上限时原样返回
    assert sliced["sectors"] == {
        "flow": [0, 1],
        "industry": [0, 1],
        "concept": [0, 1],
    }
    assert len(payload["limit_up"]["items"]) == 100  # 原快照不被改写


def test_overview_computes_once_for_different_limits(monkeypatch) -> None:
    """行情中心（80/40）与情绪面板（20/40）共用同一份 A 股全景缓存。"""
    computes: list[int] = []

    async def fake_index_frame() -> pd.DataFrame:
        computes.append(1)
        return pd.DataFrame()

    async def fake_zt_frame(*_: object, **__: object) -> list[dict[str, object]]:
        return [{"symbol": "600000", "name": "浦发银行"}]

    async def fake_activity() -> dict[str, object]:
        return {"上涨": 10, "下跌": 5, "平盘": 1}

    async def fake_dict() -> dict[str, object]:
        return {}

    async def fake_sector_flow() -> list[dict[str, object]]:
        return []

    async def fake_boards(*_: object, **__: object) -> list[dict[str, object]]:
        return []

    monkeypatch.setattr(ashare, "_index_frame", fake_index_frame)
    monkeypatch.setattr(ashare, "_zt_frame", fake_zt_frame)
    monkeypatch.setattr(ashare, "_activity", fake_activity)
    monkeypatch.setattr(ashare, "_fund_flow", fake_dict)
    monkeypatch.setattr(ashare, "_sector_flow", fake_sector_flow)
    monkeypatch.setattr(ashare, "_boards", fake_boards)

    async def run() -> tuple[dict, dict]:
        cache.invalidate(ashare._SNAPSHOT_KEY)
        wide = await ashare.snapshot(limit_up_limit=80, sector_limit=40)
        narrow = await ashare.snapshot(limit_up_limit=20, sector_limit=40)
        cache.invalidate(ashare._SNAPSHOT_KEY)
        return wide, narrow

    wide, narrow = asyncio.run(run())
    assert len(computes) == 1  # 第二份快照直接复用缓存
    assert wide["limit_up"]["count"] == narrow["limit_up"]["count"] == 1
    assert len(wide["limit_up"]["items"]) == len(narrow["limit_up"]["items"]) == 1


# ------------------------------------------------------------------ 落盘快照
def test_persist_roundtrip_skips_unavailable(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(persist, "_root", lambda: tmp_path)
    monkeypatch.setattr(persist, "_enabled", lambda: True)

    persist.save_overview({"as_of": "2026-09-19T15:00:00", "limit_up": {"count": 1, "items": []}})
    assert (tmp_path / persist.OVERVIEW_FILE).exists()
    assert persist.load_overview()["as_of"] == "2026-09-19T15:00:00"

    persist.save_sentiment("a_share", {"market": "a_share", "scope": "market", "as_of": "A"})
    assert persist.load_sentiment("a_share")["as_of"] == "A"

    # 「本次未取到数据」的空壳不值得留到下次启动展示
    persist.save_sentiment("forex", {"market": "forex", "scope": "unavailable"})
    assert persist.load_sentiment("forex") is None


def test_persist_ignores_expired_file(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(persist, "_root", lambda: tmp_path)
    monkeypatch.setattr(persist, "_enabled", lambda: True)
    # 手写一份很久以前保存的快照
    path = persist.overview_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {"format": persist._FORMAT, "saved_at": 0, "payload": {"as_of": "2026-01-01T00:00:00"}}
        ),
        encoding="utf-8",
    )
    assert persist.load_overview() is None


def test_seeded_overview_returns_immediately_then_refreshes(monkeypatch, tmp_path) -> None:
    """重启后首个请求：先拿到上一份快照，不等取数，后台再把新数据补上。"""
    monkeypatch.setattr(persist, "_root", lambda: tmp_path)
    monkeypatch.setattr(persist, "_enabled", lambda: True)
    persist.save_overview(
        {
            "as_of": "2026-09-19T15:00:00",
            "indices": [],
            "limit_up": {"count": 7, "items": []},
            "limit_down": {"count": 0, "items": []},
            "sectors": {},
        }
    )

    async def slow_index_frame() -> pd.DataFrame:
        await asyncio.sleep(0.3)
        return pd.DataFrame()

    async def one_limit_up(*_: object, **__: object) -> list[dict[str, object]]:
        return [{"symbol": "600000", "name": "浦发银行"}]

    async def empty_list(*_: object, **__: object) -> list[dict[str, object]]:
        return []

    async def empty_dict() -> dict[str, object]:
        return {}

    monkeypatch.setattr(ashare, "_index_frame", slow_index_frame)
    monkeypatch.setattr(ashare, "_zt_frame", one_limit_up)
    monkeypatch.setattr(ashare, "_activity", empty_dict)
    monkeypatch.setattr(ashare, "_fund_flow", empty_dict)
    monkeypatch.setattr(ashare, "_sector_flow", empty_list)
    monkeypatch.setattr(ashare, "_boards", empty_list)

    async def run() -> tuple[float, dict, dict]:
        cache.invalidate()
        persist.seed_cache()
        begin = time.perf_counter()
        payload = await ashare.snapshot(limit_up_limit=80, sector_limit=40)
        elapsed = time.perf_counter() - begin
        await asyncio.sleep(0.6)  # 等后台刷新跑完
        refreshed = await ashare.snapshot(limit_up_limit=80, sector_limit=40)
        cache.invalidate(ashare._SNAPSHOT_KEY)
        return elapsed, payload, refreshed

    elapsed, payload, refreshed = asyncio.run(run())
    assert elapsed < 0.2  # 前台没有等取数
    assert payload["as_of"] == "2026-09-19T15:00:00"
    assert payload["limit_up"]["count"] == 7
    assert refreshed["as_of"] != "2026-09-19T15:00:00"
    assert refreshed["limit_up"]["count"] == 1


# ------------------------------------------------------------------ 情绪口径
def test_sentiment_cache_shared_across_limits(monkeypatch) -> None:
    limits: list[int] = []

    async def fake_snapshot(**kwargs: object) -> dict:
        limits.append(int(kwargs.get("limit_up_limit") or 0))
        return {
            "as_of": "2026-09-19T10:00:00",
            "indices": [],
            "limit_up": {"count": 6, "items": [{"symbol": f"60{i}", "name": f"股{i}"} for i in range(6)]},
            "limit_down": {"count": 4, "items": [{"symbol": f"00{i}", "name": f"跌{i}"} for i in range(4)]},
            "activity": {"上涨": 3000, "下跌": 1500, "平盘": 100},
            "fund_flow": {"main_net": 1.0e10},
            "sectors": {"flow": []},
        }

    monkeypatch.setattr(sentiment.ashare, "snapshot", fake_snapshot)

    async def run() -> tuple[dict, dict]:
        key = cache.make_key("market:sentiment", market=MarketKey.A_SHARE.value)
        cache.invalidate(key)
        first = await sentiment.market_sentiment(MarketKey.A_SHARE, limit=10)
        second = await sentiment.market_sentiment(MarketKey.A_SHARE, limit=3)
        cache.invalidate(key)
        return first, second

    first, second = asyncio.run(run())
    assert len(limits) == 1  # 同一个市场只取数一次
    assert len(first["top_gainers"]) == 6
    assert len(second["top_gainers"]) == 3
    assert second["top_gainers"] == first["top_gainers"][:3]
    assert len(second["top_losers"]) == 3
