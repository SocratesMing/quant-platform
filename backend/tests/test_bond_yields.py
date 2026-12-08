from __future__ import annotations

from datetime import date

import httpx
import pandas as pd
import pytest

from app.api.v1 import markets
from app.main import app
from app.schemas.market import BondYieldOverview
from app.services.market import bond_yields

TENORS = (1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 20.0, 30.0)


def test_curve_points_use_basis_points_and_2s10s_spread() -> None:
    current = {
        1.0: 1.1788,
        2.0: 1.2007,
        3.0: 1.2054,
        5.0: 1.3197,
        7.0: 1.4098,
        10.0: 1.5747,
        20.0: 2.0332,
        30.0: 2.0632,
    }
    previous = {
        1.0: 1.1838,
        2.0: 1.2179,
        3.0: 1.2134,
        5.0: 1.3322,
        7.0: 1.4299,
        10.0: 1.5972,
        20.0: 2.0521,
        30.0: 2.0732,
    }

    points, spread = bond_yields.curve_points(current, previous)

    assert [point.tenor_years for point in points] == list(TENORS)
    assert [point.label for point in points] == [
        "1Y",
        "2Y",
        "3Y",
        "5Y",
        "7Y",
        "10Y",
        "20Y",
        "30Y",
    ]
    assert points[0].change_bps == pytest.approx(-0.5)
    assert points[-1].change_bps == pytest.approx(-1.0)
    assert spread == pytest.approx(37.4)


def test_us_treasury_csv_selects_latest_two_rows_and_common_tenors() -> None:
    csv = """Date,"1 Mo","1.5 Month","2 Mo","3 Mo","4 Mo","6 Mo","1 Yr","2 Yr","3 Yr","5 Yr","7 Yr","10 Yr","20 Yr","30 Yr"
11/27/2026,4.27,4.28,4.30,4.35,4.38,4.46,4.61,4.69,4.72,4.74,4.82,4.94,5.36,5.33
11/30/2026,4.28,4.29,4.31,4.32,4.40,4.50,4.64,4.74,4.74,4.76,4.83,4.93,5.35,5.31
"""

    snapshot = bond_yields.parse_us_treasury_csv(csv)

    assert snapshot.as_of == date(2026, 11, 30)
    assert snapshot.previous_as_of == date(2026, 11, 27)
    assert tuple(snapshot.current) == TENORS
    assert snapshot.current[1.0] == pytest.approx(4.64)
    assert snapshot.current[20.0] == pytest.approx(5.35)
    assert snapshot.previous[30.0] == pytest.approx(5.33)


def test_china_curve_frame_uses_latest_date_and_supported_tenors() -> None:
    frame = pd.DataFrame(
        {
            "日期": [date(2026, 11, 27), date(2026, 11, 27), date(2026, 11, 30), date(2026, 11, 30)],
            "期限": [2.0, 10.0, 2.0, 10.0],
            "到期收益率": [1.2179, 1.5972, 1.2007, 1.5747],
            "即期收益率": [1.2179, 1.5972, 1.2008, 1.5888],
            "远期收益率": [1.5, 1.9, 1.5, 1.8],
        }
    )

    snapshot = bond_yields.parse_china_curve_frame(frame)

    assert snapshot.as_of == date(2026, 11, 30)
    assert snapshot.previous_as_of == date(2026, 11, 27)
    assert snapshot.current[2.0] == pytest.approx(1.2007)
    assert snapshot.current[10.0] == pytest.approx(1.5747)
    assert snapshot.previous[10.0] == pytest.approx(1.5972)


async def test_service_keeps_available_curve_when_us_source_fails() -> None:
    china = bond_yields.CurveSnapshot(
        as_of=date(2026, 11, 30),
        previous_as_of=date(2026, 11, 27),
        current={1.0: 1.17, 2.0: 1.20, 10.0: 1.58},
        previous={1.0: 1.18, 2.0: 1.22, 10.0: 1.60},
    )

    async def load_china() -> bond_yields.CurveSnapshot:
        return china

    async def load_us() -> bond_yields.CurveSnapshot:
        raise bond_yields.BondYieldError("US unavailable")

    service = bond_yields.BondYieldService(load_china, load_us)
    overview = await service.overview()

    assert [curve.region for curve in overview.curves] == ["cn", "us"]
    assert overview.curves[0].status == "ready"
    assert overview.curves[0].spread_2s10s_bps == pytest.approx(38.0)
    assert overview.curves[1].status == "unavailable"
    assert overview.curves[1].error == "US unavailable"
    assert any("美国" in warning for warning in overview.warnings)


