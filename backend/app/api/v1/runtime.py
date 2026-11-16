"""策略运行中心接口：仿真生命周期、订单、头寸与损益；实盘占位。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session
from app.schemas.simulation import (
    LiveTradingStatus,
    SimulationAccountRead,
    SimulationLogRead,
    SimulationOrderRead,
    SimulationPnlAnalysis,
    SimulationPositionRead,
    SimulationPublishRequest,
    SimulationPublishResponse,
    SimulationSignalRead,
    SimulationSummary,
)
from app.services.simulation import analytics, publisher, simulation_service

router = APIRouter(prefix="/runtime", tags=["策略运行中心"])


def _error(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.get("/summary", response_model=SimulationSummary, summary="仿真运行摘要")
async def simulation_summary(
    session: AsyncSession = Depends(db_session),
) -> SimulationSummary:
    return await publisher.summary(session)


@router.get(
    "/simulations",
    response_model=list[SimulationAccountRead],
    summary="仿真策略列表",
)
async def list_simulations(
    include_superseded: bool = Query(False),
    session: AsyncSession = Depends(db_session),
) -> list[SimulationAccountRead]:
    return await publisher.list_accounts(
        session, include_superseded=include_superseded
    )


@router.get(
    "/simulations/{account_id}",
    response_model=SimulationAccountRead,
    summary="仿真策略详情",
)
async def get_simulation(
    account_id: int,
    session: AsyncSession = Depends(db_session),
) -> SimulationAccountRead:
    try:
        return await publisher.get_account(session, account_id)
    except publisher.SimulationError as exc:
        raise _error(exc) from exc


@router.post(
    "/simulations/{account_id}/start",
    response_model=SimulationAccountRead,
    summary="启运仿真策略",
)
async def start_simulation(
    account_id: int,
    session: AsyncSession = Depends(db_session),
) -> SimulationAccountRead:
    try:
        return await publisher.start_account(session, account_id)
    except publisher.SimulationError as exc:
        raise _error(exc) from exc


@router.post(
    "/simulations/{account_id}/stop",
    response_model=SimulationAccountRead,
    summary="停止仿真策略",
)
async def stop_simulation(
    account_id: int,
    session: AsyncSession = Depends(db_session),
) -> SimulationAccountRead:
    try:
        return await publisher.stop_account(session, account_id)
    except publisher.SimulationError as exc:
        raise _error(exc) from exc


@router.post(
    "/simulations/{account_id}/run-once",
    response_model=SimulationAccountRead,
    summary="立即执行一轮仿真",
)
async def run_simulation_once(
    account_id: int,
    session: AsyncSession = Depends(db_session),
) -> SimulationAccountRead:
    try:
        await simulation_service.run_account(account_id, force=True)
        return await publisher.get_account(session, account_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc


@router.put(
    "/simulations/{account_id}/configuration",
    response_model=SimulationPublishResponse,
    summary="用新的名义本金和参数重新发布仿真",
)
async def reconfigure_simulation(
    account_id: int,
    payload: SimulationPublishRequest,
    session: AsyncSession = Depends(db_session),
) -> SimulationPublishResponse:
    try:
        return await publisher.reconfigure_account(session, account_id, payload)
    except publisher.SimulationError as exc:
        raise _error(exc) from exc


@router.get(
    "/simulations/{account_id}/positions",
    response_model=list[SimulationPositionRead],
    summary="仿真头寸",
)
async def simulation_positions(
    account_id: int,
    session: AsyncSession = Depends(db_session),
) -> list[SimulationPositionRead]:
    try:
        return await analytics.positions(session, account_id)
    except publisher.SimulationError as exc:
        raise _error(exc) from exc


@router.get(
    "/simulations/{account_id}/orders",
    response_model=list[SimulationOrderRead],
    summary="仿真订单",
)
async def simulation_orders(
    account_id: int,
    status_filter: str | None = Query(None, alias="status"),
    symbol: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    session: AsyncSession = Depends(db_session),
) -> list[SimulationOrderRead]:
    try:
        return await analytics.orders(
            session,
            account_id,
            status=status_filter,
            symbol=symbol,
            limit=limit,
        )
    except publisher.SimulationError as exc:
        raise _error(exc) from exc


@router.get(
    "/simulations/{account_id}/signals",
    response_model=list[SimulationSignalRead],
    summary="仿真策略信号",
)
async def simulation_signals(
    account_id: int,
    changed_only: bool = False,
    symbol: str | None = None,
    limit: int = Query(200, ge=1, le=1000),
    session: AsyncSession = Depends(db_session),
) -> list[SimulationSignalRead]:
    try:
        return await analytics.signals(
            session,
            account_id,
            changed_only=changed_only,
            symbol=symbol,
            limit=limit,
        )
    except publisher.SimulationError as exc:
        raise _error(exc) from exc


@router.get(
    "/simulations/{account_id}/pnl",
    response_model=SimulationPnlAnalysis,
    summary="仿真持仓损益分析",
)
async def simulation_pnl(
    account_id: int,
    session: AsyncSession = Depends(db_session),
) -> SimulationPnlAnalysis:
    try:
        return await analytics.pnl_analysis(session, account_id)
    except publisher.SimulationError as exc:
        raise _error(exc) from exc


@router.get(
    "/simulations/{account_id}/logs",
    response_model=list[SimulationLogRead],
    summary="仿真运行日志",
)
async def simulation_logs(
    account_id: int,
    limit: int = Query(200, ge=1, le=1000),
    session: AsyncSession = Depends(db_session),
) -> list[SimulationLogRead]:
    try:
        return await analytics.logs(session, account_id, limit=limit)
    except publisher.SimulationError as exc:
        raise _error(exc) from exc


@router.get("/live/status", response_model=LiveTradingStatus, summary="实盘接入状态")
async def live_trading_status() -> LiveTradingStatus:
    return LiveTradingStatus()
