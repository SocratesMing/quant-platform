"""回测接口：提交回测、查询结果、历史维护。

执行内核统一收敛到 ``services/backtest/runner.py``，
问答 Agent 与这里的 REST 接口共用同一条撮合 / 指标 / 持久化路径。
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session, http_error
from app.db.models import BacktestRun
from app.schemas.backtest import BacktestRequest, BacktestResult, BacktestRunSummary
from app.schemas.common import Page
from app.schemas.market import MarketKey, Period
from app.schemas.simulation import SimulationPublishRequest, SimulationPublishResponse
from app.schemas.strategy import StrategyVersionCreate
from app.services.backtest.jobs import backtest_jobs
from app.services.backtest.runner import execute, result_from_row
from app.services.backtest.submission import (
    BacktestNotFoundError,
    BacktestSubmissionError,
    build_backtest_spec,
)
from app.services.simulation import SimulationError, publish_from_backtest
from app.services.strategy.runtime import StrategyError, strategy_runtime

router = APIRouter(prefix="/backtests", tags=["回测"])


@router.post("", response_model=BacktestResult, summary="提交回测")
async def run_backtest(
    payload: BacktestRequest, session: AsyncSession = Depends(db_session)
) -> BacktestResult:
    try:
        spec = await build_backtest_spec(session, payload)
    except BacktestNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except BacktestSubmissionError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
    try:
        return await execute(session, spec)
    except StrategyError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"策略错误：{exc}"
        ) from exc
    except TimeoutError as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="策略执行超时"
        ) from exc
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc


@router.post(
    "/jobs",
    status_code=status.HTTP_202_ACCEPTED,
    summary="创建异步回测任务",
)
async def submit_backtest_job(
    payload: BacktestRequest,
    priority: int = Query(0, ge=-100, le=100),
) -> dict[str, object]:
    return await backtest_jobs.submit(payload, priority=priority)


@router.get("/jobs", summary="最近的回测任务")
async def list_backtest_jobs(limit: int = Query(30, ge=1, le=100)) -> list[dict[str, object]]:
    from app.services.backtest.jobs import list_jobs  # noqa: PLC0415

    return await list_jobs(limit)


@router.get("/jobs/{job_id}", summary="回测任务状态")
async def get_backtest_job(job_id: str) -> dict[str, object]:
    from app.services.backtest.jobs import get_job  # noqa: PLC0415

    job = await get_job(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="回测任务不存在")
    return job


@router.post("/jobs/{job_id}/cancel", summary="取消回测任务")
async def cancel_backtest_job(job_id: str) -> dict[str, object]:
    job = await backtest_jobs.cancel(job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="回测任务不存在")
    return job


@router.get("", response_model=Page[BacktestRunSummary], summary="回测历史")
async def list_backtests(
    strategy_id: int | None = None,
    factor_id: int | None = None,
    market: MarketKey | None = None,
    status_filter: str | None = Query(None, alias="status"),
    keyword: str | None = Query(None, description="按标的代码 / 名称模糊搜索"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    session: AsyncSession = Depends(db_session),
) -> Page[BacktestRunSummary]:
    stmt = select(BacktestRun)
    count_stmt = select(func.count(BacktestRun.id))
    conditions = []
    if strategy_id is not None:
        conditions.append(BacktestRun.strategy_id == strategy_id)
    if factor_id is not None:
        conditions.append(BacktestRun.factor_id == factor_id)
    if market is not None:
        conditions.append(BacktestRun.market == market.value)
    if status_filter:
        conditions.append(BacktestRun.status == status_filter)
    if keyword and keyword.strip():
        like = f"%{keyword.strip()}%"
        conditions.append(or_(BacktestRun.symbol.like(like), BacktestRun.name.like(like)))
    for condition in conditions:
        stmt = stmt.where(condition)
        count_stmt = count_stmt.where(condition)

    total = int((await session.execute(count_stmt)).scalar_one() or 0)
    rows = list(
        (
            await session.execute(
                stmt.order_by(BacktestRun.created_at.desc())
                .offset((page - 1) * page_size)
                .limit(page_size)
            )
        )
        .scalars()
        .all()
    )
    items = [
        BacktestRunSummary(
            run_id=row.id,
            name=row.name,
            strategy_id=row.strategy_id,
            factor_id=row.factor_id,
            strategy_version_no=row.strategy_version_no,
            engine=row.engine,
            market=MarketKey(row.market),
            symbol=row.symbol,
            period=Period(row.period),
            status=row.status,
            total_return=float((row.metrics or {}).get("total_return", 0.0)),
            sharpe_ratio=float((row.metrics or {}).get("sharpe_ratio", 0.0)),
            max_drawdown=float((row.metrics or {}).get("max_drawdown", 0.0)),
            trade_count=int((row.metrics or {}).get("trade_count", 0) or 0),
            duration_ms=row.duration_ms,
            created_at=row.created_at,
        )
        for row in rows
    ]
    return Page[BacktestRunSummary](total=total, page=page, page_size=page_size, items=items)


@router.post(
    "/{run_id}/publish-simulation",
    response_model=SimulationPublishResponse,
    summary="把回测结果发布到策略仿真运行中心",
)
async def publish_backtest_to_simulation(
    run_id: int,
    payload: SimulationPublishRequest,
    session: AsyncSession = Depends(db_session),
) -> SimulationPublishResponse:
    try:
        return await publish_from_backtest(session, run_id, payload)
    except SimulationError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/{run_id}", response_model=BacktestResult, summary="回测结果详情")
async def get_backtest(run_id: int, session: AsyncSession = Depends(db_session)) -> BacktestResult:
    row = await session.get(BacktestRun, run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="回测记录不存在")
    return result_from_row(row)


@router.delete("/{run_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除回测记录")
async def delete_backtest(run_id: int, session: AsyncSession = Depends(db_session)) -> None:
    row = await session.get(BacktestRun, run_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="回测记录不存在")
    await session.delete(row)
    await session.commit()


@router.post("/validate-code", response_model=dict, summary="快速校验策略代码")
async def validate_code(payload: StrategyVersionCreate) -> dict[str, object]:
    try:
        namespace = await asyncio.to_thread(strategy_runtime.load, payload.code)
    except StrategyError as exc:
        return {"ok": False, "message": str(exc), "errors": exc.errors}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": str(exc), "errors": [str(exc)]}
    return {
        "ok": True,
        "message": "代码校验通过",
        "param_specs": [spec.model_dump() for spec in namespace.param_specs],
    }
