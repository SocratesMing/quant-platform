"""Publish migrated AKQuant strategy sources as new immutable DB versions."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.db.models import Strategy
from app.db.session import SessionFactory
from app.schemas.strategy import StrategyVersionCreate
from app.services.strategy import workspace
from app.services.strategy.manager import add_version

BACKEND = Path(__file__).resolve().parents[1]
INDEX = BACKEND / "data" / "strategies" / "_index.json"
MIGRATED_MARKER = "class AkQuantStrategy(Strategy)"


async def _run(*, dry_run: bool) -> None:
    index = json.loads(INDEX.read_text(encoding="utf-8"))
    async with SessionFactory() as session:
        for raw_id, directory in sorted(index.items(), key=lambda item: int(item[0])):
            strategy_id = int(raw_id)
            path = BACKEND / "data" / "strategies" / directory / "strategy.py"
            strategy = (
                (
                    await session.execute(
                        select(Strategy)
                        .where(Strategy.id == strategy_id)
                        .options(selectinload(Strategy.versions))
                        .execution_options(populate_existing=True)
                    )
                )
                .scalars()
                .first()
            )
            if strategy is None:
                raise RuntimeError(f"数据库中不存在策略 {strategy_id}")
            latest = max(
                strategy.versions,
                key=lambda item: item.version_no,
                default=None,
            )
            file_code = path.read_text(encoding="utf-8")
            code = (
                file_code
                if MIGRATED_MARKER in file_code
                else latest.code
                if latest is not None
                else file_code
            )
            if MIGRATED_MARKER not in code:
                raise RuntimeError(f"{path} 尚未迁移为 AKQuant Strategy")
            if latest is not None and MIGRATED_MARKER in (latest.code or ""):
                if latest.code != code and (latest.note or "").startswith("迁移为 AKQuant"):
                    print(f"repair strategy={strategy_id} latest=v{latest.version_no} migration snapshot")
                    if not dry_run:
                        latest.code = code
                        latest.params = dict(strategy.params or {})
                        await session.commit()
                else:
                    print(f"skip strategy={strategy_id} latest=v{latest.version_no}")
                if not dry_run:
                    strategy = (
                        (
                            await session.execute(
                                select(Strategy)
                                .where(Strategy.id == strategy_id)
                                .options(selectinload(Strategy.versions))
                                .execution_options(populate_existing=True)
                            )
                        )
                        .scalars()
                        .first()
                    )
                    assert strategy is not None
                    await asyncio.to_thread(
                        workspace.sync_versions,
                        workspace.snapshot(strategy),
                    )
                continue
            print(
                f"{'check' if dry_run else 'publish'} strategy={strategy_id} "
                f"{strategy.name} latest=v{strategy.latest_version} -> v{strategy.latest_version + 1}"
            )
            if dry_run:
                continue
            await add_version(
                session,
                strategy,
                StrategyVersionCreate(
                    code=code,
                    params=dict(strategy.params or {}),
                    note="迁移为 AKQuant Strategy 类格式；信号与回测基线保持一致",
                ),
            )
            await session.commit()
            strategy = (
                (
                    await session.execute(
                        select(Strategy)
                        .where(Strategy.id == strategy_id)
                        .options(selectinload(Strategy.versions))
                        .execution_options(populate_existing=True)
                    )
                )
                .scalars()
                .first()
            )
            assert strategy is not None
            await asyncio.to_thread(
                workspace.sync_versions,
                workspace.snapshot(strategy),
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    asyncio.run(_run(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
