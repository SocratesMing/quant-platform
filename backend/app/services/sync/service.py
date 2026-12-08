"""数据同步：服务启动即拉取一次，之后每隔 N 分钟同步全部数据。

同步内容（全部由 config.yaml 的 sync_* 控制）：
  1. 标的字典：从 akshare 拉取全部 A 股 / 美股 / 港股 / 期货并写入
     ``data/cache/symbols.parquet``，供前端搜索筛选；
  2. 历史行情：把六大市场的默认品种 K 线增量写入本地 parquet 行情库，
     回测与图表优先读本地库，保证结果可复现。

设计要点：正式模式在服务就绪前阻塞拉取最新真实行情，``sync_block_startup=false``
才退回后台同步；同一时刻只跑一次（互斥），``data_mode=sim`` 时不访问外网。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import MarketKey, Period
from app.services.market.base import use_background_pool
from app.services.market.catalog import MARKET_INFO
from app.services.market.ingest import ingest_many, resolve_history_start
from app.services.market.store import LEGACY_ADJUSTMENT, default_adjust, get_store
from app.services.market.symbols import symbol_cache
from app.services.sync import jobs
from app.services.sync.events import publish_changed_datasets

#: 调度轮询步长（秒）：每隔这么久回看一眼配置，因此设置页改完同步间隔（或把
#: 间隔从 0 打开）后最多 30 秒就会按新间隔重新排期，不必重启服务。
CONFIG_POLL_SECONDS = 30.0
#: 启动同步前的等待（秒）：先把端口让出来，再在后台拉数据。
STARTUP_DELAY_SECONDS = 2.0
SyncProgress = Callable[[int, int, str], Awaitable[None]]


@dataclass
class SyncState:
    running: bool = False
    runs: int = 0
    last_reason: str = ""
    last_started: str = ""
    last_finished: str = ""
    last_error: str = ""
    last_result: dict[str, Any] = field(default_factory=dict)


class SyncService:
    def __init__(self) -> None:
        self.state = SyncState()
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()
        self._lock = asyncio.Lock()
        self._start_lock = asyncio.Lock()
        self._job_tasks: set[asyncio.Task[None]] = set()
        self._active_job_id = ""
        #: 下一次定时同步的单调时钟时间点；None 表示当前没有排期。
        self._deadline: float | None = None
        self._startup_completed = False

    # ------------------------------------------------------------------ 生命周期
    async def start(self) -> None:
        if self._task is not None:
            return
        try:
            recovered = await jobs.recover_incomplete_jobs()
            if recovered:
                logger.warning("同步任务恢复：{} 个未完成任务已标记为中断", recovered)
        except Exception as exc:  # noqa: BLE001 - 任务状态恢复不应阻塞行情服务
            logger.warning("同步任务状态恢复失败：{}", exc)
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="data-sync")
        if settings.sync_on_startup or settings.sync_interval_minutes > 0:
            logger.info(
                "数据同步：启动即拉取={}，间隔={} 分钟",
                settings.sync_on_startup,
                settings.sync_interval_minutes,
            )
        else:
            # 仍保留后台任务：设置页里重新打开定时同步后无需重启即可生效。
            logger.info("数据同步：当前未启用（启动同步与定时同步均为关闭，可在设置页开启）")

    async def stop(self) -> None:
        self._stop.set()
        self._deadline = None
        self._startup_completed = False
        task = self._task
        self._task = None
        job_tasks = list(self._job_tasks)
        for item in [task, *job_tasks]:
            if item is not None:
                item.cancel()
        for item in [task, *job_tasks]:
            if item is None:
                continue
            try:
                await item
            except asyncio.CancelledError:
                pass
            except Exception as exc:  # noqa: BLE001
                logger.debug("停止同步任务时出现异常：{}", exc)

    # ------------------------------------------------------------------ 调度
    def interval_seconds(self) -> float:
        """当前配置的同步间隔（秒）；返回 0 表示关闭定时同步。

        调度循环每隔 ``CONFIG_POLL_SECONDS`` 重新读一次 ``settings``，所以设置页
        改完 ``sync.interval_minutes`` 后无需重启服务即可按新间隔同步。
        """
        minutes = settings.sync_interval_minutes
        return 0.0 if minutes <= 0 else max(1, minutes) * 60.0

    def _plan(self, interval: float) -> None:
        """按 ``interval`` 秒重新排期（interval <= 0 表示取消排期）并写日志。"""
        if interval <= 0:
            self._deadline = None
            logger.info("数据同步：定时同步已关闭（间隔=0），等待配置变更")
            return
        self._deadline = time.monotonic() + interval
        logger.info("数据同步：{} 分钟后进行下一次同步", round(interval / 60))

    async def _sleep_or_stop(self, timeout: float) -> bool:
        """等待 ``timeout`` 秒，返回 True 表示收到了停止信号。"""
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=timeout)
        except TimeoutError:
            return False
        return True

    async def _loop(self) -> None:
        if settings.sync_on_startup and not self._startup_completed:
            await asyncio.sleep(STARTUP_DELAY_SECONDS)  # 让服务先把端口起来
            await self.run_once("startup")
        applied: float | None = None
        while not self._stop.is_set():
            interval = self.interval_seconds()
            if interval != applied:  # 首次进入或设置页改了间隔：重新排期
                applied = interval
                self._plan(interval)
            elif interval > 0 and self._deadline is not None and time.monotonic() >= self._deadline:
                await self.run_once("schedule")
                self._plan(interval)
            # 步长取「配置轮询」与「距下次同步的剩余时间」中较小者：改配置最迟
            # 30 秒被发现，到点的那次同步也不会被轮询步长拖后。
            step = CONFIG_POLL_SECONDS
            if self._deadline is not None:
                step = min(step, max(0.0, self._deadline - time.monotonic()))
            if await self._sleep_or_stop(step):
                return  # 收到停止信号

    async def startup_sync(self) -> dict[str, Any]:
        """启动前阻塞式同步，确保服务就绪时已经拉取最新真实数据。

        ``sync_block_startup=false`` 时保留原有后台同步行为。生产默认启用阻塞，
        并校验必需的 A 股 / 期货市场至少各有一条真实行情成功入库。
        """
        if not settings.sync_on_startup:
            self._startup_completed = True
            return {"skipped": "sync_on_startup=false"}
        if settings.data_mode == "sim":
            self._startup_completed = True
            return {"skipped": "data_mode=sim"}
        if not settings.sync_block_startup:
            logger.warning("启动数据同步为后台模式，服务就绪时可能尚未加载最新行情")
            return {"skipped": "sync_block_startup=false"}

        logger.info("启动数据同步：等待最新真实行情入库（超时 {}s）", settings.startup_sync_timeout_seconds)
        try:
            summary = await asyncio.wait_for(
                self.run_once("startup"),
                timeout=max(1.0, settings.startup_sync_timeout_seconds),
            )
        except TimeoutError as exc:
            message = f"启动数据同步超时（>{settings.startup_sync_timeout_seconds:.0f}s）"
            self.state.last_error = message
            raise RuntimeError(message) from exc
        self._startup_completed = True
        if summary.get("error"):
            if settings.startup_sync_required:
                raise RuntimeError(f"启动数据同步失败：{summary['error']}")
            logger.error("启动数据同步失败，但 startup_sync_required=false：{}", summary["error"])
            return summary

        market_stats = dict(summary.get("history", {}).get("market_stats", {}))
        missing = [
            market
            for market in settings.startup_required_markets
            if int(market_stats.get(market, {}).get("ok", 0)) <= 0
            or int(market_stats.get(market, {}).get("failed", 0)) > 0
        ]
        if missing and settings.startup_sync_required:
            raise RuntimeError(f"启动数据同步未取得必需市场的完整最新真实行情：{', '.join(missing)}")
        logger.info("启动数据同步完成，服务现在才进入就绪状态")
        return summary

    # ------------------------------------------------------------------ 同步
    async def submit(self, reason: str = "manual", *, force: bool = False) -> dict[str, Any]:
        """创建后台同步任务；已有任务运行时复用当前任务。"""
        async with self._start_lock:
            if self.state.running:
                running = (
                    await jobs.get_job(self._active_job_id)
                    if self._active_job_id
                    else await jobs.get_running_job()
                )
                if running:
                    return {**running, "reused": True}
                skipped = await jobs.create_job(reason, force=force)
                await jobs.update_job(
                    str(skipped["job_id"]),
                    status="skipped",
                    stage="skipped",
                    summary={"skipped": "already-running"},
                    finished_at=datetime.now(),
                )
                return {
                    **(await jobs.get_job(str(skipped["job_id"])) or skipped),
                    "reused": False,
                }

            job = await jobs.create_job(reason, force=force)
            job_id = str(job["job_id"])
            self.state.running = True
            self._active_job_id = job_id
            task = asyncio.create_task(
                self._execute_manual_job(job_id, reason, force),
                name=f"data-sync-{job_id[:8]}",
            )
            self._job_tasks.add(task)
            task.add_done_callback(self._job_tasks.discard)
            return {**job, "reused": False}

    async def _execute_manual_job(self, job_id: str, reason: str, force: bool) -> None:
        try:
            await self.run_once(reason, force=force, job_id=job_id, preclaimed=True)
        except asyncio.CancelledError:
            await self._update_job(
                job_id,
                status="cancelled",
                stage="cancelled",
                error="服务停止，同步任务已取消",
                finished_at=datetime.now(),
            )
            raise
        except Exception as exc:  # noqa: BLE001
            await self._update_job(
                job_id,
                status="failed",
                stage="failed",
                error=f"{type(exc).__name__}: {exc}",
                finished_at=datetime.now(),
            )
            logger.exception("后台同步任务异常：{}", job_id)

    @staticmethod
    async def _update_job(job_id: str, **values: Any) -> None:
        try:
            await jobs.update_job(job_id, **values)
        except Exception as exc:  # noqa: BLE001 - 状态写失败不能中断行情同步
            logger.warning("同步任务状态写入失败 {}：{}", job_id, exc)

    async def run_once(
        self,
        reason: str = "manual",
        *,
        force: bool = False,
        job_id: str | None = None,
        preclaimed: bool = False,
    ) -> dict[str, Any]:
        if self.state.running and not preclaimed:
            return {"skipped": "already-running", **self.status()}
        async with self._lock:
            if self.state.running and not preclaimed:
                return {"skipped": "already-running", **self.status()}
            if job_id is None:
                job = await jobs.create_job(reason, force=force)
                job_id = str(job["job_id"])
                preclaimed = True
            self.state.running = True
            self._active_job_id = job_id or ""
            self.state.last_reason = reason
            self.state.last_started = datetime.now().isoformat(timespec="seconds")
            self.state.last_error = ""
            summary: dict[str, Any] = {"reason": reason, "started_at": self.state.last_started}
            started_monotonic = time.monotonic()
            await self._update_job(
                self._active_job_id,
                status="running",
                stage="symbols",
                started_at=datetime.now(),
                error=None,
            )
            try:
                if settings.data_mode == "sim":
                    summary["skipped"] = "data_mode=sim（离线演示模式不访问上游）"
                else:
                    with use_background_pool():
                        if settings.sync_refresh_symbols and (force or symbol_cache.is_stale()):
                            summary["symbols"] = await symbol_cache.refresh()
                        else:
                            summary["symbols"] = {"skipped": "still-fresh", **symbol_cache.stats()}

                        if settings.sync_ingest_history:
                            async def progress(completed: int, total: int, stage: str) -> None:
                                await self._update_job(
                                    self._active_job_id,
                                    stage=stage,
                                    completed=completed,
                                    total=total,
                                )

                            summary["history"] = await self._sync_history(progress=progress)
                    changed = publish_changed_datasets(
                        self._active_job_id,
                        list((summary.get("history") or {}).get("results") or []),
                    )
                    summary["changed_datasets"] = len(changed)
                self.state.last_result = summary
            except Exception as exc:  # noqa: BLE001
                self.state.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("数据同步失败")
                summary["error"] = self.state.last_error
            finally:
                status = self._job_status(summary)
                duration_ms = round((time.monotonic() - started_monotonic) * 1000, 2)
                history = dict(summary.get("history") or {})
                symbols = dict(summary.get("symbols") or {})
                symbol_status = symbols.get("market_status") or {}
                symbol_failed = sum(
                    1
                    for value in symbol_status.values()
                    if isinstance(value, dict) and value.get("state") == "failed"
                )
                failed = int(history.get("failed") or 0) + symbol_failed
                total = int(history.get("series") or 0) + len(symbol_status)
                await self._update_job(
                    self._active_job_id,
                    status=status,
                    stage="finished" if status != "skipped" else "skipped",
                    completed=total,
                    total=total,
                    failed=failed,
                    summary=summary,
                    error=summary.get("error") or None,
                    finished_at=datetime.now(),
                    duration_ms=duration_ms,
                )
                self.state.running = False
                self._active_job_id = ""
                self.state.runs += 1
                self.state.last_finished = datetime.now().isoformat(timespec="seconds")
                logger.info("数据同步完成（{}）：{}", reason, self.status())
            return summary

    @staticmethod
    def _job_status(summary: dict[str, Any]) -> str:
        if summary.get("error"):
            return "failed"
        if summary.get("skipped"):
            return "skipped"
        history = dict(summary.get("history") or {})
        symbols = dict(summary.get("symbols") or {})
        symbol_failed = any(
            value.get("state") == "failed"
            for value in (symbols.get("market_status") or {}).values()
            if isinstance(value, dict)
        )
        return "partial" if int(history.get("failed") or 0) > 0 or symbol_failed else "success"

    async def _sync_history(self, *, progress: SyncProgress | None = None) -> dict[str, Any]:
        markets: list[MarketKey] = []
        for item in settings.sync_markets:
            try:
                markets.append(MarketKey(item))
            except ValueError:
                logger.warning("跳过未知市场：{}", item)

        plans: list[tuple[MarketKey, str, list[str]]] = []
        for market in markets:
            info = MARKET_INFO.get(market)
            defaults = list(info.default_symbols) if info else []
            if market is MarketKey.A_SHARE:
                # 仿真账户常用的 ETF / 指数不在标的目录里，靠 extra 清单补齐本地历史，
                # 否则每次 K 线缓存过期都要回源，一次要好几秒。
                defaults.extend(
                    str(item).strip()
                    for item in settings.sync_extra_symbols
                    if str(item).strip()
                )
            canonical_adjust = default_adjust(market)
            targets: dict[str, list[str]] = {canonical_adjust: list(defaults)}

            # 默认品种始终按市场标准复权口径刷新；用户下载的其它口径只在
            # 过期时补拉，避免研究候选池扩大后每次重复请求上百个上游接口。
            if settings.store_enabled:
                for item in get_store().info():
                    if item.market != market.value or item.period != Period.D1.value:
                        continue
                    if item.adjust == LEGACY_ADJUSTMENT:
                        continue
                    # 研究项目自建的换月复权主连（source 以 research: 开头）由研究脚本维护；
                    # 上游原始主连含换月跳空，不能用它覆盖，否则信号会与研究端偏离。
                    if str(getattr(item, "source", "") or "").startswith("research:"):
                        continue
                    if get_store().is_fresh(item.market, item.symbol, item.period, item.adjust):
                        continue
                    targets.setdefault(item.adjust, []).append(item.symbol)

            merged_targets = {
                adjust: list(dict.fromkeys(symbols))
                for adjust, symbols in targets.items()
                if symbols
            }
            if not merged_targets:
                continue
            plans.extend(
                (market, adjust, symbols) for adjust, symbols in merged_targets.items()
            )

        total = sum(len(symbols) for _, _, symbols in plans)
        if progress is not None:
            await progress(0, total, "history")

        results: list[dict[str, Any]] = []
        market_stats: dict[str, dict[str, int]] = {}
        completed = 0
        for market, adjust, symbols in plans:
            outcome = await ingest_many(
                market,
                symbols,
                Period.D1,
                bars=settings.sync_bars,
                start=resolve_history_start(settings.history_start_date, Period.D1),
                adjust=adjust,
                concurrency=settings.sync_concurrency,
                incremental=True,
                full_refresh_days=settings.sync_full_refresh_days,
            )
            rows = [item.to_dict() for item in outcome]
            results.extend(rows)
            stats = market_stats.setdefault(market.value, {"ok": 0, "failed": 0})
            stats["ok"] += sum(1 for item in rows if item["ok"])
            stats["failed"] += sum(1 for item in rows if not item["ok"])
            completed += len(rows)
            if progress is not None:
                await progress(completed, total, "history")
        return {
            "series": len(results),
            "ok": sum(1 for item in results if item["ok"]),
            "failed": sum(1 for item in results if not item["ok"]),
            "markets": [market.value for market in markets],
            "market_stats": market_stats,
            "results": results,
        }

    # ------------------------------------------------------------------ 状态
    def status(self) -> dict[str, Any]:
        payload = asdict(self.state)
        payload.update(
            {
                "enabled": settings.sync_on_startup or settings.sync_interval_minutes > 0,
                "interval_minutes": settings.sync_interval_minutes,
                "on_startup": settings.sync_on_startup,
                "markets": settings.sync_markets,
                "data_mode": settings.data_mode,
                "startup_completed": self._startup_completed,
                "startup_blocking": settings.sync_block_startup,
                "startup_required_markets": settings.startup_required_markets,
                "next_run_at": self._next_run_at(),
                "active_job_id": self._active_job_id,
            }
        )
        return payload

    def _next_run_at(self) -> str:
        """下一次定时同步的墙钟时间（由调度器实际排期换算，未排期时为空串）。"""
        if self._deadline is None:
            return ""
        remaining = max(0.0, self._deadline - time.monotonic())
        return (datetime.now() + timedelta(seconds=remaining)).isoformat(timespec="seconds")


sync_service = SyncService()
