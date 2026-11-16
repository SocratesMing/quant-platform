"""标的字典接口：本地缓存的统计、搜索与刷新。"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.schemas.market import MarketKey, SymbolInfo
from app.services.market.symbols import symbol_cache

router = APIRouter(prefix="/symbols", tags=["标的字典"])


@router.get("/stats", summary="本地标的缓存概览")
async def stats() -> dict[str, object]:
    return symbol_cache.stats()


@router.get("/search", response_model=list[SymbolInfo], summary="本地标的搜索（支持部分匹配）")
async def search(
    keyword: str = "",
    market: MarketKey | None = None,
    limit: int = Query(30, ge=1, le=1000),
) -> list[SymbolInfo]:
    return symbol_cache.search(keyword, market, limit)


@router.post("/refresh", summary="立即刷新标的字典并落盘")
async def refresh(markets: list[MarketKey] | None = None) -> dict[str, object]:
    return await symbol_cache.refresh(markets)
