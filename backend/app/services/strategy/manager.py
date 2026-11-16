"""策略生命周期管理：创建、保存版本、启停、归档、回滚。"""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import BacktestRun, Strategy, StrategyVersion
from app.schemas.strategy import (
    ParamSpec,
    StrategyCreate,
    StrategyDetail,
    StrategyUpdate,
    StrategyVersionCreate,
    StrategyVersionRead,
)
from app.services.strategy.runtime import StrategyError, strategy_runtime
from app.services.strategy.templates import TEMPLATES, build_strategy_code, get_template

VALID_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"running", "stopped", "archived"},
    "running": {"stopped", "error", "archived"},
    "stopped": {"running", "draft", "archived"},
    "error": {"stopped", "running", "archived"},
    "archived": {"draft", "stopped"},
}


class StrategyManagerError(RuntimeError):
    """策略管理层的业务异常。"""


async def list_strategies(
    session: AsyncSession,
    *,
    market: str | None = None,
    status: str | None = None,
    keyword: str | None = None,
    include_archived: bool = False,
    page: int = 1,
    page_size: int = 20,
) -> tuple[int, list[Strategy]]:
    stmt = select(Strategy)
    count_stmt = select(func.count(Strategy.id))
    conditions = []
    if market:
        conditions.append(Strategy.market == market)
    if status:
        conditions.append(Strategy.status == status)
    if not include_archived:
        conditions.append(Strategy.archived.is_(False))
    if keyword:
        pattern = f"%{keyword.strip()}%"
        conditions.append(Strategy.name.ilike(pattern) | Strategy.description.ilike(pattern))
    for condition in conditions:
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)

    total = int((await session.execute(count_stmt)).scalar_one() or 0)
    stmt = stmt.order_by(Strategy.updated_at.desc()).offset((page - 1) * page_size).limit(page_size)
    items = list((await session.execute(stmt)).scalars().all())
    return total, items


async def get_strategy(session: AsyncSession, strategy_id: int) -> Strategy | None:
    stmt = (
        select(Strategy)
        .where(Strategy.id == strategy_id)
        .options(selectinload(Strategy.versions))
    )
    return (await session.execute(stmt)).scalars().first()


async def get_strategy_by_name(session: AsyncSession, name: str) -> Strategy | None:
    stmt = select(Strategy).where(Strategy.name == name).options(selectinload(Strategy.versions))
    return (await session.execute(stmt)).scalars().first()


async def create_strategy(session: AsyncSession, payload: StrategyCreate) -> Strategy:
    if await get_strategy_by_name(session, payload.name):
        raise StrategyManagerError(f"策略名称「{payload.name}」已存在")

    template = get_template(payload.template or "dual_ma") or {}
    code = build_strategy_code(payload.template, payload.code)
    params = dict(payload.params) or _template_defaults(code)

    strategy = Strategy(
        name=payload.name,
        description=payload.description or str(template.get("description", "")),
        market=(payload.market or MarketKeyValue(template.get("market"))).value
        if hasattr(payload.market, "value")
        else str(template.get("market", "a_share")),
        symbol=payload.symbol or str(template.get("symbol", "")),
        period=payload.period.value if hasattr(payload.period, "value") else str(template.get("period", "1d")),
        tags=payload.tags or list(template.get("tags", [])),
        params=params,
        status="draft",
    )
    session.add(strategy)
    await session.flush()
    await add_version(session, strategy, StrategyVersionCreate(code=code, params=params, note="初始版本"))
    await session.commit()
    await session.refresh(strategy)
    return strategy


def MarketKeyValue(raw: Any) -> Any:  # noqa: N802 - 保持与枚举一致的调用风格
    from app.schemas.market import MarketKey  # noqa: PLC0415

    try:
        return MarketKey(raw or "a_share")
    except ValueError:
        return MarketKey.A_SHARE


def _template_defaults(code: str) -> dict[str, Any]:
    try:
        namespace = strategy_runtime.load(code)
    except StrategyError:
        return {}
    return strategy_runtime.default_params(namespace.param_specs)


async def update_strategy(
    session: AsyncSession, strategy: Strategy, payload: StrategyUpdate
) -> Strategy:
    data = payload.model_dump(exclude_unset=True, exclude_none=True)
    if "market" in data and hasattr(data["market"], "value"):
        data["market"] = data["market"].value
    if "period" in data and hasattr(data["period"], "value"):
        data["period"] = data["period"].value
    if "status" in data and data["status"] != strategy.status:
        ensure_transition(strategy.status, data["status"])
        strategy.archived = data["status"] == "archived"
    for key, value in data.items():
        setattr(strategy, key, value)
    await session.commit()
    await session.refresh(strategy)
    return strategy


