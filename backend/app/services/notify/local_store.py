"""本地信号盒子的持久化：落库、列表、未读与裁剪。"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import OperationalError

from app.core.config import settings
from app.core.logging import logger
from app.db.models import LocalSignalMessage
from app.db.session import SessionFactory

DEFAULT_KEEP_DAYS = 30
DEFAULT_MAX_ROWS = 1000
MAX_LIMIT = 200


def _title_of(text: str) -> str:
    first = (text or "").strip().splitlines()[0] if (text or "").strip() else ""
    if first.startswith("【") and "】" in first:
        return first[1 : first.index("】")].strip()[:128]
    return first[:40]


async def save_message(text: str, *, kind: str = "simulation", source: str = "") -> int:
    """写入一条本地消息，返回主键；随后按保留策略裁剪。"""
    body = str(text or "")

    def _row() -> LocalSignalMessage:
        return LocalSignalMessage(
            kind=str(kind or "simulation")[:16],
            source=str(source or "")[:64],
            title=_title_of(body),
            body=body,
        )

    async def _write() -> int:
        async with SessionFactory() as session:
            row = _row()
            session.add(row)
            await session.commit()
            await session.refresh(row)
            return int(row.id)

    try:
        message_id = await _write()
    except OperationalError as exc:  # SQLite 写锁：跨会话写入时偶发
        if "locked" not in str(exc).lower():
            raise
        await asyncio.sleep(0.05)
        message_id = await _write()
    await trim(keep_days=int(getattr(settings, "notify_local_keep_days", DEFAULT_KEEP_DAYS)))
    return message_id


async def list_messages(
    *, limit: int = 50, before_id: int | None = None
) -> list[LocalSignalMessage]:
    """按时间倒序取消息；before_id 用于翻页。"""
    size = max(1, min(int(limit or 50), MAX_LIMIT))
    async with SessionFactory() as session:
        stmt = (
            select(LocalSignalMessage)
            .order_by(LocalSignalMessage.id.desc())
            .limit(size)
        )
        if before_id is not None:
            stmt = stmt.where(LocalSignalMessage.id < int(before_id))
        rows = (await session.execute(stmt)).scalars().all()
    return list(rows)


async def unread_count() -> int:
    async with SessionFactory() as session:
        return int(
            (
                await session.execute(
                    select(func.count(LocalSignalMessage.id)).where(
                        LocalSignalMessage.read_at.is_(None)
                    )
                )
            ).scalar_one()
            or 0
        )


async def latest_id() -> int:
    async with SessionFactory() as session:
        value = await session.scalar(select(func.max(LocalSignalMessage.id)))
    return int(value or 0)


async def mark_read(*, ids: list[int] | None = None) -> int:
    """标记已读；ids 为空表示全部已读。返回更新条数。"""
    stmt = update(LocalSignalMessage).where(LocalSignalMessage.read_at.is_(None))
    if ids:
        stmt = stmt.where(LocalSignalMessage.id.in_([int(item) for item in ids]))
    stmt = stmt.values(read_at=datetime.now())
    async with SessionFactory() as session:
        result = await session.execute(stmt)
        await session.commit()
        return int(result.rowcount or 0)


async def trim(*, keep_days: int = DEFAULT_KEEP_DAYS, max_rows: int = DEFAULT_MAX_ROWS) -> int:
    """删除过期消息，并把总量压到 max_rows 以内；返回删除条数。"""
    removed = 0
    cutoff = datetime.now() - timedelta(days=max(0, int(keep_days)))
    async with SessionFactory() as session:
        result = await session.execute(
            delete(LocalSignalMessage).where(LocalSignalMessage.created_at < cutoff)
        )
        removed += int(result.rowcount or 0)
        keep_ids = (
            select(LocalSignalMessage.id)
            .order_by(LocalSignalMessage.id.desc())
            .limit(max(1, int(max_rows)))
        )
        overflow = await session.execute(
            delete(LocalSignalMessage).where(LocalSignalMessage.id.notin_(keep_ids))
        )
        removed += int(overflow.rowcount or 0)
        await session.commit()
    if removed:
        logger.info("本地信号盒子清理 {} 条（保留 {} 天 / 最多 {} 条）", removed, keep_days, max_rows)
    return removed
