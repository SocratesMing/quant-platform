"""轻量版本化数据库迁移引擎（替代 init_db 内联的零散 ALTER TABLE）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncConnection

from app.core.logging import logger


@dataclass(frozen=True, slots=True)
class Migration:
    version: str
    description: str
    apply: Callable[[AsyncConnection], Awaitable[None]]


async def _table_columns(conn: AsyncConnection, table: str) -> set[str]:
    result = await conn.exec_driver_sql(f"PRAGMA table_info({table})")
    return {str(row[1]) for row in result.fetchall()}


async def _ensure_columns(
    conn: AsyncConnection,
    table: str,
    columns: dict[str, str],
) -> None:
    existing = await _table_columns(conn, table)
    for name, ddl in columns.items():
        if name not in existing:
            await conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {name} {ddl}")


async def _m0001_backtest_runs_columns(conn: AsyncConnection) -> None:
    await _ensure_columns(
        conn,
        "backtest_runs",
        {
            "factor_id": "INTEGER",
            "strategy_version_no": "INTEGER",
            "code_snapshot": "TEXT NOT NULL DEFAULT ''",
            "symbols": "JSON NOT NULL DEFAULT '[]'",
        },
    )
    await conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_backtest_runs_factor_id ON backtest_runs (factor_id)"
    )


async def _m0002_backtest_jobs_lease(conn: AsyncConnection) -> None:
    await _ensure_columns(
        conn,
        "backtest_jobs",
        {
            "worker_id": "VARCHAR(128)",
            "heartbeat_at": "DATETIME",
            "lease_expires_at": "DATETIME",
            "attempts": "INTEGER NOT NULL DEFAULT 0",
        },
    )
    await conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_backtest_jobs_worker_id ON backtest_jobs (worker_id)"
    )
    await conn.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_backtest_jobs_lease_expires_at "
        "ON backtest_jobs (lease_expires_at)"
    )


async def _m0003_simulation_signals_slot_action(conn: AsyncConnection) -> None:
    await _ensure_columns(
        conn,
        "simulation_signals",
        {
            "slot": "VARCHAR(16) NOT NULL DEFAULT 'bar'",
            "action": "VARCHAR(32) NOT NULL DEFAULT ''",
        },
    )


async def _m0004_simulation_signals_details(conn: AsyncConnection) -> None:
    await _ensure_columns(
        conn,
        "simulation_signals",
        {
            "details": "JSON NOT NULL DEFAULT '{}'",
        },
    )


MIGRATIONS: tuple[Migration, ...] = (
    Migration("0001", "backtest_runs 补充因子、版本快照与组合标的字段", _m0001_backtest_runs_columns),
    Migration("0002", "backtest_jobs 补充 worker 租约与心跳字段", _m0002_backtest_jobs_lease),
    Migration("0003", "simulation_signals 补充时段 slot 与动作 action 字段", _m0003_simulation_signals_slot_action),
    Migration(
        "0004",
        "simulation_signals 补充逐标的明细 details（名称/盈亏/持有时间）",
        _m0004_simulation_signals_details,
    ),
)


async def run_sqlite_migrations(conn: AsyncConnection) -> list[str]:
    """按版本号顺序幂等执行 SQLite 迁移，记录到 schema_migrations 表。"""
    await conn.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version VARCHAR(32) PRIMARY KEY,
            description TEXT NOT NULL,
            applied_at TEXT NOT NULL
        )
        """
    )
    rows = await conn.exec_driver_sql("SELECT version FROM schema_migrations")
    applied = {str(row[0]) for row in rows.fetchall()}
    executed: list[str] = []
    for migration in MIGRATIONS:
        if migration.version in applied:
            continue
        await migration.apply(conn)
        await conn.exec_driver_sql(
            "INSERT INTO schema_migrations (version, description, applied_at) VALUES (?, ?, ?)",
            (
                migration.version,
                migration.description,
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        executed.append(migration.version)
        logger.info("数据库迁移已应用：{} - {}", migration.version, migration.description)
    return executed
