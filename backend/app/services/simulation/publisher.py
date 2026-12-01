"""回测结果发布到仿真、仿真实例生命周期与查询视图。"""

from __future__ import annotations

import asyncio
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.db.models import (
    BacktestRun,
    SimulationAccount,
    SimulationLog,
    SimulationOrder,
    SimulationPosition,
    SimulationSignal,
    Strategy,
    StrategyVersion,
)
from app.schemas.market import MarketKey, Period
from app.schemas.simulation import (
    SimulationAccountRead,
    SimulationPublishRequest,
    SimulationPublishResponse,
    SimulationSignalPushUpdate,
    SimulationSummary,
)
from app.services.strategy.runtime import StrategyError, strategy_runtime


class SimulationError(RuntimeError):
    """仿真发布 / 生命周期业务错误。"""


async def _strategy_code(
    session: AsyncSession,
    run: BacktestRun,
    strategy: Strategy,
) -> tuple[str, int, str]:
    if run.code_snapshot.strip():
        version = int(run.strategy_version_no or strategy.latest_version or 0)
        return run.code_snapshot, version, ""
    version = await session.scalar(
        select(StrategyVersion)
        .where(StrategyVersion.strategy_id == strategy.id)
        .order_by(StrategyVersion.version_no.desc())
        .limit(1)
    )
    if version is None or not version.code.strip():
        raise SimulationError("回测记录没有策略代码快照，且当前策略没有可用版本")
    warning = (
        "该回测创建于代码快照上线前，发布时使用当前最新策略版本；"
        "建议重新回测后再发布以保证版本完全一致"
    )
    return version.code, version.version_no, warning


async def _supersede_previous(
    session: AsyncSession,
    strategy_id: int,
) -> int | None:
    rows = list(
        (
            await session.execute(
                select(SimulationAccount)
                .where(
                    SimulationAccount.strategy_id == strategy_id,
                    SimulationAccount.status != "superseded",
                )
                .order_by(SimulationAccount.published_at.desc())
            )
        )
        .scalars()
        .all()
    )
    for row in rows:
        row.status = "superseded"
        row.auto_start = False
        row.next_run_at = None
        session.add(
            SimulationLog(
                simulation_id=row.id,
                level="info",
                message="策略已发布新的仿真版本，当前账本转为历史版本",
            )
        )
    return rows[0].id if rows else None


async def _create_account(
    session: AsyncSession,
    *,
    strategy: Strategy,
    backtest_run_id: int | None,
    code: str,
    strategy_version_no: int,
    market: MarketKey,
    symbol: str,
    period: Period,
    params: dict[str, Any],
    payload: SimulationPublishRequest,
) -> SimulationPublishResponse:
    try:
        await asyncio.to_thread(strategy_runtime.load, code)
    except StrategyError as exc:
        raise SimulationError(f"策略代码校验失败：{exc}") from exc

    execution = payload.execution.model_dump()
    execution["pnl_interval_version"] = 2
    execution["market_refresh_interval_version"] = 2
    if not execution["symbols"]:
        execution["symbols"] = list(params.get("universe") or [])
    superseded_id = await _supersede_previous(session, strategy.id)
    now = datetime.now()
    auto_start = bool(payload.auto_start and settings.simulation_enabled)
    status = "running" if auto_start else "stopped"
    account = SimulationAccount(
        name=payload.account_name.strip() or f"{strategy.name} · 仿真",
        strategy_id=strategy.id,
        backtest_run_id=backtest_run_id,
        status=status,
        auto_start=auto_start,
        strategy_version_no=strategy_version_no,
        code_snapshot=code,
        market=market.value,
        symbol=symbol,
        period=period.value,
        params=params,
        execution=execution,
        notional_capital=payload.notional_capital,
        cash=payload.notional_capital,
        equity=payload.notional_capital,
        last_targets={},
        next_run_at=now if status == "running" else None,
        published_at=now,
    )
    session.add(account)
    await session.flush()
    session.add(
        SimulationLog(
            simulation_id=account.id,
            level="info",
            message=(
                f"发布自回测 #{backtest_run_id}" if backtest_run_id else "基于当前仿真快照重新发布"
            ),
        )
    )
    await session.commit()
    await session.refresh(account)
    warning = (
        ""
        if settings.simulation_enabled or not payload.auto_start
        else "仿真服务当前关闭，账户已发布但不会自动启动"
    )
    return SimulationPublishResponse(
        account=await account_view(session, account),
        superseded_id=superseded_id,
        warning=warning,
    )


