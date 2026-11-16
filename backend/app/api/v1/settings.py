"""设置页接口：读取 / 保存加密配置，并做连通性自检。"""

from __future__ import annotations

import time

from fastapi import APIRouter, HTTPException, status

from app.schemas.appconfig import (
    SettingsTestRequest,
    SettingsTestResult,
    SettingsUpdate,
    SettingsView,
)
from app.services.appconfig import app_config
from app.services.appconfig.store import ConfigError

router = APIRouter(prefix="/settings", tags=["设置"])


@router.get("", response_model=SettingsView, summary="读取配置（敏感项以掩码返回）")
async def read_settings() -> SettingsView:
    return SettingsView.model_validate(app_config.view())


@router.put("", response_model=SettingsView, summary="保存配置并立即生效")
async def update_settings(payload: SettingsUpdate) -> SettingsView:
    try:
        view = app_config.update(payload.values, payload.clear)
    except ConfigError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    return SettingsView.model_validate(view)


@router.post("/test", response_model=SettingsTestResult, summary="连通性自检")
async def test_settings(payload: SettingsTestRequest) -> SettingsTestResult:
    from app.services.appconfig.probe import probe  # noqa: PLC0415

    started = time.perf_counter()
    ok, message, detail = await probe(payload.target, market=payload.market, symbol=payload.symbol)
    return SettingsTestResult(
        target=payload.target,
        ok=ok,
        message=message,
        elapsed_ms=round((time.perf_counter() - started) * 1000, 2),
        detail=detail,
    )
