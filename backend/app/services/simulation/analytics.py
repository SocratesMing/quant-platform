"""仿真账户的持仓、订单、日志与损益分析查询。"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    SimulationAccount,
    SimulationEquityPoint,
    SimulationLog,
    SimulationOrder,
    SimulationPosition,
    SimulationSignal,
)
from app.schemas.simulation import (
    SimulationEquityPointRead,
    SimulationLogRead,
    SimulationOrderRead,
    SimulationPnlAnalysis,
    SimulationPositionRead,
    SimulationSignalRead,
)
from app.services.simulation.publisher import SimulationError


async def positions(
    session: AsyncSession,
    account_id: int,
) -> list[SimulationPositionRead]:
    account = await session.get(SimulationAccount, account_id)
    if account is None:
        raise SimulationError("仿真账户不存在")
    rows = list(
        (
            await session.execute(
                select(SimulationPosition)
                .where(SimulationPosition.simulation_id == account_id)
                .order_by(SimulationPosition.updated_at.desc())
            )
        )
        .scalars()
        .all()
    )
    output: list[SimulationPositionRead] = []
    for row in rows:
        return_pct = (
            (row.last_price / row.avg_price - 1.0) * (1 if row.quantity >= 0 else -1)
            if row.avg_price > 0
            else 0.0
        )
        output.append(
            SimulationPositionRead(
                id=row.id,
                symbol=row.symbol,
                name=row.name,
                quantity=round(row.quantity, 6),
                available_quantity=round(row.available_quantity, 6),
                avg_price=round(row.avg_price, 8),
                last_price=round(row.last_price, 8),
                market_value=round(row.market_value, 2),
                realized_pnl=round(row.realized_pnl, 2),
                unrealized_pnl=round(row.unrealized_pnl, 2),
                return_pct=round(return_pct, 6),
                trade_date=row.trade_date,
                opened_at=row.opened_at,
                updated_at=row.updated_at,
            )
        )
    return output


async def orders(
    session: AsyncSession,
    account_id: int,
    *,
    status: str | None = None,
    symbol: str | None = None,
    limit: int = 200,
) -> list[SimulationOrderRead]:
    account = await session.get(SimulationAccount, account_id)
    if account is None:
        raise SimulationError("仿真账户不存在")
    stmt = select(SimulationOrder).where(SimulationOrder.simulation_id == account_id)
    if status:
        stmt = stmt.where(SimulationOrder.status == status)
    if symbol:
        stmt = stmt.where(SimulationOrder.symbol == symbol)
    rows = list(
        (
            await session.execute(
                stmt.order_by(SimulationOrder.created_at.desc()).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        SimulationOrderRead(
            id=row.id,
            order_ref=row.order_ref,
            symbol=row.symbol,
            name=row.name,
            side=row.side,  # type: ignore[arg-type]
            quantity=round(row.quantity, 6),
            order_type=row.order_type,
            status=row.status,  # type: ignore[arg-type]
            target_weight=row.target_weight,
            requested_price=row.requested_price,
            fill_price=row.fill_price,
            notional=row.notional,
            fee=row.fee,
            realized_pnl=row.realized_pnl,
            signal_time=row.signal_time,
            reason=row.reason,
            error=row.error,
            created_at=row.created_at,
            filled_at=row.filled_at,
        )
        for row in rows
    ]


async def signals(
    session: AsyncSession,
    account_id: int,
    *,
    changed_only: bool = False,
    symbol: str | None = None,
    limit: int = 200,
) -> list[SimulationSignalRead]:
    account = await session.get(SimulationAccount, account_id)
    if account is None:
        raise SimulationError("仿真账户不存在")
    stmt = select(SimulationSignal).where(SimulationSignal.simulation_id == account_id)
    if changed_only:
        stmt = stmt.where(SimulationSignal.changed.is_(True))
    rows = list(
        (
            await session.execute(
                stmt.order_by(
                    SimulationSignal.signal_time.desc(),
                    SimulationSignal.id.desc(),
                ).limit(limit)
            )
        )
        .scalars()
        .all()
    )
    if symbol:
        wanted = symbol.strip()
        rows = [row for row in rows if wanted in (row.targets or {})]
    return [
        SimulationSignalRead(
            id=row.id,
            simulation_id=row.simulation_id,
            signal_time=row.signal_time,
            market_time=row.market_time,
            source=row.source,
            targets={key: float(value) for key, value in (row.targets or {}).items()},
            prices={key: float(value) for key, value in (row.prices or {}).items()},
            changed=row.changed,
            order_count=row.order_count,
            created_at=row.created_at,
        )
        for row in rows
    ]


async def logs(
    session: AsyncSession,
    account_id: int,
    *,
    limit: int = 200,
) -> list[SimulationLogRead]:
    account = await session.get(SimulationAccount, account_id)
    if account is None:
        raise SimulationError("仿真账户不存在")
    rows = list(
        (
            await session.execute(
                select(SimulationLog)
                .where(SimulationLog.simulation_id == account_id)
                .order_by(SimulationLog.created_at.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [
        SimulationLogRead(
            id=row.id,
            level=row.level,
            message=row.message,
            created_at=row.created_at,
        )
        for row in rows
    ]


async def pnl_analysis(
    session: AsyncSession,
    account_id: int,
) -> SimulationPnlAnalysis:
    account = await session.get(SimulationAccount, account_id)
    if account is None:
        raise SimulationError("仿真账户不存在")
    rows = list(
        (
            await session.execute(
                select(SimulationEquityPoint)
                .where(SimulationEquityPoint.simulation_id == account_id)
                .order_by(SimulationEquityPoint.id.asc())
            )
        )
        .scalars()
        .all()
    )
    points = [
        SimulationEquityPointRead(
            time=row.time,
            cash=row.cash,
            equity=row.equity,
            position_value=row.position_value,
            margin_used=row.margin_used,
            realized_pnl=row.realized_pnl,
            unrealized_pnl=row.unrealized_pnl,
            total_fees=row.total_fees,
            exposure=row.exposure,
        )
        for row in rows
    ]
    peak = 0.0
    max_drawdown = 0.0
    for point in points:
        peak = max(peak, point.equity)
        if peak > 0:
            max_drawdown = min(max_drawdown, point.equity / peak - 1.0)
    current = await positions(session, account_id)
    gross = sum(abs(item.market_value) for item in current)
    net = sum(item.market_value for item in current)
    return SimulationPnlAnalysis(
        account_id=account_id,
        start=points[0].time if points else "",
        end=points[-1].time if points else "",
        points=points,
        total_return=round((account.equity / account.notional_capital) - 1.0, 6)
        if account.notional_capital
        else 0.0,
        max_drawdown=round(max_drawdown, 6),
        realized_pnl=round(account.realized_pnl, 2),
        unrealized_pnl=round(account.unrealized_pnl, 2),
        total_fees=round(account.total_fees, 2),
        current_exposure=round(gross / account.equity, 6) if account.equity > 0 else 0.0,
        gross_exposure=round(gross, 2),
        net_exposure=round(net, 2),
        winning_positions=sum(item.unrealized_pnl > 0 for item in current),
        losing_positions=sum(item.unrealized_pnl < 0 for item in current),
    )
