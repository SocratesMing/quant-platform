"""仿真账户后台执行循环与服务重启自动恢复。"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from datetime import datetime, timedelta

from sqlalchemy import select

from app.core.config import settings
from app.core.logging import logger
from app.db.models import SimulationAccount, SimulationLog
from app.db.session import SessionFactory
from app.services.market.base import use_background_pool
from app.services.notify.service import enabled_channels
from app.services.simulation.engine import simulation_engine
from app.services.simulation.publisher import SimulationError
from app.services.simulation.signal_push import signal_notifier

LEGACY_PNL_SNAPSHOT_SECONDS = 300
LEGACY_MARKET_REFRESH_SECONDS = 60
INTERVAL_MIGRATION_VERSION = 2


def _market_refresh_seconds(account: SimulationAccount) -> int:
    """账号级行情拉取间隔；非法或旧配置回退到全局默认值。"""
    try:
        configured = int(
            (account.execution or {}).get(
                "poll_interval_seconds",
                settings.simulation_market_refresh_seconds,
            )
        )
    except (TypeError, ValueError):
        configured = settings.simulation_market_refresh_seconds
    return max(10, configured)


def _pnl_interval_seconds(account: SimulationAccount) -> int:
    try:
        configured = int(
            (account.execution or {}).get(
                "snapshot_interval_seconds",
                settings.simulation_pnl_refresh_seconds,
            )
        )
    except (TypeError, ValueError):
        configured = settings.simulation_pnl_refresh_seconds
    return max(30, configured)


class SimulationService:
    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._run_lock = asyncio.Lock()
        self.started = False

    async def start(self) -> None:
        if self._task is not None:
            return
        self.started = True
        if not settings.simulation_enabled:
            logger.info("策略仿真运行中心：已关闭")
            return
        await self.normalize_pnl_intervals()
        await self.restore_auto_start()
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="strategy-simulation")
        logger.info(
            "策略仿真运行中心：已启动（轮询 {}s）",
            settings.simulation_poll_seconds,
        )
        if settings.simulation_signal_push_enabled:
            logger.info(
                "仿真时段信号：早盘 {} / A股收盘 {} / 期货日盘和夜盘自动（交易日过滤：{}）",
                settings.simulation_signal_morning_time,
                settings.simulation_signal_close_time,
                settings.simulation_signal_weekdays_only,
            )
            if not settings.notify_enabled:
                logger.info(
                    "仿真时段信号：推送总开关已关闭，信号将写入 {} 并在运行日志中可见",
                    settings.simulation_signal_outbox,
                )
            elif not enabled_channels():
                logger.warning(
                    "仿真时段信号：未启用任何推送渠道，信号将写入 {}",
                    settings.simulation_signal_outbox,
                )

    async def normalize_pnl_intervals(self) -> int:
        """把旧版 60 秒轮询 / 5 分钟快照迁移到当前 30 分钟默认值。"""
        changed = 0
        async with SessionFactory() as session:
            accounts = list(
                (
                    await session.execute(
                        select(SimulationAccount).where(
                            SimulationAccount.status != "superseded"
                        )
                    )
                )
                .scalars()
                .all()
            )
            for account in accounts:
                execution = dict(account.execution or {})
                updated = False
                if execution.get("pnl_interval_version") != INTERVAL_MIGRATION_VERSION:
                    execution["pnl_interval_version"] = INTERVAL_MIGRATION_VERSION
                    if (
                        execution.get("snapshot_interval_seconds")
                        == LEGACY_PNL_SNAPSHOT_SECONDS
                        and settings.simulation_pnl_refresh_seconds
                        != LEGACY_PNL_SNAPSHOT_SECONDS
                    ):
                        execution["snapshot_interval_seconds"] = (
                            settings.simulation_pnl_refresh_seconds
                        )
                    updated = True
                if (
                    execution.get("market_refresh_interval_version")
                    != INTERVAL_MIGRATION_VERSION
                ):
                    execution["market_refresh_interval_version"] = (
                        INTERVAL_MIGRATION_VERSION
                    )
                    if (
                        execution.get("poll_interval_seconds")
                        == LEGACY_MARKET_REFRESH_SECONDS
                        and settings.simulation_market_refresh_seconds
                        != LEGACY_MARKET_REFRESH_SECONDS
                    ):
                        execution["poll_interval_seconds"] = (
                            settings.simulation_market_refresh_seconds
                        )
                    updated = True
                if not updated:
                    continue
                account.execution = execution
                changed += 1
            if changed:
                await session.commit()
        if changed:
            logger.info(
                "策略仿真：已迁移 {} 个账户的执行间隔（行情 {} 秒 / 快照 {} 秒）",
                changed,
                settings.simulation_market_refresh_seconds,
                settings.simulation_pnl_refresh_seconds,
            )
        return changed

    async def stop(self) -> None:
        self.started = False
        self._stop.set()
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def restore_auto_start(self) -> int:
        """每次服务启动后恢复所有标记 auto_start 的未废弃仿真账户。"""
        now = datetime.now()
        async with SessionFactory() as session:
            rows = list(
                (
                    await session.execute(
                        select(SimulationAccount).where(
                            SimulationAccount.auto_start.is_(True),
                            SimulationAccount.status != "superseded",
                        )
                    )
                )
                .scalars()
                .all()
            )
            rows = [
                account
                for account in rows
                if not bool((account.execution or {}).get("external_scheduler"))
            ]
            for account in rows:
                account.status = "running"
                account.next_run_at = now
                account.last_error = ""
                session.add(
                    SimulationLog(
                        simulation_id=account.id,
                        level="info",
                        message="服务重启：自动恢复仿真运行",
                    )
                )
            await session.commit()
        if rows:
            logger.info("策略仿真：自动恢复 {} 个运行账户", len(rows))
        return len(rows)

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.tick()
            except Exception as exc:  # noqa: BLE001 - 后台循环必须持续存活
                logger.exception("仿真运行循环异常：{}", exc)
            try:
                await asyncio.wait_for(
                    self._stop.wait(),
                    timeout=max(1.0, float(settings.simulation_poll_seconds)),
                )
            except TimeoutError:
                continue

    async def tick(self) -> int:
        if not settings.simulation_enabled:
            return 0
        now = datetime.now()
        async with SessionFactory() as session:
            rows = list(
                (
                    await session.execute(
                        select(SimulationAccount.id, SimulationAccount.execution).where(
                            SimulationAccount.status == "running",
                            (
                                SimulationAccount.next_run_at.is_(None)
                                | (SimulationAccount.next_run_at <= now)
                            ),
                        )
                    )
                )
                .all()
            )
            ids = [
                int(account_id)
                for account_id, execution in rows
                if not bool((execution or {}).get("external_scheduler"))
            ]
        completed = 0
        with use_background_pool():
            for account_id in ids:
                try:
                    await self.run_account(account_id)
                    completed += 1
                except Exception as exc:  # noqa: BLE001 - 单个账户失败不阻塞其它账户
                    logger.warning("仿真账户 {} 执行失败：{}", account_id, exc)
            await self.refresh_pnl_due()
            try:
                await signal_notifier.push_due()
            except Exception as exc:  # noqa: BLE001 - 信号推送失败不影响仿真运行
                logger.warning("仿真时段信号推送异常：{}", exc)
        return completed

    async def refresh_pnl_due(self) -> int:
        """按全局周期刷新运行中账户的损益与权益快照。"""
        if not settings.simulation_enabled:
            return 0
        async with SessionFactory() as session:
            account_ids = list(
                (
                    await session.execute(
                        select(SimulationAccount.id).where(
                            SimulationAccount.status == "running"
                        )
                    )
                )
                .scalars()
                .all()
            )
        refreshed = 0
        for account_id in account_ids:
            try:
                async with self._run_lock, SessionFactory() as session:
                    account = await session.get(SimulationAccount, account_id)
                    if account is None or account.status != "running":
                        continue
                    changed = await simulation_engine.mark_if_due(
                        session,
                        account,
                        interval_seconds=_pnl_interval_seconds(account),
                    )
                    if not changed:
                        continue
                    session.add(
                        SimulationLog(
                            simulation_id=account.id,
                            level="info",
                            message=(
                                "定时更新损益："
                                f"权益 {account.equity:.2f}，"
                                f"浮动损益 {account.unrealized_pnl:+.2f}"
                            ),
                        )
                    )
                    await session.commit()
                    refreshed += 1
            except Exception as exc:  # noqa: BLE001 - 单个账户失败不影响其它账户
                logger.warning("仿真账户 {} 损益刷新失败：{}", account_id, exc)
        return refreshed

    async def refresh_pnl_now(self, account_id: int) -> None:
        """立即盯市并写入权益快照，供信号补发等显式操作使用。"""
        async with self._run_lock, SessionFactory() as session:
            account = await session.get(SimulationAccount, account_id)
            if account is None:
                raise SimulationError("仿真账户不存在")
            await simulation_engine.mark(session, account, force_snapshot=True)
            await session.commit()

    async def run_account(self, account_id: int, *, force: bool = False) -> None:
        async with self._run_lock, SessionFactory() as session:
            account = await session.get(SimulationAccount, account_id)
            if account is None:
                raise SimulationError("仿真账户不存在")
            if account.status != "running" and not force:
                return
            now = datetime.now()
            if not force and account.next_run_at and account.next_run_at > now:
                return
            execution_seconds = _market_refresh_seconds(account)
            try:
                # 每轮先强制拉取最新行情：清掉 TTL 缓存后再探测 / 求值。
                await simulation_engine.refresh_market_data(account)
                probe_time = await simulation_engine.probe_time(account)
                if (
                    not force
                    and probe_time
                    and probe_time == account.last_market_time
                ):
                    # 没有新 K 线时仍记录本轮盯市，供实时损益曲线使用。
                    await simulation_engine.mark_if_due(
                        session,
                        account,
                        interval_seconds=_pnl_interval_seconds(account),
                        force=True,
                    )
                    account.last_run_at = now
                    account.next_run_at = now + timedelta(
                        seconds=max(10, execution_seconds)
                    )
                    session.add(
                        SimulationLog(
                            simulation_id=account.id,
                            level="info",
                            message=(
                                "定时拉取行情：无新信号，"
                                f"已更新损益快照（权益 {account.equity:.2f}）"
                            ),
                        )
                    )
                    await session.commit()
                    return
                plan = await simulation_engine.evaluate(account)
                orders = await simulation_engine.execute(session, account, plan)
                account.last_run_at = now
                account.next_run_at = now + timedelta(
                    seconds=max(10, execution_seconds)
                )
                account.last_error = ""
                session.add(
                    SimulationLog(
                        simulation_id=account.id,
                        level="info",
                        message=f"本轮生成 {len(orders)} 个订单",
                    )
                )
                await session.commit()
            except Exception as exc:
                await session.rollback()
                account = await session.get(SimulationAccount, account_id)
                if account is None:
                    raise
                message = f"{type(exc).__name__}: {exc}"
                account.last_error = message
                account.last_run_at = now
                account.next_run_at = now + timedelta(
                    seconds=min(300, max(10, execution_seconds))
                )
                session.add(
                    SimulationLog(
                        simulation_id=account.id,
                        level="error",
                        message=message,
                    )
                )
                await session.commit()
                raise


simulation_service = SimulationService()
