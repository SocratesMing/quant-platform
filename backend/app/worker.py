"""独立回测 worker：``python -m app.worker``。"""

from __future__ import annotations

import asyncio
import signal

from app.core.config import settings
from app.core.logging import logger, setup_logging
from app.db.session import engine, init_db
from app.services.backtest.jobs import backtest_jobs


async def run() -> None:
    setup_logging()
    await init_db()
    await backtest_jobs.start()
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
    except NotImplementedError:
        for sig in (signal.SIGINT, signal.SIGTERM):
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(stop.set))

    logger.info(
        "独立回测 worker 已启动（并发={}，数据库={}）",
        settings.backtest_max_concurrency,
        settings.database_url,
    )
    try:
        await stop.wait()
    finally:
        await backtest_jobs.stop()
        await engine.dispose()
        logger.info("独立回测 worker 已停止")


def main() -> None:
    asyncio.run(run())


if __name__ == "__main__":
    main()
