from __future__ import annotations

from app.core.cache import cache
from app.services.market.ingest import IngestResult
from app.services.sync.events import (
    DataRevisionHub,
    dataset_key,
    publish_changed_datasets,
)


async def test_dataset_change_publishes_only_actual_changes() -> None:
    hub = DataRevisionHub()
    events = hub.publish_many(
        "job-1",
        [
            {
                "market": "a_share",
                "symbol": "600519",
                "period": "1d",
                "adjust": "qfq",
                "ok": True,
                "changed": True,
                "revision": 4,
            },
            {
                "market": "a_share",
                "symbol": "000001",
                "period": "1d",
                "adjust": "qfq",
                "ok": True,
                "changed": False,
                "revision": 2,
            },
        ],
    )

    assert len(events) == 1
    assert events[0].seq == 1
    assert events[0].dataset["symbol"] == "600519"
    assert events[0].revision == 4

    stream = hub.stream(after=0)
    frame = await anext(stream)
    assert "event: dataset.changed" in frame
    assert '"revision":4' in frame
    await stream.aclose()


def test_changed_ingest_publishes_event_and_invalidates_dataset_cache() -> None:
    result = IngestResult(
        market="a_share",
        symbol="600519",
        period="1d",
        adjust="qfq",
        ok=True,
        revision=5,
        changed=True,
    )
    tag = dataset_key("a_share", "600519", "1d", "qfq")
    cache.set("cached-kline", {"bars": 1}, 60, tags={tag})

    events = publish_changed_datasets("data-ingest-test", [result.to_dict()])

    assert len(events) == 1
    assert events[0].revision == 5
    assert cache.get("cached-kline") is None
