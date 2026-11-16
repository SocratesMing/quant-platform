"""Authenticated signal publication API."""

from __future__ import annotations

import hmac

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session
from app.core.config import settings
from app.schemas.notify import SignalNotificationRequest, SignalNotificationResponse
from app.services.notify import dispatch_signal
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
