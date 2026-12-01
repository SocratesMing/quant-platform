"""Phase 1 架构重构测试：双线程池隔离、SQLite 行情清单迁移、运行期诊断接口。"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from datetime import datetime, timedelta

import httpx

from app.main import app
from app.schemas.market import KlineBar, Period
from app.services.market.base import (
    background_executor,
    interactive_executor,
    pool_stats,
    run_blocking,
    use_background_pool,
)
from app.services.market.store import LocalDataStore


def _bars(count: int = 5) -> list[KlineBar]:
    base = datetime(2026, 11, 20, 15, 0)
    return [
        KlineBar(
            time=(base + timedelta(days=i)).isoformat(timespec="minutes"),
            open=10.0 + i,
            high=11.0 + i,
            low=9.5 + i,
            close=10.5 + i,
            volume=1000.0 + i,
        )
        for i in range(count)
    ]


async def test_interactive_pool_is_isolated_from_saturated_background_pool() -> None:
    """后台线程池全部被慢任务占满时，前台交互线程池仍可立即返回。"""
    bg_workers = background_executor()._max_workers
    gate = threading.Event()
    started = threading.Event()
    started_count = 0
    lock = threading.Lock()

    def slow_bg_job() -> str:
        nonlocal started_count
        with lock:
            started_count += 1
            if started_count >= bg_workers:
                started.set()
        gate.wait(timeout=3.0)
        return threading.current_thread().name

    def fast_interactive_job() -> str:
        return threading.current_thread().name

    with use_background_pool():
        bg_tasks = [
            asyncio.create_task(run_blocking(slow_bg_job, timeout=4.0))
            for _ in range(bg_workers)
        ]

    # 等后台池全部被占满
    await asyncio.to_thread(started.wait, 2.0)

    t0 = time.perf_counter()
    thread_name = await run_blocking(fast_interactive_job, timeout=2.0)
    elapsed = time.perf_counter() - t0

    gate.set()
    bg_threads = await asyncio.gather(*bg_tasks)

    assert interactive_executor() is not background_executor()
    assert thread_name.startswith("market-interactive")
    assert all(name.startswith("market-background") for name in bg_threads)
    assert elapsed < 0.5  # 前台没有被后台池阻塞

    stats = pool_stats()
    assert stats["interactive"]["completed"] >= 1
    assert stats["background"]["completed"] >= bg_workers


def test_store_uses_sqlite_manifest_and_migrates_legacy_json(tmp_path) -> None:
    store = LocalDataStore(tmp_path)
    first = store.write("a_share", "000001", Period.D1, _bars(5), "source-a", "qfq")
    assert first.rows == 5
    assert first.revision == 1
    assert store.manifest_db_path.exists()
    assert not store.manifest_path.exists()
    assert store.stats()["manifest_backend"] == "sqlite"
    store.close()

    # 重新打开直接从 SQLite 恢复
    reopened = LocalDataStore(tmp_path)
    item = reopened.series("a_share", "000001", Period.D1, "qfq")
    assert item is not None and item.rows == 5 and item.revision == 1
    reopened.close()

    # 写入旧版 manifest.json，重启时自动迁移并归档为 manifest.json.migrated
    legacy_dir = tmp_path / "legacy"
    legacy_dir.mkdir()
    (legacy_dir / "manifest.json").write_text(
        json.dumps(
            {
                "a_share/600519/1d": {
                    "market": "a_share",
                    "symbol": "600519",
                    "period": "1d",
                    "rows": 3,
                    "start": "2026-11-20T00:00",
                    "end": "2026-11-24T00:00",
                    "source": "legacy",
                    "updated_at": "2026-11-24T15:00:00",
                }
            }
        ),
        encoding="utf-8",
    )
    migrated = LocalDataStore(legacy_dir)
    items = migrated.info()
    assert len(items) == 1
    assert items[0].symbol == "600519"
    assert items[0].adjust == "unknown"
    assert (legacy_dir / "manifest.json.migrated").exists()
    assert not (legacy_dir / "manifest.json").exists()
    migrated.close()


async def test_system_diagnostics_endpoint() -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test/api/v1") as client:
        res = await client.get("/system/diagnostics")
    assert res.status_code == 200
    body = res.json()
    assert "executors" in body
    assert "interactive" in body["executors"]
    assert "background" in body["executors"]
    assert "quote_hub" in body
    assert "store" in body
    assert "sources" in body
    assert "embedded_background_workers" in body
