"""同步任务的数据库状态读写。"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import select

from app.db.models import SyncRun
from app.db.session import session_scope

TERMINAL_STATUSES = {"success", "partial", "failed", "skipped", "cancelled"}


def _iso(value: datetime | None) -> str:
    return value.isoformat(timespec="seconds") if value else ""


def job_payload(row: SyncRun) -> dict[str, Any]:
    progress = 1.0 if row.status in TERMINAL_STATUSES else 0.0
    if row.status not in TERMINAL_STATUSES and row.total > 0:
        progress = min(1.0, max(0.0, row.completed / row.total))
    return {
        "job_id": row.job_id,
        "reason": row.reason,
        "force": row.force,
        "status": row.status,
        "stage": row.stage,
        "total": row.total,
        "completed": row.completed,
        "failed": row.failed,
        "progress": round(progress, 4),
        "summary": dict(row.summary or {}),
        "error": row.error or "",
        "duration_ms": row.duration_ms,
        "created_at": _iso(row.created_at),
        "started_at": _iso(row.started_at),
        "finished_at": _iso(row.finished_at),
    }


async def create_job(reason: str, *, force: bool = False) -> dict[str, Any]:
    job_id = uuid4().hex
    async with session_scope() as session:
        row = SyncRun(
            job_id=job_id,
            reason=reason,
            force=force,
            status="queued",
            stage="queued",
        )
        session.add(row)
        await session.flush()
        return job_payload(row)


async def get_job(job_id: str) -> dict[str, Any] | None:
    async with session_scope() as session:
        row = (
            await session.execute(select(SyncRun).where(SyncRun.job_id == job_id))
        ).scalar_one_or_none()
        return job_payload(row) if row else None


async def get_running_job() -> dict[str, Any] | None:
    async with session_scope() as session:
        row = (
            await session.execute(
                select(SyncRun)
                .where(SyncRun.status.in_(("queued", "running")))
                .order_by(SyncRun.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return job_payload(row) if row else None


async def list_jobs(limit: int = 20) -> list[dict[str, Any]]:
    async with session_scope() as session:
        rows = (
            await session.execute(
                select(SyncRun).order_by(SyncRun.created_at.desc()).limit(max(1, min(limit, 100)))
            )
        ).scalars()
        return [job_payload(row) for row in rows]


async def update_job(job_id: str, **values: Any) -> dict[str, Any] | None:
    async with session_scope() as session:
        row = (
            await session.execute(select(SyncRun).where(SyncRun.job_id == job_id))
        ).scalar_one_or_none()
        if row is None:
            return None
        for key, value in values.items():
            if hasattr(row, key):
                setattr(row, key, value)
        await session.flush()
        return job_payload(row)


async def recover_incomplete_jobs() -> int:
    """进程上次异常退出时，把遗留的 queued/running 任务明确标记为中断。"""
    now = datetime.now()
    async with session_scope() as session:
        rows = list(
            (
                await session.execute(
                    select(SyncRun).where(SyncRun.status.in_(("queued", "running")))
                )
            ).scalars()
        )
        for row in rows:
            row.status = "failed"
            row.stage = "interrupted"
            row.error = "同步进程已退出，任务未正常完成"
            row.finished_at = now
            if row.started_at:
                row.duration_ms = max(0.0, (now - row.started_at).total_seconds() * 1000)
        return len(rows)
