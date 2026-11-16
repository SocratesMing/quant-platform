"""策略面板与策略管理接口。"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import db_session, http_error
from app.core.config import BASE_DIR, settings
from app.core.logging import logger
from app.schemas.common import Page
from app.schemas.market import MarketKey, Period
from app.schemas.strategy import (
    DebugRequest,
    DebugResult,
    EditorOption,
    ParamSpec,
    StrategyAnalyzeRequest,
    StrategyAnalyzeResponse,
    StrategyCreate,
    StrategyDetail,
    StrategyFileContent,
    StrategyFileEntry,
    StrategyFileWrite,
    StrategyRead,
    StrategyUpdate,
    StrategyVersionCreate,
    StrategyVersionRead,
    StrategyWorkspace,
    WorkspaceOpenRequest,
    WorkspaceOpenResult,
)
from app.services.backtest.loader import load_bars
from app.services.notify import dispatch_signal
from app.services.strategy import manager, workspace
from app.services.strategy.analysis import analyze_strategy
from app.services.strategy.runtime import StrategyError, strategy_runtime
from app.services.strategy.templates import TEMPLATES

router = APIRouter(prefix="/strategies", tags=["策略管理"])


async def _load(session: AsyncSession, strategy_id: int) -> Any:
    strategy = await manager.get_strategy(session, strategy_id)
    if strategy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="策略不存在")
    return strategy


async def _sync_workspace(strategy: Any, *, full: bool = True) -> None:
    """把策略同步到它自己的工作目录（best-effort，失败不影响主流程）。"""
    try:
        item = workspace.snapshot(strategy)
        action = workspace.sync_versions if full else workspace.sync_meta
        await asyncio.to_thread(action, item)
    except Exception as exc:  # noqa: BLE001
        logger.warning("策略工作目录同步失败：{}", exc)


@router.get("/templates", summary="内置策略模板")
async def list_templates() -> list[dict[str, object]]:
    return manager.template_list()


@router.get("", response_model=Page[StrategyRead], summary="策略列表")
async def list_strategies(
    market: MarketKey | None = None,
    status_filter: str | None = Query(None, alias="status"),
    keyword: str | None = None,
    include_archived: bool = False,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    session: AsyncSession = Depends(db_session),
) -> Page[StrategyRead]:
    total, items = await manager.list_strategies(
        session,
        market=market.value if market else None,
        status=status_filter,
        keyword=keyword,
        include_archived=include_archived,
        page=page,
        page_size=page_size,
    )
    return Page[StrategyRead](
        total=total,
        page=page,
        page_size=page_size,
        items=[StrategyRead.model_validate(item) for item in items],
    )


@router.post("", response_model=StrategyDetail, status_code=status.HTTP_201_CREATED, summary="创建策略")
async def create_strategy(
    payload: StrategyCreate, session: AsyncSession = Depends(db_session)
) -> StrategyDetail:
    try:
        if payload.template and payload.template in TEMPLATES:
            template = TEMPLATES[payload.template]
            # 模板自带市场/品种/周期，未显式指定时以模板为准
            payload.market = MarketKey(template["market"])
            payload.symbol = payload.symbol or str(template["symbol"])
            payload.period = Period(template["period"])
        strategy = await manager.create_strategy(session, payload)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
    fresh = await manager.get_strategy(session, strategy.id)
    assert fresh is not None
    await _sync_workspace(fresh)
    return await manager.to_detail(session, fresh)


@router.get("/{strategy_id}", response_model=StrategyDetail, summary="策略详情（含最新代码与版本）")
async def get_strategy(strategy_id: int, session: AsyncSession = Depends(db_session)) -> StrategyDetail:
    strategy = await manager.get_strategy(session, strategy_id)
    if strategy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="策略不存在")
    return await manager.to_detail(session, strategy)


@router.patch("/{strategy_id}", response_model=StrategyDetail, summary="更新策略元信息")
async def update_strategy(
    strategy_id: int, payload: StrategyUpdate, session: AsyncSession = Depends(db_session)
) -> StrategyDetail:
    strategy = await manager.get_strategy(session, strategy_id)
    if strategy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="策略不存在")
    try:
        await manager.update_strategy(session, strategy, payload)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
    fresh = await manager.get_strategy(session, strategy_id)
    assert fresh is not None
    await _sync_workspace(fresh, full=False)
    return await manager.to_detail(session, fresh)


@router.delete("/{strategy_id}", status_code=status.HTTP_204_NO_CONTENT, summary="删除策略")
async def delete_strategy(strategy_id: int, session: AsyncSession = Depends(db_session)) -> None:
    strategy = await manager.get_strategy(session, strategy_id)
    if strategy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="策略不存在")
    await asyncio.to_thread(workspace.archive, workspace.snapshot(strategy))
    await manager.delete_strategy(session, strategy)


@router.get("/{strategy_id}/versions", response_model=list[StrategyVersionRead], summary="版本历史")
async def list_versions(
    strategy_id: int, session: AsyncSession = Depends(db_session)
) -> list[StrategyVersionRead]:
    strategy = await manager.get_strategy(session, strategy_id)
    if strategy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="策略不存在")
    return (await manager.to_detail(session, strategy)).versions


@router.post("/{strategy_id}/versions", response_model=StrategyDetail, summary="保存新版本")
async def create_version(
    strategy_id: int,
    payload: StrategyVersionCreate,
    session: AsyncSession = Depends(db_session),
) -> StrategyDetail:
    strategy = await manager.get_strategy(session, strategy_id)
    if strategy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="策略不存在")
    try:
        await manager.save_version(session, strategy, payload)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
    fresh = await manager.get_strategy(session, strategy_id)
    assert fresh is not None
    await _sync_workspace(fresh)
    return await manager.to_detail(session, fresh)


@router.post(
    "/{strategy_id}/versions/{version_no}/rollback",
    response_model=StrategyDetail,
    summary="回滚到指定版本",
)
async def rollback_version(
    strategy_id: int, version_no: int, session: AsyncSession = Depends(db_session)
) -> StrategyDetail:
    strategy = await manager.get_strategy(session, strategy_id)
    if strategy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="策略不存在")
    try:
        await manager.rollback(session, strategy, version_no)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
    fresh = await manager.get_strategy(session, strategy_id)
    assert fresh is not None
    await _sync_workspace(fresh)
    return await manager.to_detail(session, fresh)


@router.post("/{strategy_id}/actions/{action}", response_model=StrategyDetail, summary="启停 / 归档")
async def strategy_action(
    strategy_id: int,
    action: str,
    session: AsyncSession = Depends(db_session),
) -> StrategyDetail:
    mapping = {"start": "running", "stop": "stopped", "archive": "archived", "restore": "draft"}
    target = mapping.get(action)
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"未知操作 {action}，可选：{', '.join(mapping)}",
        )
    strategy = await manager.get_strategy(session, strategy_id)
    if strategy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="策略不存在")
    try:
        await manager.set_status(session, strategy, target)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
    fresh = await manager.get_strategy(session, strategy_id)
    assert fresh is not None
    await _sync_workspace(fresh, full=False)
    return await manager.to_detail(session, fresh)


@router.post("/{strategy_id}/debug", response_model=DebugResult, summary="代码调试 + 信号预览")
async def debug_strategy(
    strategy_id: int,
    payload: DebugRequest,
    session: AsyncSession = Depends(db_session),
) -> DebugResult:
    strategy = await manager.get_strategy(session, strategy_id)
    if strategy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="策略不存在")
    detail = await manager.to_detail(session, strategy)

    code = payload.code or detail.code
    if not code.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="策略代码为空")
    market = payload.market or detail.market
    symbol = payload.symbol or detail.symbol
    period = payload.period or detail.period
    params = {**detail.params, **payload.params}

    try:
        frame, response = await load_bars(market, symbol, period, limit=payload.limit, adjust="qfq")
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
    if frame.empty:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="行情数据为空，无法调试")

    try:
        outcome = await asyncio.wait_for(
            asyncio.to_thread(strategy_runtime.debug, code, frame, params, payload.preview_bars),
            timeout=settings.strategy_exec_timeout,
        )
    except StrategyError as exc:
        return DebugResult(ok=False, message=str(exc), errors=exc.errors)
    except TimeoutError as exc:
        return DebugResult(
            ok=False, message=f"执行超时（>{settings.strategy_exec_timeout}s）", errors=[str(exc)]
        )
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc

    saved_version: int | None = None
    if payload.persist and payload.code:
        try:
            await manager.save_version(
                session,
                strategy,
                StrategyVersionCreate(code=payload.code, params=params, note="调试保存"),
            )
            fresh = await manager.get_strategy(session, strategy_id)
            saved_version = fresh.latest_version if fresh else None
            if fresh is not None:
                await _sync_workspace(fresh)
        except Exception as exc:  # noqa: BLE001
            raise http_error(exc) from exc

    await _record_debug_log(
        strategy,
        code=code,
        market=market,
        symbol=symbol,
        period=period,
        params=params,
        outcome=outcome,
        saved_version=saved_version,
    )
    notification = None
    if settings.notify_enabled and strategy.status == "running" and outcome.get("signals"):
        latest = outcome["signals"][-1]
        target_position = int(latest["signal"] if isinstance(latest, dict) else latest.signal)
        signal_time = latest["time"] if isinstance(latest, dict) else latest.time
        signal_price = latest["price"] if isinstance(latest, dict) else latest.price
        try:
            notification = await dispatch_signal(
                session,
                strategy_id=strategy.id,
                strategy_name=strategy.name,
                market=market,
                symbol=symbol,
                period=period,
                target_position=target_position,
                price=float(signal_price) if signal_price is not None else None,
                signal_time=str(signal_time),
                extra=params,
            )
        except Exception as exc:  # noqa: BLE001 - notification failure must not fail debug
            logger.warning("策略调试通知发送失败 strategy_id={}：{}", strategy.id, exc)
    return DebugResult(
        ok=True,
        message=f"执行成功（{len(frame)} 根 K 线，数据源 {response.source}）",
        errors=[],
        metrics=outcome["metrics"],
        signals=outcome["signals"],
        tail_equity=outcome["tail_equity"],
        param_specs=outcome["param_specs"],
        saved_version=saved_version,
        notification=notification,
        elapsed_ms=outcome["elapsed_ms"],
    )


async def _record_debug_log(
    strategy: Any,
    *,
    code: str,
    market: str,
    symbol: str,
    period: str,
    params: dict[str, Any],
    outcome: dict[str, Any],
    saved_version: int | None,
) -> None:
    """调试输出追加到 logs/debug.log，方便对着目录排错。"""
    metrics = outcome.get("metrics") or {}
    lines = [
        f"标的：{market}/{symbol} · {period}",
        f"参数：{json.dumps(params, ensure_ascii=False)}",
        "指标：" + ", ".join(f"{key}={value}" for key, value in sorted(metrics.items())),
        f"耗时：{outcome.get('elapsed_ms', 0)} ms"
        + (f" · 已保存为 v{saved_version}" if saved_version else ""),
        f"代码长度：{len(code)} 字符",
    ]
    try:
        item = workspace.snapshot(strategy)
        await asyncio.to_thread(workspace.append_debug_log, item, lines)
    except Exception as exc:  # noqa: BLE001
        logger.warning("写调试日志失败：{}", exc)


@router.get("/{strategy_id}/workspace", response_model=StrategyWorkspace, summary="策略工作目录")
async def get_strategy_workspace(
    strategy_id: int, session: AsyncSession = Depends(db_session)
) -> StrategyWorkspace:
    """策略自己的目录：文件清单 + 可用的编辑器（策略面板左侧目录树的数据源）。"""
    strategy = await _load(session, strategy_id)
    item = workspace.snapshot(strategy)
    root = await asyncio.to_thread(workspace.sync_versions, item)
    return await _workspace_view(item, root)


async def _workspace_view(item: Any, root: Path) -> StrategyWorkspace:
    entries = await asyncio.to_thread(workspace.list_entries, root)
    try:
        relative = root.resolve().relative_to(BASE_DIR).as_posix()
    except ValueError:  # pragma: no cover - 目录被改到 backend 之外
        relative = str(root)
    return StrategyWorkspace(
        strategy_id=item.id,
        name=item.name,
        root=str(root),
        relative_root=relative,
        directory=workspace.directory_name(item),
        exists=root.exists(),
        entries=[StrategyFileEntry(**entry) for entry in entries],
        editors=[EditorOption(**editor) for editor in workspace.editor_catalog()],
        default_editor=workspace.default_editor(),
        editable_files=list(workspace.EDITABLE_FILES),
        updated_at=datetime.fromtimestamp(root.stat().st_mtime) if root.exists() else None,
    )


@router.get(
    "/{strategy_id}/workspace/file",
    response_model=StrategyFileContent,
    summary="读取策略目录里的文件",
)
async def read_workspace_file(
    strategy_id: int,
    path: str = Query(..., description="策略目录内的相对路径，例如 strategy.py / versions/v1.py"),
    session: AsyncSession = Depends(db_session),
) -> StrategyFileContent:
    strategy = await _load(session, strategy_id)
    try:
        data = await asyncio.to_thread(workspace.read_file, workspace.snapshot(strategy), path)
    except workspace.WorkspaceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return StrategyFileContent(**data)


@router.put(
    "/{strategy_id}/workspace/file",
    response_model=StrategyFileContent,
    summary="保存策略目录里的文件（strategy.py 保存即生成新版本）",
)
async def write_workspace_file(
    strategy_id: int,
    payload: StrategyFileWrite,
    session: AsyncSession = Depends(db_session),
) -> StrategyFileContent:
    strategy = await _load(session, strategy_id)
    relative = payload.path.strip().replace("\\", "/")
    if relative in workspace.EDITABLE_FILES:
        if not payload.content.strip():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="策略代码不能为空")
        try:
            await manager.save_version(
                session,
                strategy,
                StrategyVersionCreate(
                    code=payload.content,
                    note=payload.note or "面板编辑保存",
                ),
            )
        except Exception as exc:  # noqa: BLE001
            raise http_error(exc) from exc
        fresh = await _load(session, strategy_id)
        await _sync_workspace(fresh)
        data = await asyncio.to_thread(workspace.read_file, workspace.snapshot(fresh), relative)
        return StrategyFileContent(**data)
    try:
        data = await asyncio.to_thread(
            workspace.write_file, workspace.snapshot(strategy), payload.path, payload.content
        )
    except workspace.WorkspaceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return StrategyFileContent(**data)


@router.post(
    "/{strategy_id}/workspace/open",
    response_model=WorkspaceOpenResult,
    summary="用编辑器打开策略目录",
)
async def open_workspace(
    strategy_id: int,
    payload: WorkspaceOpenRequest | None = None,
    launch: bool = Query(True, description="false=只返回将要执行的命令，不真正启动程序（预览 / 测试用）"),
    session: AsyncSession = Depends(db_session),
) -> WorkspaceOpenResult:
    strategy = await _load(session, strategy_id)
    try:
        result = await asyncio.to_thread(
            workspace.open_in_editor,
            workspace.snapshot(strategy),
            editor=(payload.editor if payload else None),
            relative=(payload.path if payload else None),
            launch=launch,
        )
    except workspace.WorkspaceError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    return WorkspaceOpenResult(**result)


@router.post("/validate", response_model=list[ParamSpec], summary="校验策略代码并返回参数表")
async def validate_code(payload: StrategyVersionCreate) -> list[ParamSpec]:
    try:
        namespace = await asyncio.to_thread(strategy_runtime.load, payload.code)
    except Exception as exc:  # noqa: BLE001
        raise http_error(exc) from exc
    return namespace.param_specs


@router.post(
    "/analyze",
    response_model=StrategyAnalyzeResponse,
    summary="静态分析策略代码并返回编辑器诊断",
)
async def analyze_code(payload: StrategyAnalyzeRequest) -> StrategyAnalyzeResponse:
    return await asyncio.to_thread(analyze_strategy, payload.code)
