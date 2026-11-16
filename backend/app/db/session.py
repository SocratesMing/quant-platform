"""异步数据库会话与初始化。"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from sqlalchemy import delete, event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.db.base import Base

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
            backtest_columns = await conn.exec_driver_sql(
                "PRAGMA table_info(backtest_runs)"
            )
            existing_backtest_columns = {
                str(row[1]) for row in backtest_columns.fetchall()
            }
            if "factor_id" not in existing_backtest_columns:
                await conn.exec_driver_sql(
                    "ALTER TABLE backtest_runs ADD COLUMN factor_id INTEGER"
                )
            if "strategy_version_no" not in existing_backtest_columns:
                await conn.exec_driver_sql(
                    "ALTER TABLE backtest_runs ADD COLUMN strategy_version_no INTEGER"
                )
            if "code_snapshot" not in existing_backtest_columns:
                await conn.exec_driver_sql(
                    "ALTER TABLE backtest_runs ADD COLUMN code_snapshot TEXT NOT NULL DEFAULT ''"
                )
            if "symbols" not in existing_backtest_columns:
                await conn.exec_driver_sql(
                    "ALTER TABLE backtest_runs ADD COLUMN symbols JSON NOT NULL DEFAULT '[]'"
                )
            await conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_backtest_runs_factor_id "
                "ON backtest_runs (factor_id)"
            )
            table_info = await conn.exec_driver_sql("PRAGMA table_info(backtest_jobs)")
            columns = {str(row[1]) for row in table_info.fetchall()}
            missing_columns = {
                "worker_id": "VARCHAR(128)",
                "heartbeat_at": "DATETIME",
                "lease_expires_at": "DATETIME",
                "attempts": "INTEGER NOT NULL DEFAULT 0",
            }
            for name, ddl in missing_columns.items():
                if name not in columns:
                    await conn.exec_driver_sql(
                        f"ALTER TABLE backtest_jobs ADD COLUMN {name} {ddl}"
                    )
            await conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_backtest_jobs_worker_id "
                "ON backtest_jobs (worker_id)"
            )
            await conn.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_backtest_jobs_lease_expires_at "
                "ON backtest_jobs (lease_expires_at)"
            )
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
