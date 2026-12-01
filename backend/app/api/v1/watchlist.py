"""自选模块接口：按市场分类维护自选品种并批量取价。"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session, get_market_service
from app.core.logging import logger
from app.db.models import WatchItem
from app.schemas.market import MarketKey
from app.schemas.watchlist import WatchGroup, WatchItemCreate, WatchItemRead, WatchQuote
from app.services.market.catalog import MARKET_INFO
from app.services.market.service import MarketService

router = APIRouter(prefix="/watchlist", tags=["自选"])

#: 自选页的固定分类顺序（A 股 / 期货 / 贵金属 / 美股 / 港股 / 外汇）
GROUP_ORDER: tuple[MarketKey, ...] = (
    MarketKey.A_SHARE,
    MarketKey.FUTURES,
    MarketKey.METALS,
    MarketKey.US_STOCK,
    MarketKey.HK_STOCK,
    MarketKey.FOREX,
)


async def _rows(session: AsyncSession) -> list[WatchItem]:
    stmt = select(WatchItem).order_by(WatchItem.sort_order, WatchItem.id)
    return list((await session.execute(stmt)).scalars().all())


@router.get("", response_model=list[WatchGroup], summary="自选列表（按市场分组）")
async def list_watchlist(session: AsyncSession = Depends(db_session)) -> list[WatchGroup]:
    rows = await _rows(session)
    grouped: dict[str, list[WatchItemRead]] = {}
    for row in rows:
        grouped.setdefault(row.market, []).append(WatchItemRead.model_validate(row))
    return [
        WatchGroup(
            market=market,
            label=MARKET_INFO[market].name,
            items=grouped.get(market.value, []),
        )
        for market in GROUP_ORDER
    ]


@router.get("/quotes", response_model=list[WatchQuote], summary="自选行情（批量）")
async def watch_quotes(
    session: AsyncSession = Depends(db_session),
    service: MarketService = Depends(get_market_service),
) -> list[WatchQuote]:
    rows = await _rows(session)
    if not rows:
        return []

    by_market: dict[MarketKey, list[str]] = {}
    valid_rows: list[tuple[MarketKey, WatchItem]] = []
    for row in rows:
        try:
            market = MarketKey(row.market)
        except ValueError:
            continue
        valid_rows.append((market, row))
        by_market.setdefault(market, []).append(row.symbol)

    market_keys = list(by_market.keys())
    batches = await asyncio.gather(
        *(service.quotes(market, by_market[market]) for market in market_keys),
        return_exceptions=True,
    )
    snapshot_map: dict[tuple[MarketKey, str], object] = {}
    for market, outcome in zip(market_keys, batches, strict=True):
        if isinstance(outcome, BaseException):
            logger.warning("自选市场批量行情失败 {}：{}", market.value, outcome)
            continue
        for snapshot in outcome:
            snapshot_map[(market, snapshot.symbol.upper())] = snapshot

    quotes: list[WatchQuote] = []
    for market, row in valid_rows:
        snapshot = snapshot_map.get((market, row.symbol.upper()))
        if snapshot is None or getattr(snapshot, "status", "") == "error":
            quotes.append(
                WatchQuote(
                    market=market,
                    symbol=row.symbol,
                    name=row.name,
                    status="error",
                )
            )
            continue
        quotes.append(
            WatchQuote(
                market=market,
                symbol=row.symbol,
                name=snapshot.name or row.name,
                price=snapshot.price,
                prev_close=snapshot.prev_close,
                change=snapshot.change,
                change_pct=snapshot.change_pct,
                volume=snapshot.volume,
                amount=snapshot.amount,
                currency=snapshot.currency,
                timestamp=snapshot.timestamp,
                source=snapshot.source,
                status=snapshot.status or "ok",
            )
        )
    return quotes


@router.post("", response_model=WatchItemRead, status_code=status.HTTP_201_CREATED, summary="加入自选")
async def add_watch(
    payload: WatchItemCreate, session: AsyncSession = Depends(db_session)
) -> WatchItemRead:
    symbol = payload.symbol.strip().upper()
    existing = (
        await session.execute(
            select(WatchItem).where(
                WatchItem.market == payload.market.value, WatchItem.symbol == symbol
            )
        )
    ).scalars().first()
    if existing is not None:
        return WatchItemRead.model_validate(existing)

    max_order = (
        await session.execute(
            select(WatchItem.sort_order).where(WatchItem.market == payload.market.value)
        )
    ).scalars().all()
    row = WatchItem(
        market=payload.market.value,
        symbol=symbol,
        name=payload.name.strip(),
        note=payload.note.strip(),
        sort_order=(max(max_order) + 1) if max_order else 0,
    )
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return WatchItemRead.model_validate(row)


@router.delete(
    "/{market}/{symbol}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="移出自选",
)
async def remove_watch(
    market: MarketKey, symbol: str, session: AsyncSession = Depends(db_session)
) -> None:
    row = (
        await session.execute(
            select(WatchItem).where(
                WatchItem.market == market.value, WatchItem.symbol == symbol.strip().upper()
            )
        )
    ).scalars().first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="自选品种不存在")
    await session.delete(row)
    await session.commit()
