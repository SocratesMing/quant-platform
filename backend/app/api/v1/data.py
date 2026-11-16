"""数据管理接口：本地行情库、数据源状态、历史数据入库。"""

from __future__ import annotations

from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.api.deps import db_session  # noqa: F401 - 保持与其他路由一致的依赖导入
from app.core.config import settings
from app.schemas.market import MarketKey, Period
from app.services.market.catalog import MARKET_INFO
from app.services.market.ingest import (
    IngestResult,
    ingest_default_universe,
    ingest_many,
    resolve_history_start,
)
from app.services.market.providers import provider_status
from app.services.market.registry import adapter_detail
from app.services.market.store import default_adjust, get_store
from app.services.sync.events import publish_changed_datasets

router = APIRouter(prefix="/data", tags=["数据管理"])


class IngestRequest(BaseModel):
    market: MarketKey | None = Field(default=None, description="留空并设置 all_markets=true 时下载全部市场")
    symbols: list[str] = Field(default_factory=list, description="留空则使用该市场的默认品种")
    period: Period = Period.D1
    bars: int = Field(default=2000, ge=60, le=20000)
    start: str | None = None
    end: str | None = None
    #: 留空时按市场选择：股票前复权，期货 / 贵金属 / 外汇不复权。
    adjust: str | None = Field(default=None, pattern="^(none|qfq|hfq)$")
    all_markets: bool = False


def _ingest_response(results: list[IngestResult]) -> dict[str, object]:
    rows = [item.to_dict() for item in results]
    changed = publish_changed_datasets(
        f"data-ingest-{uuid4().hex[:12]}",
        rows,
    )
    return {
        "requested": len(rows),
        "succeeded": sum(1 for item in rows if item["ok"]),
        "failed": sum(1 for item in rows if not item["ok"]),
        "changed_datasets": len(changed),
        "results": rows,
        "stats": get_store().stats(),
    }


@router.get("/store", summary="本地行情库概览")
async def store_overview() -> dict[str, object]:
    store = get_store()
    stats = store.stats()
    items = store.info()
    return {
        "enabled": settings.store_enabled,
        "write_through": settings.store_write_through,
        "stats": stats,
        "series": [
            {
                "market": item.market,
                "symbol": item.symbol,
                "period": item.period,
                "adjust": item.adjust,
                "rows": item.rows,
                "start": item.start,
                "end": item.end,
                "source": item.source,
                "updated_at": item.updated_at,
                "validated_at": item.validated_at,
                "size_bytes": item.size_bytes,
            }
            for item in items
        ],
    }


@router.post("/store/ingest", summary="下载历史数据并入库")
async def ingest_history(payload: IngestRequest) -> dict[str, object]:
    if not settings.store_enabled:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="本地行情库已关闭（QUANT_STORE_ENABLED=false）")
    if settings.data_mode == "sim":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="sim 模式（离线演示）不支持入库，请把 QUANT_DATA_MODE 设为 auto 或 live",
        )

    effective_start = resolve_history_start(
        payload.start or settings.history_start_date,
        payload.period,
    )
    if payload.all_markets:
        results = await ingest_default_universe(
            payload.period,
            bars=payload.bars,
            start=effective_start,
            end=payload.end,
            adjust=payload.adjust,
            concurrency=settings.sync_concurrency,
        )
        return _ingest_response(results)

    if payload.market is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请指定 market 或 all_markets=true")
    symbols = payload.symbols or MARKET_INFO[payload.market].default_symbols
    if not symbols:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="没有可下载的品种")
    results = await ingest_many(
        payload.market,
        symbols[:50],
        payload.period,
        bars=payload.bars,
        start=effective_start,
        end=payload.end,
        adjust=payload.adjust or default_adjust(payload.market),
    )
    return _ingest_response(results)


@router.delete("/store", summary="清空本地行情库")
async def clear_store(
    market: MarketKey | None = Query(None),
    symbol: str | None = Query(None),
    adjust: str | None = Query(None, pattern="^(none|qfq|hfq)$"),
) -> dict[str, object]:
    removed = get_store().clear(market, symbol, adjust)
    return {"removed": removed, "stats": get_store().stats()}


@router.get("/providers", summary="数据源配置状态与链路组成")
async def providers() -> dict[str, object]:
    return {
        "data_mode": settings.data_mode,
        "store_enabled": settings.store_enabled,
        "history_start_date": settings.history_start_date,
        "providers": provider_status(),
        "markets": adapter_detail(),
    }
