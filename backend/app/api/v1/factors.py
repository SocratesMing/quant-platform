"""自定义因子接口：定义 CRUD、因子预览与信号回测。"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session, http_error
from app.db.models import BacktestRun, Factor
from app.schemas.backtest import BacktestResult
from app.schemas.factor import (
    FactorBacktestRequest,
    FactorCreate,
    FactorPreview,
    FactorPreviewRequest,
    FactorRead,
    FactorUpdate,
)
from app.services.factor import FactorError, validate_expression
from app.services.factor.backtest import preview_saved_factor, run_factor_backtest

router = APIRouter(prefix="/factors", tags=["因子"])


async def _get_factor(factor_id: int, session: AsyncSession) -> Factor:
    row = await session.get(Factor, factor_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="因子不存在")
    return row


async def _ensure_unique_name(
    session: AsyncSession,
    name: str,
    *,
    exclude_id: int | None = None,
) -> None:
    stmt = select(Factor.id).where(Factor.name == name)
    if exclude_id is not None:
        stmt = stmt.where(Factor.id != exclude_id)
    if (await session.execute(stmt)).scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="因子名称已存在")


def _validated(payload: FactorCreate | FactorUpdate) -> None:
    try:
        validate_expression(payload.expression)
    except FactorError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc


@router.get("", response_model=list[FactorRead], summary="因子列表")
async def list_factors(
    session: AsyncSession = Depends(db_session),
) -> list[FactorRead]:
    rows = list(
        (
            await session.execute(
                select(Factor).order_by(Factor.updated_at.desc(), Factor.id.desc())
            )
        )
        .scalars()
        .all()
    )
    return [FactorRead.model_validate(row) for row in rows]


@router.post(
    "",
    response_model=FactorRead,
    status_code=status.HTTP_201_CREATED,
    summary="创建自定义因子",
)
async def create_factor(
    payload: FactorCreate,
    session: AsyncSession = Depends(db_session),
) -> FactorRead:
    _validated(payload)
    await _ensure_unique_name(session, payload.name)
    row = Factor(**payload.model_dump())
    session.add(row)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="因子名称已存在") from exc
    await session.refresh(row)
    return FactorRead.model_validate(row)


@router.get("/{factor_id}", response_model=FactorRead, summary="因子详情")
async def get_factor(
    factor_id: int,
    session: AsyncSession = Depends(db_session),
) -> FactorRead:
    return FactorRead.model_validate(await _get_factor(factor_id, session))


@router.put("/{factor_id}", response_model=FactorRead, summary="更新因子")
async def update_factor(
    factor_id: int,
    payload: FactorUpdate,
    session: AsyncSession = Depends(db_session),
) -> FactorRead:
    _validated(payload)
    row = await _get_factor(factor_id, session)
    await _ensure_unique_name(session, payload.name, exclude_id=factor_id)
    for key, value in payload.model_dump().items():
        setattr(row, key, value)
    try:
        await session.commit()
    except IntegrityError as exc:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="因子名称已存在") from exc
    await session.refresh(row)
    return FactorRead.model_validate(row)


@router.delete(
    "/{factor_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="删除因子",
)
async def delete_factor(
    factor_id: int,
    session: AsyncSession = Depends(db_session),
) -> None:
    row = await _get_factor(factor_id, session)
    # 兼容早期 SQLite 表在 ALTER TABLE 后没有外键动作的情况，保留历史回测。
    await session.execute(
        update(BacktestRun).where(BacktestRun.factor_id == factor_id).values(factor_id=None)
    )
    await session.delete(row)
    await session.commit()


@router.post("/{factor_id}/preview", response_model=FactorPreview, summary="预览因子值")
async def preview_factor(
    factor_id: int,
    payload: FactorPreviewRequest,
    session: AsyncSession = Depends(db_session),
) -> FactorPreview:
    row = await _get_factor(factor_id, session)
    try:
        return await preview_saved_factor(row, payload)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc


@router.post(
    "/{factor_id}/backtest",
    response_model=BacktestResult,
    summary="按因子信号回测",
)
async def backtest_factor(
    factor_id: int,
    payload: FactorBacktestRequest,
    session: AsyncSession = Depends(db_session),
) -> BacktestResult:
    row = await _get_factor(factor_id, session)
    try:
        return await run_factor_backtest(session, row, payload)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