async def test_bond_yield_api_exposes_both_curves(monkeypatch) -> None:
    async def fake_overview() -> BondYieldOverview:
        return BondYieldOverview(
            generated_at="2026-12-01T10:00:00+08:00",
            tenors=[1.0, 2.0],
            curves=[
                {
                    "region": "cn",
                    "name": "中国国债",
                    "currency": "CNY",
                    "as_of": "2026-11-30",
                    "source": "test",
                    "points": [],
                },
                {
                    "region": "us",
                    "name": "美国国债",
                    "currency": "USD",
                    "as_of": "2026-11-30",
                    "source": "test",
                    "points": [],
                },
            ],
        )

    monkeypatch.setattr(markets.bond_yield_service, "overview", fake_overview)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test/api/v1",
        timeout=10,
    ) as client:
        response = await client.get("/markets/bonds/yields")

    assert response.status_code == 200
    payload = response.json()
    assert [curve["region"] for curve in payload["curves"]] == ["cn", "us"]


def test_bond_history_normalizes_sina_daily_ohlc() -> None:
    frame = pd.DataFrame(
        {
            "date": [date(2026, 11, 27), date(2026, 11, 30)],
            "open": [1.587, 1.561],
            "high": [1.633, 1.62],
            "low": [1.56, 1.55],
            "close": [1.561, 1.5747],
            "volume": [0.0, 0.0],
        }
    )

    history = bond_yields.parse_bond_history_frame(
        frame,
        region="cn",
        tenor=10,
        limit=10,
    )

    assert history.region == "cn"
    assert history.tenor_years == 10
    assert history.source.startswith("新浪财经")
    assert [bar.time for bar in history.bars] == ["2026-11-27", "2026-11-30"]
    assert history.bars[-1].open == pytest.approx(1.561)
    assert history.bars[-1].close == pytest.approx(1.5747)


async def test_bond_history_api_exposes_candles(monkeypatch) -> None:
    payload = {
        "region": "us",
        "region_name": "美国",
        "name": "美国10年期国债",
        "tenor_years": 10,
        "period": "1d",
        "source": "新浪财经",
        "as_of": "2026-11-30",
        "bars": [
            {
                "time": "2026-11-30",
                "open": 4.94,
                "high": 4.984,
                "low": 4.916,
                "close": 4.936,
                "volume": 0,
            }
        ],
    }

    async def fake_history(region: str, tenor: int, limit: int):
        assert (region, tenor, limit) == ("us", 10, 120)
        return payload

    monkeypatch.setattr(markets.bond_yield_service, "history", fake_history)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test/api/v1",
        timeout=10,
    ) as client:
        response = await client.get(
            "/markets/bonds/yields/us/10/history",
            params={"limit": 120},
        )

    assert response.status_code == 200
    assert response.json()["bars"][0]["close"] == pytest.approx(4.936)


async def test_bond_history_api_defaults_to_source_max(monkeypatch) -> None:
    captured: list[int] = []

    async def fake_history(region: str, tenor: int, limit: int):
        assert (region, tenor) == ("cn", 10)
        captured.append(limit)
        return {
            "region": "cn",
            "region_name": "中国",
            "name": "中国10年期国债",
            "tenor_years": 10,
            "period": "1d",
            "source": "新浪财经",
            "as_of": "2026-11-30",
            "bars": [],
        }

    monkeypatch.setattr(markets.bond_yield_service, "history", fake_history)
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://test/api/v1",
        timeout=10,
    ) as client:
        response = await client.get("/markets/bonds/yields/cn/10/history")

    assert response.status_code == 200
    assert captured == [1000]
