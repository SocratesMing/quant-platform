"""FastAPI 依赖与通用异常转换。"""

from __future__ import annotations

from collections.abc import AsyncGenerator

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger
from app.db.session import SessionFactory
from app.services.backtest.engine import BacktestEngine, get_engine
from app.services.factor.engine import FactorError
from app.services.market.base import MarketDataError
from app.services.market.service import MarketService, market_service
from app.services.strategy.manager import StrategyManagerError
from app.services.strategy.runtime import StrategyError


async def db_session() -> AsyncGenerator[AsyncSession, None]:
    async with SessionFactory() as session:
        yield session


def get_market_service() -> MarketService:
    return market_service


def resolve_engine(name: str | None) -> tuple[BacktestEngine, list[str]]:
    try:
        return get_engine(name)
    except Exception as exc:  # noqa: BLE001
        logger.warning("引擎解析失败：{}", exc)
        return get_engine("domestic")


def http_error(exc: Exception, *, default_status: int = status.HTTP_400_BAD_REQUEST) -> HTTPException:
    """把领域异常映射为合适的 HTTP 状态码。"""
    if isinstance(exc, MarketDataError):
        return HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc))
    if isinstance(exc, (StrategyError, StrategyManagerError, FactorError)):
        return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    if isinstance(exc, TimeoutError):
        return HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="执行超时")
    logger.exception("未处理异常")
    return HTTPException(status_code=default_status, detail=f"{type(exc).__name__}: {exc}")
