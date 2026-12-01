"""系统状态与元数据接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_market_service
from app.core.cache import cache
from app.core.config import settings
from app.schemas.market import MarketKey
from app.services.backtest.engine import NautilusEngine, get_engine
from app.services.market.akshare_source import health_report
from app.services.market.base import pool_stats
from app.services.market.providers import provider_label, provider_status
from app.services.market.quote_hub import quote_hub
from app.services.market.registry import adapter_detail, available_adapters
from app.services.market.service import MarketService
from app.services.market.store import get_store
from app.services.sync import sync_service

router = APIRouter(prefix="/system", tags=["系统"])


@router.get("/health", summary="健康检查")
async def health() -> dict[str, object]:
    return {
        "status": "ok",
        "version": settings.app_version,
        "data_mode": settings.data_mode,
        "startup_sync_completed": sync_service.status().get("startup_completed", False),
    }


@router.get("/info", summary="平台能力概览")
async def info(service: MarketService = Depends(get_market_service)) -> dict[str, object]:
    engine, _ = get_engine(settings.backtest_engine)
    primary_source = str(getattr(settings, "market_data_source", "auto") or "auto")
    return {
        "app": settings.app_name,
        "version": settings.app_version,
        "data_mode": settings.data_mode,
        "primary_data_source": primary_source,
        "primary_data_source_label": provider_label(primary_source),
        "data_source_fallback": bool(getattr(settings, "market_data_fallback", True)),
        "adapters": available_adapters(),
        "markets": [info.key.value for info in service.list_markets()],
        "engines": {
            "portfolio": {
                "available": True,
                "description": "A股多标的轮动组合引擎：目标权重、止盈止损、移动止损与空仓",
            },
            "domestic": {
                "available": True,
                "description": "A 股/期货国内规则事件引擎：保证金、乘数、T+1、涨跌停与印花税",
            },
            "fast": {"available": True, "description": "向量化快速回测，用于即时预览与扫参"},
            "nautilus": {
                "available": NautilusEngine.is_available(),
                "description": "NautilusTrader 事件驱动引擎，回测与实盘同源",
            },
        },
        "defaults": {
            "initial_capital": settings.default_initial_capital,
            "commission_rate": settings.default_commission_rate,
            "slippage_bps": settings.default_slippage_bps,
            "risk_free_rate": settings.risk_free_rate,
        },
        "cache": cache.stats(),
        "sync": sync_service.status(),
        "backtest_require_real_data": settings.backtest_require_real_data,
        "active_engine": engine.name,
    }


@router.post("/cache/clear", summary="清空行情缓存")
async def clear_cache(prefix: str | None = None) -> dict[str, object]:
    removed = cache.invalidate(prefix)
    return {"removed": removed, "stats": cache.stats()}


@router.get("/diagnostics", summary="运行期诊断与资源状态")
async def diagnostics() -> dict[str, object]:
    """实时返回线程池隔离状态、数据源熔断健康表、缓存、WS Hub 与存储统计。"""
    return {
        "version": settings.app_version,
        "data_mode": settings.data_mode,
        "embedded_background_workers": settings.embedded_background_workers,
        "executors": pool_stats(),
        "cache": cache.stats(),
        "quote_hub": quote_hub.stats(),
        "store": get_store().stats(),
        "sync": sync_service.status(),
        "sources": health_report(),
    }


@router.get("/markets/{market}/status", summary="单市场数据源状态")
async def market_status(market: MarketKey) -> dict[str, object]:
    from app.services.market.registry import get_adapter  # noqa: PLC0415

    adapter = get_adapter(market)
    degraded = bool(getattr(adapter, "degraded", False))
    chain = next((item for item in adapter_detail() if item["market"] == market.value), {})
    return {
        "market": market.value,
        "adapter": adapter.name,
        "degraded": degraded,
        "status": "degraded" if degraded else "healthy",
        "last_error": str(getattr(adapter, "last_error", "")),
        "chains": chain.get("chains", {}),
        "providers": [item for item in provider_status() if market.value in item["markets"]],
        "store": get_store().stats(),
        "sources": health_report(),
    }
