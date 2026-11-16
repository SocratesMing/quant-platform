from __future__ import annotations

import asyncio

from sqlalchemy import delete

from app.db.models import BacktestJob
from app.db.session import init_db, session_scope
from app.schemas.backtest import BacktestRequest, BacktestResult
from app.services.backtest.jobs import (
    BacktestJobManager,
    claim_next_job,
    finish_job,
    get_job,
)

_db_ready = False


async def _clear_jobs() -> None:
    global _db_ready
    if not _db_ready:
        await init_db()
        _db_ready = True
    async with session_scope() as session:
        await session.execute(delete(BacktestJob))


async def _wait_terminal(job_id: str, timeout: float = 2.0):  # noqa: ANN202
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        job = await get_job(job_id)
        if job and job["status"] in {"success", "failed", "cancelled"}:
            return job
        await asyncio.sleep(0.01)
    raise TimeoutError(f"job {job_id} did not finish")


async def _wait_status(job_id: str, expected: str, timeout: float = 2.0) -> None:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        job = await get_job(job_id)
        if job and job["status"] == expected:
            return
        await asyncio.sleep(0.01)
    raise TimeoutError(f"job {job_id} did not reach {expected}")


async def test_backtest_jobs_respect_priority_and_concurrency() -> None:
    await _clear_jobs()
    order: list[str] = []

    async def executor(_session, request: BacktestRequest) -> BacktestResult:
        order.append(request.name)
        await asyncio.sleep(0.01)
        return BacktestResult(
            status="success",
            market=request.market,
            symbol=request.symbol,
            period=request.period,
        )

    manager = BacktestJobManager(max_concurrency=1, executor=executor, poll_seconds=0.01)
    low = await manager.submit(BacktestRequest(code="x", name="low"), priority=0)
    high = await manager.submit(BacktestRequest(code="x", name="high"), priority=10)
    try:
        await manager.start()
        high_job = await _wait_terminal(str(high["job_id"]))
        low_job = await _wait_terminal(str(low["job_id"]))
        assert high_job["status"] == "success"
        assert low_job["status"] == "success"
        assert order == ["high", "low"]
    finally:
        await manager.stop()


async def test_cancel_queued_and_running_backtest_jobs() -> None:
    await _clear_jobs()
    started = asyncio.Event()

    async def executor(_session, request: BacktestRequest) -> BacktestResult:
        started.set()
        await asyncio.Event().wait()
        raise AssertionError("unreachable")

    manager = BacktestJobManager(max_concurrency=1, executor=executor, poll_seconds=0.01)
    queued = await manager.submit(BacktestRequest(code="x", name="queued"))
    cancelled = await manager.cancel(str(queued["job_id"]))
    assert cancelled and cancelled["status"] == "cancelled"

    running = await manager.submit(BacktestRequest(code="x", name="running"))
    try:
        await manager.start()
        await asyncio.wait_for(started.wait(), timeout=1)
        result = await manager.cancel(str(running["job_id"]))
        assert result and result["status"] == "cancelled"
    finally:
        await manager.stop()


async def test_two_workers_claim_distinct_jobs_atomically() -> None:
    await _clear_jobs()
    order: list[str] = []
    release = asyncio.Event()

    async def executor(_session, request: BacktestRequest) -> BacktestResult:
        order.append(request.name)
        await release.wait()
        return BacktestResult(
            status="success",
            market=request.market,
            symbol=request.symbol,
            period=request.period,
        )

    first_manager = BacktestJobManager(
        max_concurrency=1,
        executor=executor,
        poll_seconds=0.01,
        worker_id="worker-a",
    )
    second_manager = BacktestJobManager(
        max_concurrency=1,
        executor=executor,
        poll_seconds=0.01,
        worker_id="worker-b",
    )
    first = await first_manager.submit(BacktestRequest(code="x", name="first"))
    second = await second_manager.submit(BacktestRequest(code="x", name="second"))
    try:
        await first_manager.start()
        await _wait_status(str(first["job_id"]), "running")
        await second_manager.start()
        await _wait_status(str(second["job_id"]), "running")
        release.set()
        first_job = await _wait_terminal(str(first["job_id"]))
        second_job = await _wait_terminal(str(second["job_id"]))
        assert sorted(order) == ["first", "second"]
        assert first_job["status"] == second_job["status"] == "success"
        assert first_job["attempts"] == second_job["attempts"] == 1
        assert {
            first_job["worker_id"],
            second_job["worker_id"],
        } == {"worker-a", "worker-b"}
    finally:
        await first_manager.stop()
        await second_manager.stop()


async def test_only_claiming_worker_can_finish_job() -> None:
    await _clear_jobs()
    job = await BacktestJobManager(worker_id="owner").submit(
        BacktestRequest(code="x", name="owned")
    )
    claimed = await claim_next_job("owner", lease_seconds=60)
    assert claimed and claimed["job_id"] == job["job_id"]

    unchanged = await finish_job(
        str(job["job_id"]),
        worker_id="intruder",
        status="success",
        finished_at=None,
    )
    assert unchanged and unchanged["status"] == "running"

    finished = await finish_job(
        str(job["job_id"]),
        worker_id="owner",
        status="success",
        finished_at=None,
    )
    assert finished and finished["status"] == "success"
