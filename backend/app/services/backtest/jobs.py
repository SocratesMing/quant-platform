"""持久化回测任务队列与后台执行器。"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import logger
from app.db.models import BacktestJob
from app.db.session import session_scope
from app.schemas.backtest import BacktestRequest, BacktestResult
from app.services.backtest.runner import execute
from app.services.backtest.submission import build_backtest_spec
from app.services.strategy.runtime import StrategyError

TERMINAL_JOB_STATUSES = {"success", "failed", "cancelled"}
BacktestExecutor = Callable[[AsyncSession, BacktestRequest], Awaitable[BacktestResult]]


def _iso(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") if value else ""


def job_payload(row: BacktestJob) -> dict[str, Any]:
    return {
        "job_id": row.job_id,
        "priority": row.priority,
        "status": row.status,
        "worker_id": row.worker_id or "",
        "attempts": row.attempts,
        "heartbeat_at": _iso(row.heartbeat_at),
        "lease_expires_at": _iso(row.lease_expires_at),
        "run_id": row.run_id,
        "error": row.error or "",
        "payload": dict(row.payload or {}),
        "created_at": _iso(row.created_at),
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
    }


async def create_job(payload: BacktestRequest, *, priority: int = 0) -> dict[str, Any]:
    job_id = uuid4().hex
    async with session_scope() as session:
        row = BacktestJob(
            job_id=job_id,
            payload=payload.model_dump(mode="json"),
            priority=max(-100, min(int(priority), 100)),
            status="queued",
        )
        session.add(row)
        await session.flush()
        return job_payload(row)


async def get_job(job_id: str) -> dict[str, Any] | None:
    async with session_scope() as session:
        row = (
            await session.execute(select(BacktestJob).where(BacktestJob.job_id == job_id))
        ).scalar_one_or_none()
        return job_payload(row) if row else None


async def list_jobs(limit: int = 30) -> list[dict[str, Any]]:
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(BacktestJob)
                .order_by(BacktestJob.created_at.desc())
                .limit(max(1, min(limit, 100)))
            )
        ).scalars()
        return [job_payload(row) for row in rows]


async def update_job(job_id: str, **values: Any) -> dict[str, Any] | None:
    async with session_scope() as session:
        row = (
            await session.execute(select(BacktestJob).where(BacktestJob.job_id == job_id))
        ).scalar_one_or_none()
        if row is None:
            return None
        for key, value in values.items():
            if hasattr(row, key):
                setattr(row, key, value)
        await session.flush()
        return job_payload(row)


async def finish_job(
    job_id: str,
    *,
    worker_id: str | None = None,
    **values: Any,
) -> dict[str, Any] | None:
    """写终态；外部 worker 已标记 cancelled 时不得再覆盖。"""
    async with session_scope() as session:
        row = (
            await session.execute(select(BacktestJob).where(BacktestJob.job_id == job_id))
        ).scalar_one_or_none()
        if row is None or row.status == "cancelled":
            return job_payload(row) if row else None
        if worker_id is not None and row.worker_id != worker_id:
            return job_payload(row)
        for key, value in values.items():
            if hasattr(row, key):
                setattr(row, key, value)
        await session.flush()
        return job_payload(row)


async def claim_next_job(worker_id: str, lease_seconds: float) -> dict[str, Any] | None:
    now = datetime.now()
    lease_until = now + timedelta(seconds=max(1.0, lease_seconds))
    async with session_scope() as session:
        candidate = (
            select(BacktestJob.id)
            .where(BacktestJob.status == "queued")
            .order_by(BacktestJob.priority.desc(), BacktestJob.created_at.asc())
            .limit(1)
            .scalar_subquery()
        )
        claimed_id = (
            await session.execute(
                update(BacktestJob)
                .where(
                    BacktestJob.id == candidate,
                    BacktestJob.status == "queued",
                )
                .values(
                    status="running",
                    worker_id=worker_id,
                    heartbeat_at=now,
                    lease_expires_at=lease_until,
                    started_at=now,
                    error=None,
                    attempts=BacktestJob.attempts + 1,
                )
                .returning(BacktestJob.id)
            )
        ).scalar_one_or_none()
        if claimed_id is None:
            return None
        row = await session.get(BacktestJob, claimed_id)
        return job_payload(row) if row else None


async def heartbeat_job(
    job_id: str,
    worker_id: str,
    lease_seconds: float,
) -> bool:
    now = datetime.now()
    async with session_scope() as session:
        claimed_id = (
            await session.execute(
                update(BacktestJob)
                .where(
                    BacktestJob.job_id == job_id,
                    BacktestJob.status == "running",
                    BacktestJob.worker_id == worker_id,
                )
                .values(
                    heartbeat_at=now,
                    lease_expires_at=now + timedelta(seconds=max(1.0, lease_seconds)),
                )
                .returning(BacktestJob.id)
            )
        ).scalar_one_or_none()
        return claimed_id is not None


async def recover_expired_jobs() -> int:
    now = datetime.now()
    async with session_scope() as session:
        rows = list(
            (
                await session.execute(
                    select(BacktestJob).where(
                        BacktestJob.status == "running",
                        (
                            BacktestJob.lease_expires_at.is_(None)
                            | (BacktestJob.lease_expires_at < now)
                        ),
                    )
                )
            ).scalars()
        )
        for row in rows:
            row.status = "failed"
            row.error = "worker 心跳租约已过期"
            row.finished_at = now
            row.worker_id = None
            row.heartbeat_at = None
            row.lease_expires_at = None
        return len(rows)

async def execute_request(session: AsyncSession, request: BacktestRequest) -> BacktestResult:
    spec = await build_backtest_spec(session, request)
    return await execute(session, spec)


class BacktestJobManager:
    def __init__(
        self,
        *,
        max_concurrency: int | None = None,
        executor: BacktestExecutor | None = None,
        poll_seconds: float = 0.5,
        worker_id: str | None = None,
        lease_seconds: float | None = None,
    ) -> None:
        self.max_concurrency = max(
            1,
            int(max_concurrency or settings.backtest_max_concurrency),
        )
        self._executor = executor or execute_request
        self._poll_seconds = max(0.1, poll_seconds)
        self.worker_id = worker_id or (
            f"{socket.gethostname()}:{os.getpid()}:{uuid4().hex[:8]}"
        )
        self.lease_seconds = max(2.0, lease_seconds or settings.backtest_worker_lease_seconds)
        self._heartbeat_interval = max(0.2, min(self.lease_seconds / 3, 20.0))
        self._last_heartbeat = 0.0
        self._task: asyncio.Task[None] | None = None
        self._running: dict[str, asyncio.Task[None]] = {}
        self._wake = asyncio.Event()
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if self._task is not None:
            return
        recovered = await recover_expired_jobs()
        if recovered:
            logger.warning("回测任务恢复：{} 个租约过期任务已标记为失败", recovered)
        self._stop = asyncio.Event()
        self._wake = asyncio.Event()
        self._task = asyncio.create_task(self._dispatch(), name="backtest-jobs")
        self._wake.set()
        logger.info(
            "回测队列已启动：worker={}，最大并发={}，租约={}s",
            self.worker_id,
            self.max_concurrency,
            self.lease_seconds,
        )

    async def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        task, self._task = self._task, None
        if task is not None:
            try:
                await asyncio.wait_for(task, timeout=max(2.0, self._poll_seconds * 3))
            except TimeoutError:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
            except asyncio.CancelledError:
                pass
        tasks = list(self._running.values())
        for item in tasks:
            item.cancel()
        for item in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await item
        self._running.clear()

    async def submit(self, payload: BacktestRequest, *, priority: int = 0) -> dict[str, Any]:
        job = await create_job(payload, priority=priority)
        self._wake.set()
        return job

    async def cancel(self, job_id: str) -> dict[str, Any] | None:
        job = await get_job(job_id)
        if job is None or job["status"] in TERMINAL_JOB_STATUSES:
            return job
        if job["status"] == "queued":
            updated = await update_job(
                job_id,
                status="cancelled",
                error="任务在执行前已取消",
                finished_at=datetime.now(),
            )
            task = self._running.get(job_id)
            if task is not None:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task
                return await get_job(job_id)
            return updated
        task = self._running.get(job_id)
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        else:
            await update_job(
                job_id,
                status="cancelled",
                error="回测任务已取消",
                finished_at=datetime.now(),
            )
        return await get_job(job_id)

    async def _dispatch(self) -> None:
        try:
            while not self._stop.is_set():
                self._wake.clear()
                await self._heartbeat_running_jobs()
                await self._cancel_remote_jobs()
                while not self._stop.is_set() and len(self._running) < self.max_concurrency:
                    job = await claim_next_job(self.worker_id, self.lease_seconds)
                    if job is None:
                        break
                    job_id = str(job["job_id"])
                    task = asyncio.create_task(
                        self._execute_job(job_id, job["payload"]),
                        name=f"backtest-{job_id[:8]}",
                    )
                    self._running[job_id] = task
                    task.add_done_callback(
                        lambda _task, key=job_id: self._job_done(key)
                    )
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(
                        self._wake.wait(),
                        timeout=self._poll_seconds,
                    )
        finally:
            if self._task is asyncio.current_task():
                self._task = None

    def _job_done(self, job_id: str) -> None:
        self._running.pop(job_id, None)
        self._wake.set()

    async def _cancel_remote_jobs(self) -> None:
        for job_id, task in list(self._running.items()):
            job = await get_job(job_id)
            if job and job["status"] == "cancelled":
                task.cancel()

    async def _heartbeat_running_jobs(self) -> None:
        if not self._running:
            return
        now = asyncio.get_running_loop().time()
        if now - self._last_heartbeat < self._heartbeat_interval:
            return
        self._last_heartbeat = now
        for job_id, task in list(self._running.items()):
            if not await heartbeat_job(job_id, self.worker_id, self.lease_seconds):
                task.cancel()

    async def _execute_job(self, job_id: str, payload: dict[str, Any]) -> None:
        try:
            request = BacktestRequest.model_validate(payload)
            async with session_scope() as session:
                result = await self._executor(session, request)
            status = "success" if result.status == "success" else "failed"
            await finish_job(
                job_id,
                worker_id=self.worker_id,
                status=status,
                run_id=result.run_id,
                error=result.error,
                finished_at=datetime.now(),
            )
        except asyncio.CancelledError:
            await finish_job(
                job_id,
                worker_id=self.worker_id,
                status="cancelled",
                error="回测任务已取消",
                finished_at=datetime.now(),
            )
            raise
        except TimeoutError:
            await finish_job(
                job_id,
                worker_id=self.worker_id,
                status="failed",
                error="策略执行超时",
                finished_at=datetime.now(),
            )
        except (StrategyError, ValueError) as exc:
            await finish_job(
                job_id,
                worker_id=self.worker_id,
                status="failed",
                error=str(exc),
                finished_at=datetime.now(),
            )
        except Exception as exc:  # noqa: BLE001
            await finish_job(
                job_id,
                worker_id=self.worker_id,
                status="failed",
                error=f"{type(exc).__name__}: {exc}",
                finished_at=datetime.now(),
            )
            logger.exception("后台回测任务失败：{}", job_id)


backtest_jobs = BacktestJobManager()
