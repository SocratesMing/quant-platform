"""异步数据库会话与初始化。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy import delete, event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.db.base import Base
from app.db.migrations import run_sqlite_migrations

engine = create_async_engine(
    settings.database_url,
    echo=settings.db_echo,
    future=True,
    pool_pre_ping=True,
)


if settings.database_url.startswith("sqlite"):

    @event.listens_for(engine.sync_engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record) -> None:  # pragma: no cover - 依赖 DBAPI
        """SQLite 默认不校验外键，级联删除会失效（导致 qa_turns 之类残留孤儿行）。"""
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        # 多 worker 共享 SQLite 时启用 WAL 并允许短时间等待写锁，降低
        # heartbeat / claim / cancel 并发下的 database is locked。
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.close()

SessionFactory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)


async def init_db() -> None:
    """创建数据表（首次启动时）。"""
    from app.db import models  # noqa: F401  确保模型已注册
    from app.db.models import QaSession, QaTurnRecord

    settings.data_dir.mkdir(parents=True, exist_ok=True)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        if settings.database_url.startswith("sqlite"):
            await run_sqlite_migrations(conn)
        # 早期版本没有开启 SQLite 外键校验，可能残留孤儿问答轮次（会占用 id/seq）。
        await conn.execute(
            delete(QaTurnRecord).where(QaTurnRecord.session_id.not_in(select(QaSession.id)))
        )


async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 依赖注入使用的会话。"""
    async with SessionFactory() as session:
        yield session


@asynccontextmanager
async def session_scope() -> AsyncGenerator[AsyncSession, None]:
    """脚本 / 后台任务中使用的会话上下文。"""
    async with SessionFactory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
