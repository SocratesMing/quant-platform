"""定时同步调度：启动即拉取一次，之后按「可运行时调整」的间隔同步。"""

from __future__ import annotations

import asyncio

import pytest

from app.core.config import settings
from app.db.session import init_db
from app.services.sync import jobs as sync_jobs
from app.services.sync import service as sync_module
from app.services.sync.service import SyncState, sync_service


@pytest.fixture(autouse=True)
async def _isolated_sync_service(monkeypatch: pytest.MonkeyPatch):  # noqa: ANN202 - pytest fixture
    """每个用例从干净的调度状态开始，结束时确保后台任务已停。"""
    monkeypatch.setattr(settings, "data_mode", "sim")
    await init_db()
    await sync_service.stop()
    sync_service.state = SyncState()
    # 单例里的 Event/Lock 绑定在首次使用时的 event loop 上，而 pytest-asyncio
    # 每个用例换一个 loop，所以这里按当前 loop 重建一次。
    sync_service._stop = asyncio.Event()
    sync_service._lock = asyncio.Lock()
    sync_service._start_lock = asyncio.Lock()
    sync_service._job_tasks.clear()
    sync_service._active_job_id = ""
    sync_service._startup_completed = False
    try:
        yield
    finally:
        await sync_service.stop()
        sync_service.state = SyncState()


def test_interval_seconds_reads_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """间隔直接来自 settings，设置页保存后会被下一轮调度读到。"""
    cases = [(60, 3600.0), (5, 300.0), (1, 60.0), (0, 0.0), (-5, 0.0)]
    for minutes, expected in cases:
        monkeypatch.setattr(settings, "sync_interval_minutes", minutes)
        assert sync_service.interval_seconds() == expected


async def test_manual_submit_persists_job_and_finishes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "data_mode", "sim")
    submitted = await sync_service.submit("manual", force=True)
    job_id = str(submitted["job_id"])
    assert submitted["status"] in {"queued", "running"}

    for _ in range(100):
        job = await sync_jobs.get_job(job_id)
        assert job is not None
        if job["status"] in sync_jobs.TERMINAL_STATUSES:
            break
        await asyncio.sleep(0.01)

    assert job["status"] == "skipped"
    assert job["progress"] == 1.0
    assert "data_mode=sim" in str(job["summary"])


