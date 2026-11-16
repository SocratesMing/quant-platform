"""策略服务启动任务。"""

from __future__ import annotations

import asyncio

from sqlalchemy import select

from app.core.config import settings
from app.core.logging import logger
from app.db.models import Strategy
from app.db.session import SessionFactory
from app.services.strategy import workspace


async def sync_strategy_workspaces() -> None:
    """启动时补齐每个策略的工作目录（含版本快照与 meta.json）。"""
    try:
        async with SessionFactory() as session:
            rows = list((await session.execute(select(Strategy))).scalars().all())
            items = [workspace.snapshot(row) for row in rows]
        count = await asyncio.to_thread(workspace.sync_many, items)
        logger.info("策略工作目录：{}（已同步 {} 个策略）", settings.strategy_root, count)
    except Exception as exc:  # noqa: BLE001 - 目录同步失败不阻塞启动
        logger.warning("策略工作目录同步失败：{}", exc)
