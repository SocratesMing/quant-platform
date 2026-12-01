"""行情中心「市场情绪与资金」的口径测试（不触碰真实网络）。"""

from __future__ import annotations

import asyncio

import pandas as pd

from app.main import app
from app.schemas.market import MarketKey
from app.services.market import sentiment


def _a_share_snapshot() -> dict:
    """构造一份 ashare.snapshot() 结构的最小样本。"""
    return {
        "as_of": "2026-09-18T15:00:00",
        "indices": [
            {"code": "000001", "name": "上证指数", "price": 3900.0, "change": 30.0, "change_pct": 0.9, "amount": 9.0e11},
            {"code": "399001", "name": "深证成指", "price": 13600.0, "change": 200.0, "change_pct": 1.5, "amount": 1.0e12},
        ],
        "limit_up": {
            "count": 12,
            "items": [
                {
                    "symbol": "301390",
                    "name": "某涨停股",
                    "price": 22.0,
                    "change_pct": 20.0,
                    "amount": 1.5e9,
                    "industry": "半导体",
                    "limit_up_days": "2/2",
                }
            ],
        },
        "limit_down": {"count": 1, "items": [{"symbol": "000002", "name": "某跌停股", "price": 9.0, "change_pct": -10.0}]},
        "activity": {"上涨": 3937, "下跌": 1109, "平盘": 163, "活跃度": "75.41%", "涨停": 79, "跌停": 1},
        "fund_flow": {"main_net": 5.77e10, "main_pct": 4.05, "source": "同花顺-行业资金汇总", "note": ""},
        "sectors": {
            "flow": [
                {
                    "name": "半导体",
                    "change_pct": 4.31,
                    "main_net": 2.266e10,
                    "main_pct": 8.62,
                    "inflow": 1.4269e11,
                    "outflow": 1.2e11,
                    "leader": "某科技",
                    "companies": 188,
                    "source": "同花顺-行业资金流",
                }
            ]
        },
        "errors": {"limit_down": "本次不可用"},
    }


def test_route_registered() -> None:
    paths = set(app.openapi()["paths"])
    assert "/api/v1/markets/{market}/sentiment" in paths


def test_unavailable_shape_is_renderable() -> None:
    payload = sentiment._unavailable(MarketKey.FUTURES, "akshare", "boom")
    assert payload["scope"] == "unavailable"
    assert payload["breadth"]["total"] == 0
    assert payload["breadth"]["avg_change_pct"] is None
    assert payload["capital"]["net_inflow"] is None
    assert payload["top_gainers"] == [] and payload["top_losers"] == []
    assert payload["errors"] == {"sentiment": "boom"}


def test_a_share_sentiment_uses_full_market_snapshot(monkeypatch) -> None:
    async def fake_snapshot(**_: object) -> dict:
        return _a_share_snapshot()

    monkeypatch.setattr(sentiment.ashare, "snapshot", fake_snapshot)
    payload = asyncio.run(sentiment._build(MarketKey.A_SHARE, 5))

    assert payload["scope"] == "market"
    assert payload["sample_size"] == 3937 + 1109 + 163
    breadth = payload["breadth"]
    assert (breadth["up"], breadth["down"], breadth["flat"]) == (3937, 1109, 163)
    assert breadth["limit_up"] == 12  # 用涨停股池家数，而不是活跃度里的 79
    assert breadth["limit_down"] == 1
    assert breadth["activity_ratio"] == 75.41
    assert breadth["avg_change_pct"] is None  # 全市场口径无法给出个股平均涨跌幅
    # 成交额 = 上证 + 深证指数成交额
    assert payload["capital"]["amount"] == 1.9e12
    assert payload["capital"]["net_inflow"] == 5.77e10
    assert payload["capital"]["net_inflow_source"] == "同花顺-行业资金汇总"
    assert payload["top_gainers"][0]["symbol"] == "301390"
    assert payload["top_gainers"][0]["tag"] == "2/2"
    assert payload["top_losers"][0]["symbol"] == "000002"
    assert payload["sectors"][0]["name"] == "半导体"
    assert payload["sectors"][0]["amount"] == 1.4269e11 + 1.2e11
    assert payload["errors"] == {"limit_down": "本次不可用"}


class _StubAdapter:
    """模拟「没有全市场快照接口」的市场：返回日线合成的样本。"""

    name = "stub:adapter"

    async def spot_frame(self, symbols=None):  # noqa: ANN001, ANN201
        frame = pd.DataFrame(
            [
                {"symbol": "JD0", "name": "鸡蛋", "price": 3900.0, "change_pct": 2.0, "amount": 1.0e8},
                {"symbol": "RB0", "name": "螺纹钢", "price": 3300.0, "change_pct": -1.0, "amount": 2.0e8},
                {"symbol": "CU0", "name": "沪铜", "price": 73000.0, "change_pct": 0.0, "amount": 3.0e8},
            ]
        )
        return frame, "kline:snapshot"


def test_sampled_market_marks_scope_and_filters_rankings(monkeypatch) -> None:
    monkeypatch.setattr(sentiment, "get_adapter", lambda _market: _StubAdapter())
    payload = asyncio.run(sentiment._build(MarketKey.FUTURES, 5))

    assert payload["scope"] == "sample"
    assert payload["sample_size"] == 3
    assert payload["capital"]["amount"] == 6.0e8
    assert payload["capital"]["net_inflow"] is None
    # 领涨 / 领跌榜只收真的涨、真的跌的样本
    assert [item["symbol"] for item in payload["top_gainers"]] == ["JD0"]
    assert [item["symbol"] for item in payload["top_losers"]] == ["RB0"]
    assert payload["breadth"]["avg_change_pct"] == round(1.0 / 3, 4)


def test_sampled_market_reports_failure(monkeypatch) -> None:
    class _Broken:
        name = "broken"

        async def spot_frame(self, symbols=None):  # noqa: ANN001, ANN201
            raise RuntimeError("上游不可用")

    monkeypatch.setattr(sentiment, "get_adapter", lambda _market: _Broken())
    payload = asyncio.run(sentiment._build(MarketKey.METALS, 5))
    assert payload["scope"] == "unavailable"
    assert "上游不可用" in payload["errors"]["sentiment"]


def test_sentiment_rows_keep_intraday_metrics_for_wide_tables() -> None:
    frame = pd.DataFrame(
        [
            {
                "symbol": "NVDA",
                "name": "英伟达",
                "price": 155.38,
                "prev_close": 165.05,
                "open": 160.0,
                "high": 162.0,
                "low": 154.0,
                "change_pct": -5.8588,
                "volume": 382_926_488,
                "amount": 59_499_117_705.44,
            }
        ]
    )

    item = sentiment._rows(MarketKey.US_STOCK, frame)[0]

    assert item["prev_close"] == 165.05
    assert item["open"] == 160.0
    assert item["high"] == 162.0
    assert item["low"] == 154.0
    assert item["volume"] == 382_926_488