def ensure_transition(current: str, target: str) -> None:
    if current == target:
        return
    allowed = VALID_TRANSITIONS.get(current, set())
    if target not in allowed:
        raise StrategyManagerError(f"不允许的状态流转：{current} → {target}")


async def add_version(
    session: AsyncSession, strategy: Strategy, payload: StrategyVersionCreate
) -> StrategyVersion:
    namespace = strategy_runtime.load(payload.code)  # 保存前先校验代码
    params = payload.params or strategy_runtime.default_params(namespace.param_specs)
    version = StrategyVersion(
        strategy_id=strategy.id,
        version_no=strategy.latest_version + 1,
        code=payload.code,
        params=params,
        note=payload.note or f"版本 {strategy.latest_version + 1}",
    )
    strategy.latest_version = version.version_no
    strategy.params = params
    session.add(version)
    await session.flush()
    return version


async def save_version(
    session: AsyncSession, strategy: Strategy, payload: StrategyVersionCreate
) -> Strategy:
    await add_version(session, strategy, payload)
    await session.commit()
    await session.refresh(strategy)
    return strategy


async def rollback(session: AsyncSession, strategy: Strategy, version_no: int) -> Strategy:
    version = next((item for item in strategy.versions if item.version_no == version_no), None)
    if version is None:
        raise StrategyManagerError(f"版本 v{version_no} 不存在")
    await add_version(
        session,
        strategy,
        StrategyVersionCreate(code=version.code, params=version.params, note=f"回滚自 v{version_no}"),
    )
    await session.commit()
    await session.refresh(strategy)
    return strategy


async def set_status(session: AsyncSession, strategy: Strategy, status: str) -> Strategy:
    ensure_transition(strategy.status, status)
    strategy.status = status
    strategy.archived = status == "archived"
    await session.commit()
    await session.refresh(strategy)
    return strategy


async def delete_strategy(session: AsyncSession, strategy: Strategy) -> None:
    await session.delete(strategy)
    await session.commit()


async def latest_run(session: AsyncSession, strategy_id: int) -> BacktestRun | None:
    stmt = (
        select(BacktestRun)
        .where(BacktestRun.strategy_id == strategy_id)
        .order_by(BacktestRun.created_at.desc())
        .limit(1)
    )
    return (await session.execute(stmt)).scalars().first()


async def run_count(session: AsyncSession, strategy_id: int) -> int:
    stmt = select(func.count(BacktestRun.id)).where(BacktestRun.strategy_id == strategy_id)
    return int((await session.execute(stmt)).scalar_one() or 0)


async def to_detail(session: AsyncSession, strategy: Strategy) -> StrategyDetail:
    versions = sorted(strategy.versions, key=lambda item: item.version_no, reverse=True)
    latest_code = versions[0].code if versions else ""
    param_specs: list[ParamSpec] = []
    if latest_code:
        try:
            param_specs = strategy_runtime.load(latest_code).param_specs
        except StrategyError:
            param_specs = []
    last = await latest_run(session, strategy.id)
    return StrategyDetail(
        id=strategy.id,
        name=strategy.name,
        description=strategy.description,
        market=strategy.market,
        symbol=strategy.symbol,
        period=strategy.period,
        status=strategy.status,
        tags=list(strategy.tags or []),
        params=dict(strategy.params or {}),
        latest_version=strategy.latest_version,
        archived=strategy.archived,
        created_at=strategy.created_at,
        updated_at=strategy.updated_at,
        code=latest_code,
        param_specs=param_specs,
        versions=[
            StrategyVersionRead(
                id=item.id,
                version_no=item.version_no,
                code=item.code,
                params=dict(item.params or {}),
                note=item.note,
                created_at=item.created_at,
            )
            for item in versions
        ],
        run_count=await run_count(session, strategy.id),
        last_run_at=last.created_at if last else None,
    )


def template_list() -> list[dict[str, Any]]:
    return [
        {
            "key": key,
            "name": value["name"],
            "description": value["description"],
            "market": value["market"],
            "symbol": value["symbol"],
            "period": value["period"],
            "tags": list(value["tags"]),
            "code": value["code"],
        }
        for key, value in TEMPLATES.items()
    ]
