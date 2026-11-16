"""A 股市场全景接口：指数 / 涨停板 / 资金 / 板块 / 个股详情。"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, status

from app.services.market.ashare import (
    breadth,
    fund_flow_detail,
    index_detail,
    sector_detail,
    snapshot,
)
from app.services.market.index_cons import index_constituents
from app.services.market.stock_detail import stock_detail

router = APIRouter(prefix="/ashare", tags=["A股市场全景"])


@router.get("/overview", summary="A 股行情总览（指数 / 涨停 / 资金 / 板块）")
async def overview(
    limit_up_limit: int = Query(60, ge=1, le=300),
    sector_limit: int = Query(40, ge=1, le=200),
) -> dict[str, object]:
    try:
        return await snapshot(limit_up_limit=limit_up_limit, sector_limit=sector_limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"A 股行情获取失败：{exc}"
        ) from exc


@router.get("/index/{code}", summary="指数详情（快照 + 日线历史）")
async def index(code: str, limit: int = Query(500, ge=30, le=5000)) -> dict[str, object]:
    try:
        return await index_detail(code, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"指数详情获取失败：{exc}"
        ) from exc


@router.get("/index/{code}/constituents", summary="指数成分股（权重 + 近 5 / 10 日涨跌幅）")
async def constituents(
    code: str,
    limit: int = Query(0, ge=0, le=1000, description="0 表示返回全部成分股"),
) -> dict[str, object]:
    try:
        return await index_constituents(code, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"指数成分股获取失败：{exc}"
        ) from exc


@router.get("/stock/{symbol}", summary="个股详情（公司简况 / 财务信息 / 资金流入流出）")
async def stock(symbol: str) -> dict[str, object]:
    try:
        return await stock_detail(symbol)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"个股详情获取失败：{exc}"
        ) from exc


@router.get("/sector", summary="板块详情（板块概况 + 成分股）")
async def sector(
    code: str = Query("", description="板块代码，新浪 label（如 hangye_ZA03）或板块名称"),
    name: str = Query("", description="板块名称，用于展示与反查代码"),
    limit: int = Query(200, ge=1, le=500),
) -> dict[str, object]:
    if not code and not name:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="code 与 name 至少提供一个"
        )
    try:
        return await sector_detail(code=code, name=name, limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"板块详情获取失败：{exc}"
        ) from exc


@router.get("/breadth", summary="涨跌分布详情（活跃度 + 涨停 / 跌停股池）")
async def breadth_detail(limit: int = Query(200, ge=1, le=500)) -> dict[str, object]:
    try:
        return await breadth(limit=limit)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"涨跌分布获取失败：{exc}"
        ) from exc


@router.get("/fund-flow", summary="资金流详情（最新明细 + 历史序列）")
async def fund_flow(days: int = Query(30, ge=1, le=120)) -> dict[str, object]:
    try:
        return await fund_flow_detail(days=days)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=f"资金流详情获取失败：{exc}"
        ) from exc
