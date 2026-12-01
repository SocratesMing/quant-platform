"""启动预热：把首屏要用的行情快照先算好，别让第一个用户请求去等取数。

行情中心的「A 股全景」与「各市场情绪」都是十几秒级别的 akshare 取数，第一份
数据的计算无法避免；把它放到后台预热，用户打开页面时命中的就是缓存。再配合
缓存的 stale-while-revalidate，之后即使缓存过期，也是「先看到旧值、后台再刷新」，
页面上不会出现长时间转圈。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import MarketKey
from app.services.market.ashare import snapshot
from app.services.market.base import prime_market_pool, use_background_pool
from app.services.market.index_cons import index_constituents
from app.services.market.persist import seed_cache
from app.services.market.sentiment import market_sentiment

#: 与前端「A 股行情中心」实际请求的参数保持一致，命中同一份缓存
OVERVIEW_LIMIT_UP = 80
OVERVIEW_SECTOR_LIMIT = 40
SENTIMENT_LIMIT = 10
#: 首页指数卡片里的科创50，成分股与权重（含区间涨跌幅）约 3 秒
WARM_INDEX_CODES: tuple[str, ...] = ("000688",)


async def prewarm_once() -> dict[str, Any]:
    """预热 A 股全景与六大市场情绪，返回每个目标的耗时（秒）。"""
    started = time.perf_counter()
    await prime_market_pool()
    marks: dict[str, float] = {}

    async def warm(name: str, factory: Callable[[], Awaitable[Any]]) -> None:
        begin = time.perf_counter()
        try:
            with use_background_pool():
                await factory()
        except Exception as exc:  # noqa: BLE001 - 预热失败不影响服务可用
            logger.warning("预热 {} 失败：{}", name, exc)
        marks[name] = round(time.perf_counter() - begin, 2)

    # A 股全景最重，先热它；A 股情绪面板复用同一份缓存，几乎瞬间完成
    await warm(
        "ashare.overview",
        lambda: snapshot(limit_up_limit=OVERVIEW_LIMIT_UP, sector_limit=OVERVIEW_SECTOR_LIMIT),
    )
    await warm("sentiment.a_share", lambda: market_sentiment(MarketKey.A_SHARE, limit=SENTIMENT_LIMIT))

    for name in settings.sync_markets:
        try:
            market = MarketKey(name)
        except ValueError:
            continue
        if market is MarketKey.A_SHARE:
            continue
        await warm(
            f"sentiment.{market.value}",
            lambda market=market: market_sentiment(market, limit=SENTIMENT_LIMIT),
        )

    # 详情页数据：科创50 成分股权重（约 3 秒），放在最后预热
    for code in WARM_INDEX_CODES:
        await warm(f"ashare.index_cons.{code}", lambda code=code: index_constituents(code))

    total = round(time.perf_counter() - started, 2)
    logger.info("行情缓存预热完成（{:.1f}s）：{}", total, marks)
    return {"seconds": total, "steps": marks}


class PrewarmService:
    """预热任务的生命周期管理（启动即跑一次，失败只记日志）。"""

    def __init__(self) -> None:
        self._task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        if settings.data_mode != "sim":
            # 先把上次落盘的快照塞回缓存：即使预热还没跑完，首个请求也能立刻拿到数据
            try:
                seed_cache()
            except Exception as exc:  # noqa: BLE001
                logger.debug("载入本地行情快照失败：{}", exc)
        if not settings.prewarm_on_startup:
            logger.info("行情缓存预热：未启用")
            return
        if settings.data_mode == "sim":
            logger.info("行情缓存预热：data_mode=sim，跳过")
            return
        if self._task is not None:
            return
        self._task = asyncio.create_task(self._run(), name="market-prewarm")
        logger.info("行情缓存预热：已排入后台（延后 {}s）", settings.prewarm_delay_seconds)

    async def _run(self) -> None:
        try:
            await asyncio.sleep(max(0.0, settings.prewarm_delay_seconds))
            await prewarm_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("行情缓存预热失败：{}", exc)

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception as exc:  # noqa: BLE001
            logger.debug("停止预热任务时出现异常：{}", exc)


prewarm_service = PrewarmService()
