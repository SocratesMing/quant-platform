"""应用入口：uv run uvicorn app.main:app --reload"""

from __future__ import annotations

import time
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import api_router
from app.core.config import settings
from app.core.logging import logger, setup_logging
from app.db.session import init_db
from app.services.appconfig import app_config
from app.services.backtest.engine import NautilusEngine
from app.services.backtest.jobs import backtest_jobs
from app.services.market.base import bypass_proxy_for_market_sources
from app.services.market.prewarm import prewarm_service
from app.services.market.quote_hub import quote_hub
from app.services.market.registry import available_adapters
from app.services.simulation import simulation_service
from app.services.strategy.startup import sync_strategy_workspaces
from app.services.sync import sync_service


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    setup_logging()
    # 必须早于任何取数：本机代理会让东财 502、新浪 / 同花顺超时
    bypass_proxy_for_market_sources()
    logger.info("启动 {} v{}（数据模式：{}）", settings.app_name, settings.app_version, settings.data_mode)
    await init_db()
    try:
        from importlib.metadata import version as _pkg_version  # noqa: PLC0415

        logger.info("内置 Agent 框架：deepagents {}", _pkg_version("deepagents"))
    except Exception:  # noqa: BLE001
        logger.info("内置 Agent 框架：deepagents（未安装元数据）")
    logger.info(
        "本地配置：{}（密钥来源：{}），大模型：{}",
        settings.settings_file,
        app_config.box.key_source,
        "已配置" if app_config.is_llm_configured() else "未配置",
    )
    logger.info("行情适配器：{}", available_adapters())
    if NautilusEngine.is_available():
        logger.info("回测引擎：NautilusTrader 可用，engine=nautilus 走事件驱动内核")
    else:
        logger.warning(
            "回测引擎：NautilusTrader 未安装，engine=nautilus 的请求会自动回退到 domestic 国内规则引擎"
            "（安装：uv sync --extra nautilus，详见 docs/framework-selection.md）"
        )
    logger.info("默认回测引擎：{}（正式回测禁用模拟行情={}）", settings.backtest_engine, settings.backtest_require_real_data)
    # 先拉取最新真实行情，完成后再开放就绪状态并启动预热 / 定时同步。
    if settings.embedded_background_workers:
        await sync_service.startup_sync()
    await prewarm_service.start()
    if settings.embedded_background_workers:
        await sync_service.start()
    else:
        logger.info("后台调度模式：external（定时同步与仿真调度交由 python -m app.worker 承载）")
    await sync_strategy_workspaces()
    if settings.backtest_embedded_worker and settings.embedded_background_workers:
        await backtest_jobs.start()
    if settings.embedded_background_workers:
        await simulation_service.start()
    yield
    if settings.embedded_background_workers:
        await simulation_service.stop()
    if settings.backtest_embedded_worker and settings.embedded_background_workers:
        await backtest_jobs.stop()
    if settings.embedded_background_workers:
        await sync_service.stop()
    await prewarm_service.stop()
    await quote_hub.stop()
    logger.info("服务已停止")


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description=(
        "多市场量化研究平台：行情中心 · 因子研究 · 策略面板 · 策略管理 · 回测 · 仿真运行中心"
    ),
    lifespan=lifespan,
    docs_url="/docs",
    openapi_url="/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def add_process_time(request: Request, call_next):  # type: ignore[no-untyped-def]
    started = time.perf_counter()
    response = await call_next(request)
    elapsed = (time.perf_counter() - started) * 1000
    response.headers["X-Process-Time-Ms"] = f"{elapsed:.2f}"
    if elapsed > 1500:
        logger.warning("慢请求 {} {} {:.0f}ms", request.method, request.url.path, elapsed)
    return response


@app.get("/", include_in_schema=False)
async def root() -> dict[str, str]:
    return {
        "name": settings.app_name,
        "version": settings.app_version,
        "docs": "/docs",
        "api": settings.api_prefix,
    }


@app.get("/healthz", include_in_schema=False)
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


app.include_router(api_router, prefix=settings.api_prefix)
