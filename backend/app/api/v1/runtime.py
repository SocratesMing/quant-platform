"""策略运行中心接口：仿真生命周期、订单、头寸与损益；实盘占位。"""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session
from app.schemas.market import Period
from app.schemas.simulation import (
    LiveTradingStatus,
    SimulationAccountRead,
    SimulationKlineResponse,
    SimulationLogRead,
    SimulationOrderRead,
    SimulationPnlAnalysis,
    SimulationPositionRead,
    SimulationPublishRequest,
    SimulationPublishResponse,
    SimulationSignalPushResponse,
    SimulationSignalPushUpdate,
    SimulationSignalRead,
    SimulationSummary,
)
from app.services.simulation import analytics, publisher, simulation_service
from app.services.simulation.signal_push import signal_notifier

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


@router.patch(
    "/simulations/{account_id}/signal-push",
    response_model=SimulationAccountRead,
    summary="开关仿真策略信号发送（原地生效，不重置账本）",
)
async def update_simulation_signal_push(
    account_id: int,
    payload: SimulationSignalPushUpdate,
    session: AsyncSession = Depends(db_session),
) -> SimulationAccountRead:
    try:
        return await publisher.update_signal_push(session, account_id, payload)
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


@router.post(
    "/simulations/{account_id}/push-signal",
    response_model=SimulationSignalPushResponse,
    summary="立即生成并推送一条早盘 / 日盘收盘 / 夜盘信号",
)
async def push_simulation_signal(
    account_id: int,
    slot: Literal["morning", "close", "night"] = Query("close"),
    evaluate: bool = Query(True, description="收盘或夜盘信号是否先重跑一次策略"),
) -> SimulationSignalPushResponse:
    try:
        result = await signal_notifier.push_account(
            account_id,
            slot,
            force=True,
            evaluate=evaluate,
        )
    except Exception as exc:  # noqa: BLE001 - 推送失败需要把原因返回给界面
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    return SimulationSignalPushResponse(
        account_id=result.account_id,
        slot=result.slot,
        action=result.action,
        action_cn=result.action_cn,
        message=result.message,
        saved_path=result.saved_path,
        dispatched=result.dispatched,
        reason=result.reason,
        channels=result.channels,
    )


@router.get(
    "/simulations/{account_id}/kline",
    response_model=SimulationKlineResponse,
    summary="仿真策略关联品种 K 线与买卖点",
)
async def simulation_kline(
    account_id: int,
    symbol: str | None = Query(None, description="指定品种代码；缺省自动选择主标的或首个持仓"),
    period: Period | None = Query(None, description="K 线周期；缺省跟随仿真账户周期"),
    limit: int = Query(500, ge=20, le=5000),
    session: AsyncSession = Depends(db_session),
) -> SimulationKlineResponse:
    try:
        return await analytics.kline(
            session,
            account_id,
            symbol=symbol,
            period=period,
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
    interval: Literal["daily", "hourly"] = Query(
        "daily",
        description="损益曲线粒度：daily=每个交易日最后一个快照；hourly=每个交易小时最后一个快照",
    ),
    session: AsyncSession = Depends(db_session),
) -> SimulationPnlAnalysis:
    try:
        return await analytics.pnl_analysis(session, account_id, interval=interval)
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
