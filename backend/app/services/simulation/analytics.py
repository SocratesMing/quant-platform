"""仿真账户的持仓、订单、日志与损益分析查询。"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any, Literal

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
from app.schemas.market import KlineBar, MarketKey, Period
from app.schemas.simulation import (
    SimulationChartSymbol,
    SimulationEquityPointRead,
    SimulationKlineResponse,
    SimulationLogRead,
    SimulationOrderRead,
    SimulationPnlAnalysis,
    SimulationPositionRead,
    SimulationSignalRead,
    SimulationTradeMarker,
)
from app.services.market.market_time import market_timezone
from app.services.market.service import market_service
from app.services.market.store import get_store
from app.services.market.symbols import symbol_cache
from app.services.market.trading_calendar import is_trading_day
from app.services.simulation.publisher import SimulationError
from app.services.simulation.signal_details import build_detail
from app.services.simulation.signal_push import ACTION_CN


def _display_name(
    stored_name: str,
    symbol: str,
    names: dict[str, str],
) -> str:
    current = str(stored_name or "").strip()
    if current and current != symbol:
        return current
    return names.get(symbol) or current or symbol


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
    try:
        names = symbol_cache.name_map(
            MarketKey(account.market),
            sorted({row.symbol for row in rows}),
        )
    except Exception:  # noqa: BLE001 - 名称补全失败不应阻断持仓查询
        names = {}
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
                name=_display_name(row.name, row.symbol, names),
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
    try:
        names = symbol_cache.name_map(
            MarketKey(account.market),
            sorted({row.symbol for row in rows}),
        )
    except Exception:  # noqa: BLE001 - 名称补全失败不应阻断订单查询
        names = {}
    return [
        SimulationOrderRead(
            id=row.id,
            order_ref=row.order_ref,
            symbol=row.symbol,
            name=_display_name(row.name, row.symbol, names),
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
    items = [
        SimulationSignalRead(
            id=row.id,
            simulation_id=row.simulation_id,
            signal_time=row.signal_time,
            market_time=row.market_time,
            source=row.source,
            targets={key: float(value) for key, value in (row.targets or {}).items()},
            prices={key: float(value) for key, value in (row.prices or {}).items()},
            details=dict(row.details or {}),
            slot=row.slot or "bar",
            action=row.action or "",
            action_cn=ACTION_CN.get(row.action or "", ""),
            changed=row.changed,
            order_count=row.order_count,
            created_at=row.created_at,
        )
        for row in rows
    ]
    await _enrich_signal_details(session, account, items)
    return items


async def _enrich_signal_details(
    session: AsyncSession,
    account: SimulationAccount,
    items: list[SimulationSignalRead],
) -> None:
    """补齐标的名称；当日信号若持仓仍在，按参考价补算盈亏/持有时间。"""
    if not items:
        return
    market = MarketKey(account.market)
    today = datetime.now(market_timezone(market)).date().isoformat()
    symbols = {symbol for item in items for symbol in (item.targets or {})}
    names: dict[str, str] = {}
    if symbols:
        try:
            names = symbol_cache.name_map(market, sorted(symbols))
        except Exception:  # noqa: BLE001 - 名称补全失败不应阻断信号查询
            names = {}
    needs_positions = any(
        not item.details and str(item.signal_time)[:10] == today for item in items
    )
    positions: dict[str, SimulationPosition] = {}
    if needs_positions:
        rows = list(
            (
                await session.execute(
                    select(SimulationPosition).where(
                        SimulationPosition.simulation_id == account.id
                    )
                )
            )
            .scalars()
            .all()
        )
        positions = {row.symbol: row for row in rows}
    for item in items:
        details = {
            str(key): dict(value)
            for key, value in (item.details or {}).items()
            if isinstance(value, dict)
        }
        estimate = not details and str(item.signal_time)[:10] == today
        for symbol, target in (item.targets or {}).items():
            position = positions.get(symbol) if estimate else None
            if position is not None:
                price = float(
                    (item.prices or {}).get(symbol)
                    or position.last_price
                    or position.avg_price
                    or 0.0
                )
                details[symbol] = build_detail(
                    symbol=symbol,
                    name=position.name or names.get(symbol, ""),
                    quantity=float(position.quantity),
                    avg_price=float(position.avg_price),
                    price=price,
                    opened_at=position.opened_at,
                    action="close" if abs(float(target)) < 1e-9 else "hold",
                    as_of=item.signal_time,
                    source="estimate",
                )
                continue
            name = names.get(symbol)
            if name:
                detail = details.setdefault(symbol, {"symbol": symbol})
                if not detail.get("name"):
                    detail["name"] = name
        item.details = details

    await _attach_order_details(session, account, items, names)

    # 历史数据兼容：明细显示确有平仓/减仓，但落库动作是空仓（旧引擎在
    # ``plan.targets`` 为空时只遍历 targets，会把清仓误记成 flat）。
    for item in items:
        if str(item.action) not in {"", "flat"}:
            continue
        details = item.details or {}
        if any(
            isinstance(value, dict) and value.get("action") in {"close", "reduce"}
            for value in details.values()
        ):
            item.action = "close"
            item.action_cn = ACTION_CN.get("close", "平仓")


def _parse_signal_time(value: object) -> datetime | None:
    if isinstance(value, datetime):
        moment = value
    else:
        text = str(value or "").strip().replace("Z", "+00:00")
        if not text:
            return None
        try:
            moment = datetime.fromisoformat(text)
        except ValueError:
            return None
    return moment.astimezone().replace(tzinfo=None) if moment.tzinfo else moment


async def _attach_order_details(
    session: AsyncSession,
    account: SimulationAccount,
    items: list[SimulationSignalRead],
    names: dict[str, str],
) -> None:
    """历史平仓信号没有持仓快照时，用成交记录回填已实现盈亏与持有时间。

    归属规则：一笔卖出成交归属于「卖出时间之后、最早一条把该标的调到 0 的平仓信号」，
    避免同一笔成交在多条信号里重复展示。
    """
    candidates = [
        item
        for item in items
        if str(item.action) == "close"
        and any(
            abs(float(value)) < 1e-9 and (item.details or {}).get(symbol, {}).get("pnl") is None
            for symbol, value in (item.targets or {}).items()
        )
    ]
    if not candidates:
        return
    orders = list(
        (
            await session.execute(
                select(SimulationOrder)
                .where(
                    SimulationOrder.simulation_id == account.id,
                    SimulationOrder.quantity > 0,
                )
                .order_by(SimulationOrder.created_at)
            )
        )
        .scalars()
        .all()
    )
    if not orders:
        return
    buys: dict[str, list[SimulationOrder]] = {}
    sells: list[SimulationOrder] = []
    for order in orders:
        bucket = buys if order.side == "buy" else sells
        if bucket is buys:
            bucket.setdefault(order.symbol, []).append(order)
        else:
            sells.append(order)
    ordered_items = sorted(candidates, key=lambda item: _parse_signal_time(item.signal_time) or datetime.max)
    attributed: dict[tuple[int, str], dict[str, Any]] = {}
    for order in sells:
        sold_at = _parse_signal_time(order.created_at or order.signal_time)
        if sold_at is None:
            continue
        target_item = None
        for item in ordered_items:
            signal_at = _parse_signal_time(item.signal_time)
            if signal_at is None or signal_at < sold_at:
                continue
            symbol_target = (item.targets or {}).get(order.symbol)
            if symbol_target is not None and abs(float(symbol_target)) < 1e-9:
                target_item = item
                break
        if target_item is None:
            continue
        key = (id(target_item), order.symbol)
        bucket = attributed.setdefault(
            key,
            {"realized": 0.0, "quantity": 0.0, "sell_value": 0.0, "first_sell": sold_at, "price": 0.0},
        )
        bucket["realized"] += float(order.realized_pnl or 0.0)
        bucket["quantity"] += abs(float(order.quantity))
        bucket["sell_value"] += abs(float(order.quantity) * float(order.fill_price or 0.0))
        bucket["first_sell"] = min(bucket["first_sell"], sold_at)

    for item in ordered_items:
        details = dict(item.details or {})
        changed = False
        for symbol, value in (item.targets or {}).items():
            if abs(float(value)) >= 1e-9:
                continue
            existing = details.get(symbol, {})
            if existing.get("pnl") is not None:
                continue
            bucket = attributed.get((id(item), symbol))
            if not bucket or bucket["quantity"] <= 0:
                continue
            first_sell = _parse_signal_time(bucket["first_sell"]) or datetime.now()
            held_buys = []
            for order in buys.get(symbol, []):
                bought_at = _parse_signal_time(order.created_at)
                if bought_at is None or bought_at > first_sell:
                    continue
                if (first_sell - bought_at) <= timedelta(days=90):
                    held_buys.append((bought_at, order))
            quantity = float(bucket["quantity"])
            cost_quantity = sum(abs(float(order.quantity)) for _, order in held_buys)
            cost_value = sum(
                abs(float(order.quantity) * float(order.fill_price or 0.0))
                for _, order in held_buys
            )
            avg_price = cost_value / cost_quantity if cost_quantity > 0 else 0.0
            opened_at = held_buys[0][0] if held_buys else None
            detail = build_detail(
                symbol=symbol,
                name=existing.get("name") or names.get(symbol, ""),
                quantity=quantity,
                avg_price=avg_price,
                price=(bucket["sell_value"] / quantity) if quantity else 0.0,
                opened_at=opened_at,
                action="close",
                as_of=first_sell,
                source="orders",
            )
            detail["pnl"] = round(float(bucket["realized"]), 2)
            detail["pnl_pct"] = (
                round(float(bucket["realized"]) / cost_value, 6) if cost_value > 0 else None
            )
            detail["closed_quantity"] = round(quantity, 6)
            details[symbol] = detail
            changed = True
        if changed:
            item.details = details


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
    *,
    interval: Literal["daily", "hourly"] = "daily",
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
    zone = market_timezone(MarketKey(account.market))
    timed_rows: list[tuple[datetime, SimulationEquityPoint]] = []
    trading_days: dict[str, bool] = {}
    for row in rows:
        try:
            moment = datetime.fromisoformat(str(row.time).replace("Z", "+00:00"))
        except ValueError:
            continue
        moment = (
            moment.replace(tzinfo=zone)
            if moment.tzinfo is None
            else moment.astimezone(zone)
        )
        day_key = moment.date().isoformat()
        if day_key not in trading_days:
            trading_days[day_key] = is_trading_day(
                MarketKey(account.market),
                day=moment.date(),
            )
        if trading_days[day_key]:
            timed_rows.append((moment, row))

    grouped: dict[tuple[str, int | None], tuple[datetime, SimulationEquityPoint]] = {}
    for moment, row in sorted(timed_rows, key=lambda item: (item[0], item[1].id)):
        bucket = (moment.date().isoformat(), moment.hour if interval == "hourly" else None)
        grouped[bucket] = (moment, row)
    selected = [row for _, row in sorted(grouped.values(), key=lambda item: item[0])]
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
        for row in selected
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
        interval=interval,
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


def _default_adjust(market: MarketKey) -> str:
    return (
        "qfq"
        if market in (MarketKey.A_SHARE, MarketKey.US_STOCK, MarketKey.HK_STOCK)
        else "none"
    )


def _quantity_unit(market: MarketKey) -> str:
    if market is MarketKey.FUTURES:
        return "手"
    if market in (MarketKey.A_SHARE, MarketKey.HK_STOCK, MarketKey.US_STOCK):
        return "股"
    return ""


def _is_portfolio_placeholder(
    market: MarketKey,
    symbol: str,
    *,
    has_other_symbols: bool,
) -> bool:
    """区分真实可查行情的标的代码与组合策略别名（例如 SECTOR_FLOW_TOP5 / LS_MOM3）。"""
    text = str(symbol or "").strip()
    if not text:
        return True
    if not has_other_symbols:
        return False
    if "_" in text or " " in text:
        return True
    if market is MarketKey.A_SHARE:
        digits = "".join(ch for ch in text if ch.isdigit())
        return len(digits) != 6
    return False


def _match_bar_time(
    raw_time: str,
    period: Period,
    bars: list[KlineBar],
    *,
    exact_times: set[str],
    by_day: dict[str, str],
) -> str:
    """把订单的 signal_time 对齐到对应 K 线 bar 的 time。

    例如 A 股集合竞价成交 `2026-11-23T09:26:00+08:00` 在日线图上应落到
    `2026-11-23T00:00` 这根日线，而不是因字符串不完全相等被前端丢弃。
    """
    text = str(raw_time or "").strip()
    if not text:
        return ""
    if text in exact_times:
        return text
    normalized = text.replace(" ", "T")
    if normalized in exact_times:
        return normalized
    if normalized[:16] in exact_times:
        return normalized[:16]

    day = normalized[:10]
    if period in (Period.D1, Period.W1, Period.MON1):
        if day in by_day:
            return by_day[day]
        # 周线 / 月线：匹配包含该日期的最近一根 bar（<= day，或首根 >= day）
        if bars and len(day) == 10:
            candidate = ""
            for bar in bars:
                bar_day = str(bar.time)[:10]
                if bar_day <= day:
                    candidate = str(bar.time)
                elif not candidate:
                    return str(bar.time)
                else:
                    break
            if candidate:
                return candidate
        return normalized

    # 分钟级 K 线：找同一天内不晚于订单时间的最近一根 bar
    minute_key = normalized[:16]
    candidate = ""
    for bar in bars:
        bar_key = str(bar.time).replace(" ", "T")[:16]
        if bar_key[:10] != day:
            continue
        if bar_key <= minute_key:
            candidate = str(bar.time)
        elif not candidate:
            return str(bar.time)
        else:
            break
    return candidate or by_day.get(day, normalized)


async def kline(
    session: AsyncSession,
    account_id: int,
    *,
    symbol: str | None = None,
    period: Period | None = None,
    limit: int = 500,
) -> SimulationKlineResponse:
    """读取仿真策略关联品种的 K 线与成交买卖点（价格与数量）。"""
    account = await session.get(SimulationAccount, account_id)
    if account is None:
        raise SimulationError("仿真账户不存在")

    market = MarketKey(account.market)
    effective_period = period or Period(account.period)
    adjust = _default_adjust(market)

    pos_rows = await positions(session, account_id)
    order_rows = await orders(session, account_id, limit=1000)
    signal_rows = await signals(session, account_id, limit=100)

    pos_map = {item.symbol: item for item in pos_rows}
    filled_orders = [item for item in order_rows if item.status == "filled"]
    order_counts: dict[str, int] = {}
    for item in filled_orders:
        order_counts[item.symbol] = order_counts.get(item.symbol, 0) + 1

    last_targets = {
        str(sym).strip(): float(weight)
        for sym, weight in (account.last_targets or {}).items()
        if str(sym).strip()
    }
    exec_symbols = [
        str(item).strip()
        for item in ((account.execution or {}).get("symbols") or [])
        if str(item).strip()
    ]

    # 汇总关联品种（优先级：当前持仓 > 已成交订单 > 当前目标/近期信号 > 账户主标的 > 候选池）
    ordered_codes: list[str] = []

    def add_code(code: str) -> None:
        cleaned = str(code or "").strip()
        if cleaned and cleaned not in ordered_codes:
            ordered_codes.append(cleaned)

    for item in pos_rows:
        add_code(item.symbol)
    for item in filled_orders:
        add_code(item.symbol)
    for sym, weight in sorted(last_targets.items(), key=lambda kv: abs(kv[1]), reverse=True):
        if abs(weight) > 1e-6:
            add_code(sym)
    for sig in signal_rows[:30]:
        for sym, weight in (sig.targets or {}).items():
            if abs(weight) > 1e-6:
                add_code(sym)

    has_other = bool(ordered_codes or exec_symbols)
    if account.symbol and not _is_portfolio_placeholder(
        market, account.symbol, has_other_symbols=has_other
    ):
        add_code(account.symbol)
    for code in exec_symbols:
        add_code(code)
    if not ordered_codes and account.symbol:
        add_code(account.symbol)

    # 批量补全中文名称（单次本地 parquet 查表，耗时毫秒级）
    try:
        names = symbol_cache.name_map(market, ordered_codes[:500])
    except Exception:  # noqa: BLE001
        names = {}

    chart_symbols = [
        SimulationChartSymbol(
            symbol=code,
            name=(
                (pos_map[code].name if code in pos_map and pos_map[code].name != code else "")
                or names.get(code)
                or code
            ),
            position_quantity=pos_map[code].quantity if code in pos_map else 0.0,
            avg_price=pos_map[code].avg_price if code in pos_map else 0.0,
            last_price=pos_map[code].last_price if code in pos_map else 0.0,
            unrealized_pnl=pos_map[code].unrealized_pnl if code in pos_map else 0.0,
            order_count=order_counts.get(code, 0),
            target_weight=last_targets.get(code, 0.0),
        )
        for code in ordered_codes
    ]

    target_symbol = (symbol or "").strip() or (ordered_codes[0] if ordered_codes else "")
    if not target_symbol:
        return SimulationKlineResponse(
            account_id=account_id,
            market=market,
            symbol="",
            name="",
            period=effective_period,
            adjust=adjust,
            symbols=chart_symbols,
        )

    # 与仿真引擎保持同一取数口径（期货允许直接读本地 parquet，毫秒级且价格完全一致）
    bars: list[KlineBar] = []
    source = ""
    pos_name = pos_map[target_symbol].name if target_symbol in pos_map else ""
    resolved_name = (
        (pos_name if pos_name and pos_name != target_symbol else "")
        or names.get(target_symbol)
        or target_symbol
    )
    try:
        response = await market_service.kline(
            market,
            target_symbol,
            effective_period,
            limit=limit,
            adjust=adjust,
            allow_simulated=False,
            allow_local=True,
        )
        bars = list(response.bars)
        source = response.source
        if (
            resolved_name == target_symbol
            and response.name
            and response.name != target_symbol
            and not response.name.upper().startswith(f"{target_symbol.upper()}.")
        ):
            resolved_name = response.name
    except Exception as exc:  # noqa: BLE001 - 远程超时时兜底读本地历史（即使标记为过期）
        local_bars = get_store().read(
            market, target_symbol, effective_period, adjust, limit=limit
        )
        if not local_bars and adjust != "none":
            local_bars = get_store().read(
                market, target_symbol, effective_period, "none", limit=limit
            )
        if local_bars:
            bars = local_bars
            source = "local:parquet(fallback)"
        else:
            raise SimulationError(f"获取 {target_symbol} K 线失败：{exc}") from exc

    exact_times = {str(bar.time) for bar in bars}
    by_day: dict[str, str] = {}
    for bar in bars:
        by_day[str(bar.time)[:10]] = str(bar.time)

    unit = _quantity_unit(market)
    symbol_orders = [
        item for item in filled_orders if item.symbol.upper() == target_symbol.upper()
    ]
    symbol_orders.sort(key=lambda item: (item.signal_time or "", item.created_at, item.id))

    markers: list[SimulationTradeMarker] = []
    for item in symbol_orders:
        price = item.fill_price if item.fill_price > 0 else item.requested_price
        if price <= 0:
            continue
        raw_time = item.signal_time or (
            item.filled_at.isoformat(timespec="minutes")
            if item.filled_at
            else item.created_at.isoformat(timespec="minutes")
        )
        matched_time = _match_bar_time(
            raw_time,
            effective_period,
            bars,
            exact_times=exact_times,
            by_day=by_day,
        )
        markers.append(
            SimulationTradeMarker(
                order_id=item.id,
                order_ref=item.order_ref,
                symbol=item.symbol,
                side=item.side,
                time=matched_time,
                signal_time=raw_time,
                price=round(price, 6),
                quantity=round(abs(item.quantity), 6),
                unit=unit,
                notional=round(item.notional, 2),
                fee=round(item.fee, 2),
                realized_pnl=round(item.realized_pnl, 2),
                reason=item.reason,
            )
        )

    return SimulationKlineResponse(
        account_id=account_id,
        market=market,
        symbol=target_symbol,
        name=resolved_name,
        period=effective_period,
        adjust=adjust,
        source=source,
        bars=bars,
        markers=markers,
        symbols=chart_symbols,
    )
