"""独立后台 worker：``python -m app.worker``。

默认消费回测队列；当 Web 进程设置 ``QUANT_EMBEDDED_BACKGROUND_WORKERS=false``
（或 worker 显式设置 ``QUANT_WORKER_RUN_ALL=true``）时，同时承载定时行情同步与
策略仿真调度，与前台 HTTP/WS 进程完全隔离。
"""

from __future__ import annotations

import asyncio
import os
import signal

from app.core.config import settings
from app.core.logging import logger, setup_logging
from app.db.session import engine, init_db
from app.services.backtest.jobs import backtest_jobs
from app.services.market.base import bypass_proxy_for_market_sources
from app.services.simulation import simulation_service
from app.services.sync import sync_service


async def run() -> None:
    setup_logging()
    bypass_proxy_for_market_sources()
    await init_db()
    run_all = (
        os.environ.get("QUANT_WORKER_RUN_ALL", "").strip().lower() in {"1", "true", "yes"}
        or not settings.embedded_background_workers
    )
    await backtest_jobs.start()
    if run_all:
        await sync_service.start()
        await simulation_service.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
    except NotImplementedError:
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))

    logger.info(
        "独立后台 worker 已启动（模式={}，回测并发={}，数据库={}）",
        "full(backtest+sync+simulation)" if run_all else "backtest-only",
        settings.backtest_max_concurrency,
        settings.database_url,
    )
    try:
        await stop.wait()
    finally:
        if run_all:
            await simulation_service.stop()
            await sync_service.stop()
        await backtest_jobs.stop()
        await engine.dispose()
        logger.info("独立后台 worker 已停止")


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
