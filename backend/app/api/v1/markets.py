"""行情中心接口。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.api.deps import get_market_service, http_error
from app.schemas.market import (
    BondYieldHistory,
    BondYieldOverview,
    FuturesCatalog,
    KlineResponse,
    MarketInfo,
    MarketKey,
    OrderBookResponse,
    Period,
    QuoteSnapshot,
    SymbolInfo,
)
from app.services.market.bond_yields import bond_yield_service
from app.services.market.futures_catalog import build_futures_catalog
from app.services.market.sentiment import market_sentiment
from app.services.market.service import MarketService, normalize_symbols
from app.services.market.synthetic import catalog_symbols

router = APIRouter(prefix="/markets", tags=["行情中心"])


@router.get("", response_model=list[MarketInfo], summary="市场列表与元数据")
async def list_markets(service: MarketService = Depends(get_market_service)) -> list[MarketInfo]:
    return service.list_markets()


@router.get("/search", response_model=list[SymbolInfo], summary="跨市场品种搜索")
async def search_symbols(
    keyword: str = Query("", description="代码 / 名称 / 行业关键词"),
    market: MarketKey | None = Query(None, description="限定市场，缺省为全部市场"),
    # 上限放宽到 1000：输入「600」时要能一次列出全部 600 开头的股票
    limit: int = Query(20, ge=1, le=1000),
    service: MarketService = Depends(get_market_service),
) -> list[SymbolInfo]:
    try:
        return await service.search(keyword, market, limit)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc


@router.get(
    "/futures/catalog",
    response_model=FuturesCatalog,
    summary="期货交易所 / 分类 / 品种目录",
)
async def futures_catalog(
    service: MarketService = Depends(get_market_service),
) -> FuturesCatalog:
    try:
        items = await service.search("", MarketKey.FUTURES, 1000)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
    return build_futures_catalog(items)


@router.get(
    "/bonds/yields",
    response_model=BondYieldOverview,
    summary="中国与美国国债收益率曲线",
)
async def bond_yields() -> BondYieldOverview:
    try:
        return await bond_yield_service.overview()
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc


@router.get(
    "/bonds/yields/{region}/{tenor}/history",
    response_model=BondYieldHistory,
    summary="单期限国债收益率日K",
)
async def bond_yield_history(
    region: str,
    tenor: int,
    limit: int = Query(1000, ge=30, le=1000),
) -> BondYieldHistory:
    if region not in {"cn", "us"}:
        raise HTTPException(status_code=404, detail="不支持的国债市场")
    if tenor not in {1, 2, 3, 5, 7, 10, 20, 30}:
        raise HTTPException(status_code=404, detail="不支持的国债期限")
    try:
        return await bond_yield_service.history(region, tenor, limit)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc


@router.get("/{market}/symbols", response_model=list[SymbolInfo], summary="市场品种列表")
async def list_symbols(
    market: MarketKey,
    keyword: str = Query(""),
    limit: int = Query(50, ge=1, le=1000),
    service: MarketService = Depends(get_market_service),
) -> list[SymbolInfo]:
    try:
        results = await service.search(keyword, market, limit)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
    return results or catalog_symbols(market)[:limit]


@router.get("/{market}/kline", response_model=KlineResponse, summary="K 线数据")
async def get_kline(
    market: MarketKey,
    symbol: str = Query(..., description="品种代码"),
    period: Period = Query(Period.D1),
    limit: int = Query(500, ge=10, le=5000),
    start: str | None = Query(None, description="YYYY-MM-DD"),
    end: str | None = Query(None, description="YYYY-MM-DD"),
    adjust: str = Query("none", pattern="^(none|qfq|hfq)$"),
    service: MarketService = Depends(get_market_service),
) -> KlineResponse:
    try:
        return await service.kline(market, symbol, period, limit, start, end, adjust)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc


@router.get("/{market}/quote", response_model=QuoteSnapshot, summary="实时快照")
async def get_quote(
    market: MarketKey,
    symbol: str = Query(...),
    service: MarketService = Depends(get_market_service),
) -> QuoteSnapshot:
    try:
        return await service.quote(market, symbol)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc


@router.get("/{market}/quotes", response_model=list[QuoteSnapshot], summary="批量实时快照")
async def get_quotes(
    market: MarketKey,
    symbols: list[str] = Query(..., description="支持 symbols=a,b 或 symbols=a&symbols=b"),
    service: MarketService = Depends(get_market_service),
) -> list[QuoteSnapshot]:
    codes = normalize_symbols(symbols)
    if not codes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="symbols 不能为空")
    return await service.quotes(market, codes[:50])


@router.get("/{market}/orderbook", response_model=OrderBookResponse, summary="盘口五档")
async def get_orderbook(
    market: MarketKey,
    symbol: str = Query(...),
    depth: int = Query(5, ge=1, le=10),
    service: MarketService = Depends(get_market_service),
) -> OrderBookResponse:
    try:
        return await service.orderbook(market, symbol, depth)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc


@router.get("/{market}/snapshot", summary="市场概览（用于首页卡片）")
async def market_snapshot(
    market: MarketKey,
    limit: int = Query(5, ge=1, le=20),
    service: MarketService = Depends(get_market_service),
) -> dict[str, object]:
    """一次性返回该市场默认品种的快照，统一经由 MarketService 批量取数。"""
    return await service.snapshot(market, limit=limit)


@router.get("/{market}/sentiment", summary="市场情绪与资金概览（行情中心）")
async def get_market_sentiment(
    market: MarketKey,
    limit: int = Query(10, ge=3, le=50, description="领涨 / 领跌 / 成交额榜的条数"),
) -> dict[str, object]:
    """涨跌家数、涨跌分布、平均涨跌幅、成交额、主力资金与榜单。

    A 股复用「A 股市场全景」的交易所口径统计（全市场涨跌家数 / 成交额 / 主力资金 /
    板块资金）；美股、港股用 akshare 全市场快照；期货 / 贵金属 / 外汇改用本地字典
    采样，响应里的 `scope` 会如实标注 `market` / `sample` / `unavailable`。
    """
    try:
        return await market_sentiment(market, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
