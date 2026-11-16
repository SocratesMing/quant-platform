"""本地行情库、数据源链路、第三方源启用条件的测试。"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pytest

from app.core.config import settings
from app.schemas.market import KlineBar, KlineResponse, MarketInfo, MarketKey, Period
from app.services.market.base import MarketAdapter, MarketDataError
from app.services.market.catalog import MARKET_INFO
from app.services.market.chain import ChainAdapter
from app.services.market.health import HealthRegistry, health
from app.services.market.ingest import (
    EARLIEST_HISTORY_START,
    MAX_HISTORY_BARS,
    ingest_series,
    resolve_history_start,
)
from app.services.market.local_source import LocalStoreAdapter
from app.services.market.providers import provider_status
from app.services.market.store import DataQualityError, LocalDataStore, get_store, reset_store
from app.services.market.synthetic import SimulatedAdapter


def make_bars(count: int, *, end: datetime | None = None, base: float = 100.0) -> list[KlineBar]:
    # 锚定到当天 15:00，避免跨分钟导致时间戳漂移（否则测试会偶发不稳定）
    last = end or datetime.now().replace(hour=15, minute=0, second=0, microsecond=0)
    bars: list[KlineBar] = []
    for index in range(count):
        stamp = last - timedelta(days=count - index - 1)
        price = base + index
        bars.append(
            KlineBar(
                time=stamp.isoformat(timespec="minutes"),
                open=price,
                high=price + 1,
                low=price - 1,
                close=price + 0.5,
                volume=1000 + index,
            )
        )
    return bars


@pytest.fixture
def store(tmp_path) -> LocalDataStore:
    return LocalDataStore(tmp_path, daily_staleness_days=5, intraday_staleness_hours=48)


class FakeAdapter(MarketAdapter):
    """可控的假数据源，用来验证链路优先级与降级行为。"""

    def __init__(
        self,
        market: MarketKey,
        info: MarketInfo,
        name: str,
        *,
        bars: list[KlineBar] | None = None,
        error: Exception | None = None,
    ) -> None:
        super().__init__(market, info)
        self.name = name
        self._bars = bars or []
        self._error = error
        self.calls = 0
        self.last_start: str | None = None
        self.last_limit = 0

    async def search(self, keyword: str, limit: int = 20):  # noqa: ANN201
        return []

    async def kline(
        self,
        symbol: str,
        period: Period = Period.D1,
        limit: int = 500,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
    ) -> KlineResponse:
        self.calls += 1
        self.last_start = start
        self.last_limit = limit
        if self._error is not None:
            raise self._error
        return KlineResponse(
            market=self.market,
            symbol=symbol,
            period=period,
            adjust=adjust,
            source=f"fake:{self.name}",
            bars=self._bars[-limit:],
        )

    async def quote(self, symbol: str):  # noqa: ANN201
        self.calls += 1
        if self._error is not None:
            raise self._error
        from app.schemas.market import QuoteSnapshot

        return QuoteSnapshot(
            market=self.market,
            symbol=symbol,
            price=self._bars[-1].close if self._bars else 0.0,
            name=f"fake-{self.name}",
            source=f"fake:{self.name}",
        )

    async def orderbook(self, symbol: str, depth: int = 5):  # noqa: ANN201
        raise MarketDataError(f"{self.name} 无盘口")


def test_store_write_read_merge_and_dedupe(store: LocalDataStore) -> None:
    first = store.write("a_share", "600519", Period.D1, make_bars(5), "sim", "none")
    assert first.rows == 5
    assert first.start < first.end
    assert first.revision == 1

    # 重复写入同样的数据不应增加行数
    duplicate = store.write("a_share", "600519", Period.D1, make_bars(5), "sim", "none")
    assert duplicate.rows == 5
    assert duplicate.revision == 1

    # 增量补齐：8 根里前 5 根与已有重叠，最终应为 8 根
    expanded = store.write("a_share", "600519", Period.D1, make_bars(8), "sim", "none")
    assert expanded.rows == 8
    assert expanded.revision == 2
    assert store.write("a_share", "600519", Period.D1, make_bars(8), "sim", "none").rows == 8

    bars = store.read("a_share", "600519", Period.D1, "none")
    assert bars is not None
    assert len(bars) == 8
    assert [bar.time for bar in bars] == sorted(bar.time for bar in bars)

    limited = store.read("a_share", "600519", Period.D1, "none", limit=2)
    assert limited is not None and len(limited) == 2


def test_adjustments_are_isolated(store: LocalDataStore) -> None:
    raw = store.write(
        "a_share",
        "600519",
        Period.D1,
        make_bars(5, base=100),
        "raw-source",
        "none",
    )
    adjusted = store.write(
        "a_share",
        "600519",
        Period.D1,
        make_bars(5, base=50),
        "adjusted-source",
        "qfq",
    )

    assert raw.adjust == "none"
    assert adjusted.adjust == "qfq"
    assert store.path_for("a_share", "600519", Period.D1, "none") != store.path_for(
        "a_share", "600519", Period.D1, "qfq"
    )
    assert store.read("a_share", "600519", Period.D1, "none")[-1].close == 104.5
    assert store.read("a_share", "600519", Period.D1, "qfq")[-1].close == 54.5
    assert [item.adjust for item in store.info()] == ["none", "qfq"]


def test_legacy_manifest_migrates_to_unknown(tmp_path) -> None:
    store = LocalDataStore(tmp_path)
    item = store.write("a_share", "600519", Period.D1, make_bars(5), "legacy", "none")
    source_path = store.path_for("a_share", "600519", Period.D1, "none")
    legacy_path = store._legacy_path_for("a_share", "600519", Period.D1)
    legacy_path.parent.mkdir(parents=True, exist_ok=True)
    source_path.replace(legacy_path)

    payload = {
        "market": item.market,
        "symbol": item.symbol,
        "period": item.period,
        "rows": item.rows,
        "start": item.start,
        "end": item.end,
        "source": item.source,
        "updated_at": item.updated_at,
        "size_bytes": item.size_bytes,
    }
    store.manifest_path.write_text(
        json.dumps({"a_share/600519/1d": payload}),
        encoding="utf-8",
    )

    migrated = LocalDataStore(tmp_path)
    items = migrated.info()
    assert len(items) == 1
    assert items[0].adjust == "unknown"
    assert migrated.read("a_share", "600519", Period.D1, "unknown") is not None
    assert migrated.path_for("a_share", "600519", Period.D1, "unknown").exists()


def test_data_quality_validation_rejects_bad_bars_without_overwriting(
    store: LocalDataStore,
) -> None:
    valid = make_bars(5)
    store.write("a_share", "600519", Period.D1, valid, "source", "qfq")

    bad = [bar.model_copy() for bar in valid]
    bad[2].high = bad[2].low - 1
    with pytest.raises(DataQualityError, match="最高价低于最低价"):
        store.write("a_share", "600519", Period.D1, bad, "bad-source", "qfq")

    negative_volume = [bar.model_copy() for bar in valid]
    negative_volume[1].volume = -1
    with pytest.raises(DataQualityError, match="不能为负"):
        store.write("a_share", "600519", Period.D1, negative_volume, "bad-source", "qfq")

    item = store.series("a_share", "600519", Period.D1, "qfq")
    assert item and item.rows == 5
    assert item.source == "source"
    assert item.validated_at


def test_data_quality_validation_rejects_conflicting_duplicate_time(
    store: LocalDataStore,
) -> None:
    bars = make_bars(2)
    conflict = bars[1].model_copy()
    conflict.volume += 1
    with pytest.raises(DataQualityError, match="重复"):
        store.write(
            "a_share",
            "600519",
            Period.D1,
            [bars[0], bars[1], conflict],
            "source",
            "qfq",
        )


def test_store_freshness_and_clear(store: LocalDataStore) -> None:
    stale_end = datetime.now() - timedelta(days=30)
    store.write("a_share", "600519", Period.D1, make_bars(10, end=stale_end), "sim", "none")
    assert store.is_fresh("a_share", "600519", Period.D1, "none") is False

    store.write("a_share", "000001", Period.D1, make_bars(10), "sim", "none")
    assert store.is_fresh("a_share", "000001", Period.D1, "none") is True
    assert store.is_fresh("a_share", "600519", Period.D1, "none") is False

    stats = store.stats()
    assert stats["series"] == 2
    assert stats["rows"] == 20

    assert store.clear("a_share", "600519") == 1
    assert [item.symbol for item in store.info()] == ["000001"]
    assert store.read("a_share", "600519", Period.D1, "none") is None


async def test_local_adapter_serves_local_and_rejects_stale(store: LocalDataStore) -> None:
    info = MARKET_INFO[MarketKey.A_SHARE]
    adapter = LocalStoreAdapter(MarketKey.A_SHARE, info, store)

    with pytest.raises(MarketDataError):
        await adapter.kline("600519", Period.D1)

    store.write("a_share", "600519", Period.D1, make_bars(20), "sim", "qfq")
    response = await adapter.kline("600519", Period.D1, limit=10, adjust="qfq")
    assert response.source == "local:parquet"
    assert len(response.bars) == 10
    with pytest.raises(MarketDataError):
        await adapter.kline("600519", Period.D1, limit=10, adjust="none")

    quote = await adapter.quote("600519")
    assert quote.price > 0
    assert quote.status in {"close", "stale"}

    # 过期数据不再对外提供（让链路继续往下走）
    store.clear("a_share", "600519")
    store.write(
        "a_share",
        "600519",
        Period.D1,
        make_bars(5, end=datetime.now() - timedelta(days=60)),
        "sim",
        "qfq",
    )
    with pytest.raises(MarketDataError):
        await adapter.kline("600519", Period.D1, adjust="qfq")


async def test_chain_priority_fallback_and_write_through(store: LocalDataStore) -> None:
    market = MarketKey.A_SHARE
    info = MARKET_INFO[market]
    failing = FakeAdapter(market, info, "broken", error=MarketDataError("上游挂了"))
    worker = FakeAdapter(market, info, "worker", bars=make_bars(30))
    local = LocalStoreAdapter(market, info, store)

    chain = ChainAdapter(
        market,
        info,
        kline_chain=[local, failing, worker],
        quote_chain=[failing, worker],
        search_chain=[failing, worker],
        orderbook_chain=[failing, worker],
        store=store,
    )

    response = await chain.kline("600519", Period.D1, limit=10)
    assert response.source == "fake:worker"
    assert len(response.bars) == 10
    assert failing.calls == 1

    # 写穿：远程结果已落本地库，下一次直接命中本地
    assert store.read(market, "600519", Period.D1, "none") is not None
    cached = await chain.kline("600519", Period.D1, limit=10)
    assert cached.source == "local:parquet"

    # 快照链路按顺序降级
    quote = await chain.quote("600519")
    assert quote.source == "fake:worker"

    # 盘口：所有子源都不支持时，用快照派生，保证前端可用
    book = await chain.orderbook("600519", depth=5)
    assert len(book.bids) == 5 and len(book.asks) == 5
    assert book.source.endswith("derived")


async def test_chain_raises_when_everything_fails(store: LocalDataStore) -> None:
    market = MarketKey.A_SHARE
    info = MARKET_INFO[market]
    chain = ChainAdapter(
        market,
        info,
        kline_chain=[FakeAdapter(market, info, "a", error=MarketDataError("x"))],
        store=store,
    )
    with pytest.raises(MarketDataError):
        await chain.kline("600519", Period.D1)


async def test_miss_does_not_trip_circuit_breaker(store: LocalDataStore) -> None:
    """本地库没有某个品种属于「未命中」，不能把整个本地数据源熔断掉。"""
    market = MarketKey.A_SHARE
    info = MARKET_INFO[market]
    local = LocalStoreAdapter(market, info, store)  # 空库 → 每次都 miss
    worker = FakeAdapter(market, info, "worker", bars=make_bars(5))
    # 关闭写穿，保证每次请求都会真正走到「本地未命中」这条路径
    chain = ChainAdapter(
        market, info, kline_chain=[local, worker], store=store, write_through=False
    )

    before = health.state("adapter:local").fails
    for _ in range(5):
        response = await chain.kline("600519", Period.D1, limit=5)
        assert response.source == "fake:worker"
    assert health.state("adapter:local").fails == before
    assert health.is_healthy("adapter:local") is True


def test_provider_status_gating() -> None:
    report = {item["key"]: item for item in provider_status()}
    assert set(report) == {"akshare", "fuyao", "oanda", "polygon", "ib"}
    # akshare 是内置通道：不需要密钥，默认可用且覆盖全部六大市场
    assert report["akshare"]["builtin"] is True
    assert report["akshare"]["available"] is True
    assert len(report["akshare"]["markets"]) == 6
    # 默认未配置任何第三方源 → 都不可用，且给出原因
    for key in ("fuyao", "oanda", "polygon", "ib"):
        assert report[key]["available"] is False
        assert report[key]["reason"]
    for item in report.values():
        assert item["markets"]


async def test_ingest_from_injected_adapter(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "store_dir", tmp_path)
    reset_store()
    try:
        sim = SimulatedAdapter(MarketKey.FUTURES, MARKET_INFO[MarketKey.FUTURES])
        result = await ingest_series(
            "futures",
            "RB0",
            Period.D1,
            bars=120,
            adjust="none",
            adapter=sim,
            allow_simulated=True,
        )
        assert result.ok is True
        assert result.rows == 120
        assert result.source == "sim"

        stored = get_store().read("futures", "RB0", Period.D1, "none")
        assert stored is not None and len(stored) == 120

        # 再次入库应合并而非重复
        await ingest_series(
            "futures",
            "RB0",
            Period.D1,
            bars=120,
            adjust="none",
            adapter=sim,
            allow_simulated=True,
        )
        assert get_store().series("futures", "RB0", Period.D1, "none").rows == 120  # type: ignore[union-attr]
    finally:
        reset_store()


def test_default_daily_history_start_uses_listing_date() -> None:
    assert resolve_history_start("", Period.D1) == EARLIEST_HISTORY_START
    assert resolve_history_start(None, Period.W1) == EARLIEST_HISTORY_START
    assert resolve_history_start("", Period.M1) is None
    assert resolve_history_start("2020-01-01", Period.D1) == "2020-01-01"


async def test_incremental_ingest_starts_from_local_watermark(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "store_dir", tmp_path)
    reset_store()
    store = get_store()
    market = MarketKey.A_SHARE
    info = MARKET_INFO[market]
    initial_end = datetime.now().replace(hour=15, minute=0, second=0, microsecond=0) - timedelta(
        days=10
    )
    try:
        store.write(
            market,
            "600519",
            Period.D1,
            make_bars(20, end=initial_end),
            "seed",
            "qfq",
            full_refresh=True,
        )
        adapter = FakeAdapter(market, info, "incremental", bars=make_bars(3))

        result = await ingest_series(
            market,
            "600519",
            Period.D1,
            bars=2000,
            start=EARLIEST_HISTORY_START,
            adjust="qfq",
            adapter=adapter,
            incremental=True,
            full_refresh_days=7,
        )

        assert result.ok is True
        assert adapter.last_start == (initial_end - timedelta(days=3)).date().isoformat()
        assert 60 <= adapter.last_limit < 2000

        # 没有全量校准记录的前复权序列先全量一次，防止历史复权断层。
        store.write(
            market,
            "000001",
            Period.D1,
            make_bars(20, end=initial_end),
            "seed",
            "qfq",
        )
        uncalibrated = FakeAdapter(market, info, "uncalibrated", bars=make_bars(3))
        await ingest_series(
            market,
            "000001",
            Period.D1,
            bars=2000,
            start=EARLIEST_HISTORY_START,
            adjust="qfq",
            adapter=uncalibrated,
            incremental=True,
            full_refresh_days=7,
        )
        assert uncalibrated.last_start == EARLIEST_HISTORY_START
        assert uncalibrated.last_limit == MAX_HISTORY_BARS
    finally:
        reset_store()


def test_health_registry_cooldown() -> None:
    registry = HealthRegistry(fail_threshold=2, cooldown=60.0)
    assert registry.is_healthy("x") is True
    registry.record("x", False, "boom")
    assert registry.is_healthy("x") is True
    registry.record("x", False, "boom")
    assert registry.is_healthy("x") is False
    report = registry.report()
    assert report["x"]["fails"] == 2
    assert report["x"]["cooling"] is True
    registry.record("x", True)
    assert registry.is_healthy("x") is True
