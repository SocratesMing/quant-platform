"""行情加载提速相关的行为测试：缓存过期先返回旧值、同一份数据只算一次。"""

from __future__ import annotations

import asyncio
import json
import time
from contextlib import suppress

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
    assert not (tmp_path / persist.OVERVIEW_FILE).exists()

    persist.save_overview(
        {
            "as_of": "2026-09-19T15:00:00",
            "indices": [{"code": "000001"}],
            "limit_up": {"count": 1, "items": []},
        }
    )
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
            "indices": [{"code": "000001"}],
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


# ------------------------------------------------------------------ A 股高速快照与盘口
def test_parse_tencent_and_sina_fast_quote_with_orderbook() -> None:
    from app.services.market.akshare_source import AkshareAdapter

    tencent_fields = ["0"] * 45
    tencent_fields[1] = "平安银行"
    tencent_fields[3] = "11.52"
    tencent_fields[4] = "11.40"
    tencent_fields[5] = "11.45"
    tencent_fields[6] = "12345"  # 手 -> 1234500 股
    tencent_fields[9], tencent_fields[10] = "11.51", "210"
    tencent_fields[11], tencent_fields[12] = "11.50", "320"
    tencent_fields[19], tencent_fields[20] = "11.52", "180"
    tencent_fields[21], tencent_fields[22] = "11.53", "260"
    tencent_fields[30] = "20261126150000"
    tencent_fields[33] = "11.60"
    tencent_fields[34] = "11.38"
    tencent_fields[37] = "14200"  # 万元 -> 1.42e8 元
    tencent_fields[38] = "0.64"
    tencent_fields[43] = "1.93"
    parsed_tx = AkshareAdapter._parse_tencent_qt_line(
        "000001", f'v_sz000001="{"~".join(tencent_fields)}";'
    )
    assert parsed_tx is not None
    assert parsed_tx["name"] == "平安银行"
    assert parsed_tx["price"] == 11.52
    assert parsed_tx["volume"] == 1_234_500.0
    assert parsed_tx["amount"] == 142_000_000.0
    assert parsed_tx["turnover_rate"] == 0.64
    assert parsed_tx["amplitude"] == 1.93
    assert parsed_tx["data_as_of"] == "2026-11-26T15:00:00"
    assert [(lvl.price, lvl.volume) for lvl in parsed_tx["bids"]] == [
        (11.51, 21_000.0),
        (11.50, 32_000.0),
    ]
    assert [(lvl.price, lvl.volume) for lvl in parsed_tx["asks"]] == [
        (11.52, 18_000.0),
        (11.53, 26_000.0),
    ]

    sina_fields = ["0"] * 33
    sina_fields[0] = "平安银行"
    sina_fields[1] = "11.45"
    sina_fields[2] = "11.40"
    sina_fields[3] = "11.52"
    sina_fields[4] = "11.60"
    sina_fields[5] = "11.38"
    sina_fields[8] = "1234500"
    sina_fields[9] = "142000000"
    sina_fields[10], sina_fields[11] = "21000", "11.51"
    sina_fields[20], sina_fields[21] = "18000", "11.52"
    sina_fields[30] = "2026-11-26"
    sina_fields[31] = "15:00:00"
    parsed_sina = AkshareAdapter._parse_sina_hq_line(
        "000001", f'var hq_str_sz000001="{",".join(sina_fields)}";'
    )
    assert parsed_sina is not None
    assert parsed_sina["name"] == "平安银行"
    assert parsed_sina["price"] == 11.52
    assert parsed_sina["bid"] == 11.51
    assert parsed_sina["ask"] == 11.52
    assert parsed_sina["data_as_of"] == "2026-11-26T15:00:00"


def test_akshare_a_share_quote_and_orderbook_share_fast_snapshot(monkeypatch) -> None:
    from app.services.market import akshare_source
    from app.services.market.catalog import MARKET_INFO

    akshare_source._FAST_SNAP_CACHE.clear()
    adapter = akshare_source.AkshareAdapter(MarketKey.A_SHARE, MARKET_INFO[MarketKey.A_SHARE])
    calls: list[str] = []

    async def fake_fast(symbol: str, code: str):
        calls.append(code)
        return akshare_source.AkshareAdapter._parse_sina_hq_line(
            symbol,
            'var hq_str_sz000001="平安银行,11.45,11.40,11.52,11.60,11.38,11.51,11.52,'
            '1234500,142000000,21000,11.51,32000,11.50,0,0,0,0,0,0,'
            '18000,11.52,26000,11.53,0,0,0,0,0,0,2026-11-26,15:00:00,00";',
        )

    monkeypatch.setattr(adapter, "_request_a_share_fast_http", fake_fast)

    async def run():
        q, book = await asyncio.gather(adapter.quote("000001"), adapter.orderbook("000001", 5))
        return q, book

    quote, book = asyncio.run(run())
    assert calls == ["sz000001"]  # 并发 quote + orderbook 只发一次 HTTP 请求
    assert quote.price == 11.52
    assert quote.bid == 11.51
    assert book.source == "akshare:sina:hq:native"
    assert len(book.bids) == 2 and len(book.asks) == 2
    assert book.spread == 0.01


def test_with_retry_skips_timeout_errors() -> None:
    attempts = 0

    async def always_timeout() -> None:
        nonlocal attempts
        attempts += 1
        raise RuntimeError("stock_profile_cninfo 超时（>20.0s）")

    async def run() -> None:
        with suppress(RuntimeError):
            await ashare._with_retry(always_timeout, attempts=3, delay=0.01)

    asyncio.run(run())
    assert attempts == 1