async def test_manual_submit_reuses_running_job(monkeypatch: pytest.MonkeyPatch) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    original = sync_service.run_once

    async def slow_run_once(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        started.set()
        await release.wait()
        return await original(*args, **kwargs)

    monkeypatch.setattr(sync_service, "run_once", slow_run_once)
    first = await sync_service.submit("manual", force=True)
    await asyncio.wait_for(started.wait(), timeout=1)
    second = await sync_service.submit("manual", force=True)

    assert second["reused"] is True
    assert second["job_id"] == first["job_id"]
    release.set()
    for _ in range(100):
        job = await sync_jobs.get_job(str(first["job_id"]))
        if job and job["status"] in sync_jobs.TERMINAL_STATUSES:
            break
        await asyncio.sleep(0.01)
    assert job and job["status"] == "skipped"


async def test_loop_pulls_once_on_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    """sync_on_startup=true：服务起来后立刻同步一次。"""
    monkeypatch.setattr(settings, "sync_on_startup", True)
    monkeypatch.setattr(sync_module, "STARTUP_DELAY_SECONDS", 0.01)
    monkeypatch.setattr(sync_module, "CONFIG_POLL_SECONDS", 0.05)
    monkeypatch.setattr(sync_service, "interval_seconds", lambda: 0.0)

    await sync_service.start()
    await asyncio.sleep(1.0)
    assert sync_service.state.runs == 1
    assert sync_service.state.last_reason == "startup"


async def test_loop_syncs_on_schedule_then_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    """间隔到点后自动再同步一次；stop() 之后不再触发。"""
    monkeypatch.setattr(settings, "sync_on_startup", False)
    monkeypatch.setattr(sync_service, "interval_seconds", lambda: 0.05)

    await sync_service.start()
    await asyncio.sleep(2.0)
    assert sync_service.state.runs >= 2
    assert sync_service.state.last_reason == "schedule"

    runs = sync_service.state.runs
    await sync_service.stop()
    assert sync_service._task is None
    await asyncio.sleep(0.2)
    assert sync_service.state.runs == runs


async def test_loop_picks_up_interval_changed_at_runtime(monkeypatch: pytest.MonkeyPatch) -> None:
    """关掉定时同步时后台任务仍在；重新开启后无需重启即可同步。"""
    monkeypatch.setattr(settings, "sync_on_startup", False)
    monkeypatch.setattr(sync_module, "CONFIG_POLL_SECONDS", 0.05)
    holder = {"seconds": 0.0}
    monkeypatch.setattr(sync_service, "interval_seconds", lambda: holder["seconds"])

    await sync_service.start()
    await asyncio.sleep(0.6)
    assert sync_service.state.runs == 0  # 间隔为 0：只轮询配置，不拉数据

    holder["seconds"] = 0.05  # 等价于设置页把同步间隔从 0 改成 60 分钟
    await asyncio.sleep(1.5)
    assert sync_service.state.runs >= 1
    assert sync_service.state.last_reason == "schedule"


async def test_loop_reschedules_right_after_interval_change(monkeypatch: pytest.MonkeyPatch) -> None:
    """把间隔改小后不必等完旧的排期：下一轮轮询就重新排期并按时同步。"""
    monkeypatch.setattr(settings, "sync_on_startup", False)
    monkeypatch.setattr(sync_module, "CONFIG_POLL_SECONDS", 0.05)
    holder = {"seconds": 3600.0}  # 先按 1 小时排期
    monkeypatch.setattr(sync_service, "interval_seconds", lambda: holder["seconds"])

    await sync_service.start()
    await asyncio.sleep(0.6)
    assert sync_service.state.runs == 0
    assert sync_service._next_run_at()  # 有排期

    holder["seconds"] = 0.05  # 设置页改成 5 秒（分钟级下限只影响真实配置）
    await asyncio.sleep(1.5)
    assert sync_service.state.runs >= 1


async def test_next_run_at_empty_when_schedule_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "sync_on_startup", False)
    monkeypatch.setattr(sync_module, "CONFIG_POLL_SECONDS", 0.05)
    monkeypatch.setattr(sync_service, "interval_seconds", lambda: 0.0)

    await sync_service.start()
    await asyncio.sleep(0.15)
    assert sync_service.status()["next_run_at"] == ""


async def test_blocking_startup_requires_real_domestic_data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "sync_on_startup", True)
    monkeypatch.setattr(settings, "sync_block_startup", True)
    monkeypatch.setattr(settings, "startup_sync_required", True)
    monkeypatch.setattr(settings, "data_mode", "live")
    monkeypatch.setattr(settings, "startup_required_markets", ["a_share", "futures"])

    async def fake_run_once(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return {
            "history": {
                "market_stats": {
                    "a_share": {"ok": 2, "failed": 0},
                    "futures": {"ok": 2, "failed": 0},
                }
            }
        }

    monkeypatch.setattr(sync_service, "run_once", fake_run_once)
    summary = await sync_service.startup_sync()
    assert summary["history"]["market_stats"]["futures"]["ok"] == 2
    assert sync_service.status()["startup_completed"] is True


async def test_blocking_startup_fails_when_required_market_has_no_real_data(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "sync_on_startup", True)
    monkeypatch.setattr(settings, "sync_block_startup", True)
    monkeypatch.setattr(settings, "startup_sync_required", True)
    monkeypatch.setattr(settings, "data_mode", "live")
    monkeypatch.setattr(settings, "startup_required_markets", ["a_share", "futures"])

    async def fake_run_once(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        return {
            "history": {
                "market_stats": {
                    "a_share": {"ok": 1, "failed": 0},
                    "futures": {"ok": 1, "failed": 1},
                }
            }
        }

    monkeypatch.setattr(sync_service, "run_once", fake_run_once)
    with pytest.raises(RuntimeError, match="futures"):
        await sync_service.startup_sync()
