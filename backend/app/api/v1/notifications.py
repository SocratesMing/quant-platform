"""Authenticated signal publication API."""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session
from app.core.config import settings
from app.schemas.notify import (
    LocalReadRequest,
    LocalReadResponse,
    LocalSignalListResponse,
    LocalSignalMessageRead,
    LocalUnreadResponse,
    SignalNotificationRequest,
    SignalNotificationResponse,
)
from app.services.notify import dispatch_signal, local_store
from app.services.strategy.manager import get_strategy

router = APIRouter(prefix="/notifications", tags=["通知"])


def _bearer_token(authorization: str | None) -> str:
    if not authorization:
        return ""
    scheme, _, token = authorization.partition(" ")
    return token.strip() if scheme.lower() == "bearer" else ""


@router.post(
    "/signals",
    response_model=SignalNotificationResponse,
    summary="发布并推送策略新信号",
)
async def publish_signal(
    payload: SignalNotificationRequest,
    authorization: str | None = Header(default=None),
    session: AsyncSession = Depends(db_session),
) -> SignalNotificationResponse:
    expected = str(settings.notify_api_token or "").strip()
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="通知发布 API Token 尚未配置",
        )
    supplied = _bearer_token(authorization)
    if not supplied or not hmac.compare_digest(supplied, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="通知发布 API Token 无效",
            headers={"WWW-Authenticate": "Bearer"},
        )

    strategy = await get_strategy(session, payload.strategy_id)
    if strategy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="策略不存在")
    if strategy.status != "running":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="只有运行中的策略可以发布自动信号",
        )

    return await dispatch_signal(
        session,
        strategy_id=strategy.id,
        strategy_name=strategy.name,
        market=payload.market,
        symbol=payload.symbol,
        period=payload.period,
        target_position=payload.target_position,
        price=payload.price,
        signal_time=payload.signal_time,
        extra=payload.params,
    )


@router.get(
    "/local",
    response_model=LocalSignalListResponse,
    summary="本地信号盒子：消息列表（倒序，支持翻页）",
)
async def list_local_signals(
    limit: int = Query(50, ge=1, le=200),
    before_id: int | None = Query(None, description="取 id 小于该值的更早消息"),
) -> LocalSignalListResponse:
    rows = await local_store.list_messages(limit=limit, before_id=before_id)
    items = [LocalSignalMessageRead.model_validate(row, from_attributes=True) for row in rows]
    return LocalSignalListResponse(
        items=items,
        unread=await local_store.unread_count(),
        has_more=len(items) == limit,
    )


@router.get(
    "/local/unread",
    response_model=LocalUnreadResponse,
    summary="本地信号盒子：未读数与最新消息 id",
)
async def local_unread() -> LocalUnreadResponse:
    return LocalUnreadResponse(
        unread=await local_store.unread_count(),
        latest_id=await local_store.latest_id(),
    )


@router.post(
    "/local/read",
    response_model=LocalReadResponse,
    summary="本地信号盒子：标记已读（指定 id 或全部）",
)
async def mark_local_read(payload: LocalReadRequest) -> LocalReadResponse:
    if not payload.all and not payload.ids:
        # 既没指定 id 也没要求全部已读：不改动任何记录。
        return LocalReadResponse(updated=0, unread=await local_store.unread_count())
    updated = await local_store.mark_read(ids=None if payload.all else payload.ids)
    return LocalReadResponse(updated=updated, unread=await local_store.unread_count())
