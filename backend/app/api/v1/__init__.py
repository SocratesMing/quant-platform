from fastapi import APIRouter

from app.api.v1 import (
    agent,
    ashare,
    backtests,
    data,
    factors,
    markets,
    notifications,
    portfolio,
    runtime,
    strategies,
    symbols,
    sync,
    system,
    watchlist,
    ws,
)
from app.api.v1 import settings as settings_router

api_router = APIRouter()
api_router.include_router(settings_router.router)
api_router.include_router(agent.router)
api_router.include_router(system.router)
api_router.include_router(markets.router)
api_router.include_router(symbols.router)
api_router.include_router(data.router)
api_router.include_router(ashare.router)
api_router.include_router(watchlist.router)
api_router.include_router(sync.router)
api_router.include_router(notifications.router)
api_router.include_router(portfolio.router)
api_router.include_router(strategies.router)
api_router.include_router(factors.router)
api_router.include_router(runtime.router)
api_router.include_router(backtests.router)
api_router.include_router(ws.router)

__all__ = ["api_router"]