async def publish_from_backtest(
    session: AsyncSession,
    run_id: int,
    payload: SimulationPublishRequest,
) -> SimulationPublishResponse:
    run = await session.get(BacktestRun, run_id)
    if run is None:
        raise SimulationError("回测记录不存在")
    if run.status != "success":
        raise SimulationError("只有成功完成的回测才能发布到仿真")
    if run.strategy_id is None:
        raise SimulationError("该回测没有关联策略，不能发布到策略运行中心")
    strategy = await session.get(Strategy, run.strategy_id)
    if strategy is None:
        raise SimulationError("策略不存在")
    code, version, warning = await _strategy_code(session, run, strategy)
    params = {**dict(strategy.params or {}), **dict(run.params or {}), **payload.params}
    if payload.execution.symbols:
        params.setdefault("universe", list(payload.execution.symbols))
    response = await _create_account(
        session,
        strategy=strategy,
        backtest_run_id=run.id,
        code=code,
        strategy_version_no=version,
        market=MarketKey(run.market),
        symbol=run.symbol,
        period=Period(run.period),
        params=params,
        payload=payload,
    )
    response.warning = "；".join(item for item in (warning, response.warning) if item)
    return response


async def reconfigure_account(
    session: AsyncSession,
    account_id: int,
    payload: SimulationPublishRequest,
) -> SimulationPublishResponse:
    current = await session.get(SimulationAccount, account_id)
    if current is None or current.status == "superseded":
        raise SimulationError("仿真账户不存在或已是历史版本")
    if current.strategy_id is None:
        raise SimulationError("仿真账户没有关联策略")
    strategy = await session.get(Strategy, current.strategy_id)
    if strategy is None:
        raise SimulationError("策略不存在")
    return await _create_account(
        session,
        strategy=strategy,
        backtest_run_id=current.backtest_run_id,
        code=current.code_snapshot,
        strategy_version_no=current.strategy_version_no,
        market=MarketKey(current.market),
        symbol=current.symbol,
        period=Period(current.period),
        params={**dict(current.params or {}), **payload.params},
        payload=payload,
    )


async def account_view(
    session: AsyncSession,
    account: SimulationAccount,
) -> SimulationAccountRead:
    positions = int(
        (
            await session.execute(
                select(func.count(SimulationPosition.id)).where(
                    SimulationPosition.simulation_id == account.id
                )
            )
        ).scalar_one()
        or 0
    )
    orders = int(
        (
            await session.execute(
                select(func.count(SimulationOrder.id)).where(
                    SimulationOrder.simulation_id == account.id
                )
            )
        ).scalar_one()
        or 0
    )
    signals = int(
        (
            await session.execute(
                select(func.count(SimulationSignal.id)).where(
                    SimulationSignal.simulation_id == account.id
                )
            )
        ).scalar_one()
        or 0
    )
    total_pnl = float(account.equity - account.notional_capital)
    return SimulationAccountRead(
        id=account.id,
        name=account.name,
        strategy_id=account.strategy_id,
        backtest_run_id=account.backtest_run_id,
        status=account.status,  # type: ignore[arg-type]
        auto_start=account.auto_start,
        strategy_version_no=account.strategy_version_no,
        market=MarketKey(account.market),
        symbol=account.symbol,
        period=Period(account.period),
        params=dict(account.params or {}),
        execution=dict(account.execution or {}),
        notional_capital=float(account.notional_capital),
        cash=float(account.cash),
        equity=float(account.equity),
        position_value=float(account.position_value),
        margin_used=float(account.margin_used),
        realized_pnl=float(account.realized_pnl),
        unrealized_pnl=float(account.unrealized_pnl),
        total_pnl=round(total_pnl, 2),
        total_return=round(total_pnl / account.notional_capital, 6)
        if account.notional_capital
        else 0.0,
        total_fees=float(account.total_fees),
        last_targets=dict(account.last_targets or {}),
        last_market_time=account.last_market_time,
        last_signal_time=account.last_signal_time,
        last_run_at=account.last_run_at,
        next_run_at=account.next_run_at,
        last_error=account.last_error,
        published_at=account.published_at,
        updated_at=account.updated_at,
        position_count=positions,
        order_count=orders,
        signal_count=signals,
    )


