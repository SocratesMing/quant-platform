"""因子定义、预览和回测的 API 闭环。"""

from __future__ import annotations

import uuid

import httpx
import numpy as np
import pandas as pd
import pytest

from app.db.session import init_db
from app.main import app

BASE = "http://test/api/v1"


@pytest.fixture(autouse=True)
async def _database() -> None:
    await init_db()


@pytest.fixture
async def client() -> httpx.AsyncClient:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, timeout=120.0) as http:
        yield http


def _payload() -> dict:
    return {
        "name": f"测试动量-{uuid.uuid4().hex[:8]}",
        "description": "close / shift(20) - 1",
        "expression": "close / close.shift(20) - 1",
        "method": "zscore",
        "market": "a_share",
        "symbol": "000001",
        "period": "1d",
        "adjust": "qfq",
        "window": 40,
        "long_threshold": 0.8,
        "short_threshold": -0.8,
        "allow_short": False,
        "bars": 180,
        "tags": ["动量"],
    }


def test_factor_expression_blocks_object_escape() -> None:
    from app.services.factor import FactorError, validate_expression

    with pytest.raises(FactorError):
        validate_expression("close.__class__")
    with pytest.raises(FactorError):
        validate_expression("__import__('os').system('echo unsafe')")
    assert validate_expression("close.rolling(20).mean()") == "close.rolling(20).mean()"


def test_factor_expression_uses_talib_sma() -> None:
    """缺失 TA-Lib 上下文时表达式失败；接入后应与独立均线计算一致。"""
    from app.services.factor.engine import evaluate_expression

    frame = pd.DataFrame({"close": np.arange(1.0, 41.0)})
    actual = evaluate_expression(
        frame,
        "talib.SMA(close.to_numpy(), timeperiod=5)",
    )
    expected = frame["close"].rolling(5).mean()

    assert actual.index.equals(frame.index)
    np.testing.assert_allclose(actual.to_numpy(), expected.to_numpy(), equal_nan=True)


def test_factor_expression_rejects_unknown_talib_attributes() -> None:
    from app.services.factor import FactorError, validate_expression

    with pytest.raises(FactorError):
        validate_expression("talib.abstract(close.to_numpy())")
    with pytest.raises(FactorError):
        validate_expression("talib.SMA.__call__(close.to_numpy())")


async def test_factor_api_accepts_talib_expression_and_previews(
    client: httpx.AsyncClient,
) -> None:
    created = await client.post(
        "/factors",
        json={
            **_payload(),
            "name": f"测试RSI-{uuid.uuid4().hex[:8]}",
            "description": "TA-Lib RSI 14",
            "expression": "talib.RSI(close.to_numpy(), timeperiod=14)",
            "window": 60,
        },
    )
    assert created.status_code == 201, created.text
    factor = created.json()
    try:
        preview = await client.post(
            f"/factors/{factor['id']}/preview",
            json={"bars": 180},
        )
        assert preview.status_code == 200, preview.text
        body = preview.json()
        assert body["expression"] == "talib.RSI(close.to_numpy(), timeperiod=14)"
        assert body["stats"]["valid_points"] > 0
    finally:
        await client.delete(f"/factors/{factor['id']}")


async def test_factor_crud_preview_and_backtest(client: httpx.AsyncClient) -> None:
    created = await client.post("/factors", json=_payload())
    assert created.status_code == 201
    factor = created.json()
    factor_id = factor["id"]
    assert factor["method"] == "zscore"

    preview = (await client.post(f"/factors/{factor_id}/preview", json={"bars": 180})).json()
    assert preview["factor_id"] == factor_id
    assert preview["bars"] == 180
    assert preview["stats"]["valid_points"] > 0
    assert len(preview["points"]) == 180

    started = await client.post(
        f"/factors/{factor_id}/backtest",
        json={
            "bars": 180,
            "engine": "fast",
            "initial_capital": 1_000_000,
        },
    )
    assert started.status_code == 200, started.text
    result = started.json()
    assert result["factor_id"] == factor_id
    assert result["strategy_id"] is None
    assert result["run_id"]
    assert len(result["equity_curve"]) == 180

    history = (await client.get("/backtests", params={"factor_id": factor_id})).json()
    assert history["total"] >= 1
    assert history["items"][0]["factor_id"] == factor_id

    updated_payload = {
        **_payload(),
        "name": factor["name"],
        "method": "percentile",
        "long_threshold": 0.75,
        "short_threshold": 0.25,
        "description": "updated",
    }
    updated = (await client.put(f"/factors/{factor_id}", json=updated_payload)).json()
    assert updated["method"] == "percentile"
    assert updated["description"] == "updated"

    invalid = await client.put(
        f"/factors/{factor_id}",
        json={**updated_payload, "expression": "close.__class__.__mro__"},
    )
    assert invalid.status_code == 422
    assert "不允许" in invalid.json()["detail"]

    removed = await client.delete(f"/factors/{factor_id}")
    assert removed.status_code == 204
    assert (await client.get(f"/factors/{factor_id}")).status_code == 404
    historical = (await client.get(f"/backtests/{result['run_id']}")).json()
    assert historical["factor_id"] is None
