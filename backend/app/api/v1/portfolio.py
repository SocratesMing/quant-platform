"""手工持仓表读写接口。

信号推送通过同一份 ``backend/data/portfolio_holdings.json`` 计算浮盈，
因此这里只做简单的整表读取 / 覆盖保存。
"""

from __future__ import annotations

from fastapi import APIRouter

from app.schemas.portfolio import HoldingIn, HoldingsPayload, HoldingsResponse
from app.services.portfolio import holdings as holding_store

router = APIRouter(prefix="/portfolio", tags=["持仓"])


def _to_response(items: list[holding_store.Holding]) -> HoldingsResponse:
    return HoldingsResponse(
        holdings=[HoldingIn(**item.to_dict()) for item in items],
        file=str(holding_store.HOLDINGS_FILE),
    )


@router.get("/holdings", response_model=HoldingsResponse, summary="读取手工持仓表")
def get_holdings() -> HoldingsResponse:
    return _to_response(holding_store.load_holdings())


@router.put("/holdings", response_model=HoldingsResponse, summary="覆盖保存手工持仓表")
def put_holdings(payload: HoldingsPayload) -> HoldingsResponse:
    items = [
        holding_store.Holding(
            symbol=item.symbol,
            name=item.name,
            side=item.side,
            quantity=item.quantity,
            cost_price=item.cost_price,
            reference_price=item.reference_price,
            note=item.note,
            updated_at=item.updated_at,
        )
        for item in payload.holdings
    ]
    return _to_response(holding_store.save_holdings(items))