async def get_account(session: AsyncSession, account_id: int) -> SimulationAccountRead:
    account = await session.get(SimulationAccount, account_id)
    if account is None:
        raise SimulationError("仿真账户不存在")
    return await account_view(session, account)


async def list_accounts(
    session: AsyncSession,
    *,
    include_superseded: bool = False,
) -> list[SimulationAccountRead]:
    stmt = select(SimulationAccount).order_by(
        SimulationAccount.published_at.desc(), SimulationAccount.id.desc()
    )
    if not include_superseded:
        stmt = stmt.where(SimulationAccount.status != "superseded")
    rows = list((await session.execute(stmt)).scalars().all())
    return [await account_view(session, row) for row in rows]


async def start_account(session: AsyncSession, account_id: int) -> SimulationAccountRead:
    account = await session.get(SimulationAccount, account_id)
    if account is None:
        raise SimulationError("仿真账户不存在")
    if account.status == "superseded":
        raise SimulationError("历史仿真版本不能重新启动，请重新发布")
    if not settings.simulation_enabled:
        raise SimulationError("仿真服务已关闭")
    account.status = "running"
    account.auto_start = True
    account.next_run_at = datetime.now()
    account.last_error = ""
    session.add(
        SimulationLog(simulation_id=account.id, level="info", message="用户启动仿真账户")
    )
    await session.commit()
    await session.refresh(account)
    return await account_view(session, account)


async def stop_account(session: AsyncSession, account_id: int) -> SimulationAccountRead:
    account = await session.get(SimulationAccount, account_id)
    if account is None:
        raise SimulationError("仿真账户不存在")
    if account.status == "superseded":
        raise SimulationError("历史仿真版本已经停止")
    account.status = "stopped"
    account.auto_start = False
    account.next_run_at = None
    session.add(
        SimulationLog(simulation_id=account.id, level="info", message="用户停止仿真账户")
    )
    await session.commit()
    await session.refresh(account)
    return await account_view(session, account)


async def update_signal_push(
    session: AsyncSession,
    account_id: int,
    payload: SimulationSignalPushUpdate,
) -> SimulationAccountRead:
    """原地切换仿真策略的信号发送开关（保留持仓、订单与权益账本）。"""
    account = await session.get(SimulationAccount, account_id)
    if account is None:
        raise SimulationError("仿真账户不存在")
    if account.status == "superseded":
        raise SimulationError("历史仿真版本不支持修改信号发送开关")

    execution = dict(account.execution or {})
    execution["signal_push_enabled"] = bool(payload.enabled)
    if payload.close_always is not None:
        execution["signal_push_close_always"] = bool(payload.close_always)
    if payload.night_always is not None:
        execution["signal_push_night_always"] = bool(payload.night_always)
    if payload.morning_time is not None:
        execution["signal_push_morning"] = payload.morning_time
    if payload.close_time is not None:
        execution["signal_push_close"] = payload.close_time
    if payload.night_time is not None:
        execution["signal_push_night"] = payload.night_time
    account.execution = execution

    action_label = "开启" if payload.enabled else "关闭"
    session.add(
        SimulationLog(
            simulation_id=account.id,
            level="info",
            message=f"用户{action_label}仿真策略信号发送",
        )
    )
    await session.commit()
    await session.refresh(account)
    return await account_view(session, account)


async def summary(session: AsyncSession) -> SimulationSummary:
    accounts = await list_accounts(session)
    active = [item for item in accounts if item.status != "superseded"]
    latest_run = max((item.last_run_at for item in active if item.last_run_at), default=None)
    return SimulationSummary(
        total=len(active),
        running=sum(item.status == "running" for item in active),
        stopped=sum(item.status == "stopped" for item in active),
        error=sum(item.status == "error" for item in active),
        total_notional=round(sum(item.notional_capital for item in active), 2),
        total_equity=round(sum(item.equity for item in active), 2),
        realized_pnl=round(sum(item.realized_pnl for item in active), 2),
        unrealized_pnl=round(sum(item.unrealized_pnl for item in active), 2),
        total_pnl=round(sum(item.total_pnl for item in active), 2),
        position_count=sum(item.position_count for item in active),
        order_count=sum(item.order_count for item in active),
        signal_count=sum(item.signal_count for item in active),
        last_run_at=latest_run,
    )
