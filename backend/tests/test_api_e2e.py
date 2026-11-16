"""端到端 API 测试：走真实的 ASGI 应用（含路由、依赖注入、DB、回测链路）。

覆盖：行情中心 → 策略管理 → 策略面板调试 → 回测 → 结果回读。
"""

from __future__ import annotations

import asyncio
import uuid

import httpx
import pytest

from app.core.config import settings
from app.db.session import init_db
from app.main import app
from app.services.market.store import reset_store

BASE = "http://test/api/v1"


@pytest.fixture(autouse=True)
async def _database() -> None:
    await init_db()


@pytest.fixture
async def client():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, timeout=60.0) as http:
        yield http


def unique_name(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


async def test_health_and_market_metadata(client: httpx.AsyncClient) -> None:
    health = (await client.get("/system/health")).json()
    assert health["status"] == "ok"

    markets = (await client.get("/markets")).json()
    assert [item["key"] for item in markets] == [
        "a_share",
        "futures",
        "metals",
        "forex",
        "us_stock",
        "hk_stock",
    ]
    assert all(item["default_symbols"] for item in markets)


async def test_sync_job_api_returns_progress(client: httpx.AsyncClient) -> None:
    response = await client.post("/sync/run", params={"force": "true"})
    assert response.status_code == 202
    submitted = response.json()
    job_id = submitted["job_id"]

    for _ in range(100):
        job_response = await client.get(f"/sync/jobs/{job_id}")
        assert job_response.status_code == 200
        job = job_response.json()
        if job["status"] in {"success", "partial", "failed", "skipped", "cancelled"}:
            break
        await asyncio.sleep(0.01)

    assert job["status"] == "skipped"
    jobs = (await client.get("/sync/jobs")).json()
    assert any(item["job_id"] == job_id for item in jobs)
    assert (await client.get("/sync/jobs/not-found")).status_code == 404


async def test_kline_quote_orderbook_and_search(client: httpx.AsyncClient) -> None:
    kline = (await client.get("/markets/a_share/kline", params={"symbol": "600519", "limit": 120})).json()
    assert len(kline["bars"]) == 120
    assert kline["source"]
    assert kline["data_as_of"].startswith(kline["bars"][-1]["time"][:16])
    assert kline["fetched_at"].endswith("+00:00")
    bar = kline["bars"][-1]
    assert bar["high"] >= bar["low"]

    quote = (await client.get("/markets/futures/quote", params={"symbol": "RB0"})).json()
    assert quote["price"] > 0
    assert quote["data_as_of"]
    assert quote["fetched_at"].endswith("+00:00")

    # 逗号分隔与重复参数两种批量写法都要支持
    quotes = (
        await client.get("/markets/metals/quotes", params={"symbols": "Au99.99,XAUUSD"})
    ).json()
    assert [item["symbol"] for item in quotes] == ["Au99.99", "XAUUSD"]
    assert all(item["price"] > 0 for item in quotes)

    book = (await client.get("/markets/hk_stock/orderbook", params={"symbol": "00700"})).json()
    assert len(book["bids"]) == 5
    assert len(book["asks"]) == 5
    assert book["data_as_of"]
    assert book["fetched_at"].endswith("+00:00")

    found = (await client.get("/markets/search", params={"keyword": "茅台"})).json()
    assert any("茅台" in item["name"] for item in found)


async def test_strategy_lifecycle_and_backtest(client: httpx.AsyncClient) -> None:
    # 1. 创建策略
    created = (
        await client.post(
            "/strategies",
            json={"name": unique_name("E2E 双均线"), "template": "dual_ma", "symbol": "600519"},
        )
    ).json()
    strategy_id = created["id"]
    assert created["market"] == "a_share"
    assert created["latest_version"] == 1
    assert created["code"]
    assert {spec["name"] for spec in created["param_specs"]} >= {"fast", "slow"}

    # 2. 保存新版本
    updated = (
        await client.post(
            f"/strategies/{strategy_id}/versions",
            json={
                "code": "PARAMS = [{\"name\": \"n\", \"type\": \"int\", \"default\": 5}]\n\n\n"
                "def generate_signals(df, params):\n"
                "    return (df[\"close\"] > df[\"close\"].rolling(int(params.get(\"n\", 5))).mean()).astype(int)\n",
                "note": "E2E 版本",
            },
        )
    ).json()
    assert updated["latest_version"] == 2
    assert len(updated["versions"]) == 2

    # 3. 回滚
    rolled = (await client.post(f"/strategies/{strategy_id}/versions/1/rollback")).json()
    assert rolled["latest_version"] == 3
    assert "双均线" in rolled["code"]

    # 4. 启停与归档（含非法流转保护）
    assert (await client.post(f"/strategies/{strategy_id}/actions/start")).json()["status"] == "running"
    assert (await client.post(f"/strategies/{strategy_id}/actions/stop")).json()["status"] == "stopped"
    illegal = await client.post(f"/strategies/{strategy_id}/actions/start")
    assert illegal.status_code == 200
    archived = (await client.post(f"/strategies/{strategy_id}/actions/archive")).json()
    assert archived["archived"] is True

    # 5. 策略面板调试
    debug = (
        await client.post(
            f"/strategies/{strategy_id}/debug",
            json={"params": {"fast": 5, "slow": 20}, "limit": 300, "preview_bars": 60},
        )
    ).json()
    assert debug["ok"] is True
    assert len(debug["tail_equity"]) == 60
    assert debug["metrics"]["bars"] == 300

    # 6. 回测
    started = (
        await client.post(
            "/backtests",
            json={
                "strategy_id": strategy_id,
                "bars": 300,
                "initial_capital": 1_000_000,
                "commission_rate": 0.0003,
                "slippage_bps": 1,
                "stamp_duty": 0.0005,
            },
        )
    ).json()
    assert started["status"] == "success"
    assert len(started["equity_curve"]) == 300
    assert started["metrics"]["initial_capital"] == 1_000_000
    assert started["metrics"]["max_drawdown"] <= 0
    run_id = started["run_id"]

    # 7. 结果回读（持久化后内容一致）
    reloaded = (await client.get(f"/backtests/{run_id}")).json()
    assert reloaded["run_id"] == run_id
    assert len(reloaded["equity_curve"]) == len(started["equity_curve"])
    assert reloaded["metrics"]["total_return"] == started["metrics"]["total_return"]

    history = (await client.get("/backtests", params={"strategy_id": strategy_id})).json()
    assert history["total"] >= 1
    assert history["items"][0]["run_id"] == run_id
    assert started["strategy_id"] == strategy_id
    # 列表里的成交笔数来自 metrics，报告页 / 列表页可直接展示
    assert history["items"][0]["trade_count"] == started["metrics"]["trade_count"]

    # 标的 / 名称模糊搜索（例如输入 600 应该能命中 600519 开头的标的）
    by_symbol = (
        await client.get("/backtests", params={"keyword": started["symbol"][:3]})
    ).json()
    assert by_symbol["total"] >= 1
    assert all(
        started["symbol"][:3] in item["symbol"] or started["symbol"][:3] in item["name"]
        for item in by_symbol["items"]
    )
    empty = (await client.get("/backtests", params={"keyword": "不存在的标的"})).json()
    assert empty["total"] == 0


async def test_code_validation_reports_errors(client: httpx.AsyncClient) -> None:
    ok = (await client.post("/strategies/validate", json={"code": "def generate_signals(df, params):\n    return 0\n"})).json()
    assert isinstance(ok, list)

    bad = await client.post("/strategies/validate", json={"code": "value = 1"})
    assert bad.status_code == 400
    assert "generate_signals" in bad.json()["detail"]

    syntax = await client.post(
        "/backtests/validate-code", json={"code": "def generate_signals(df, params)\n    return df\n"}
    )
    body = syntax.json()
    assert body["ok"] is False
    assert body["errors"]


async def test_system_info_and_cache(client: httpx.AsyncClient) -> None:
    info = (await client.get("/system/info")).json()
    assert info["engines"]["fast"]["available"] is True
    assert "nautilus" in info["engines"]
    assert len(info["markets"]) == 6

    status = (await client.get("/system/markets/a_share/status")).json()
    assert status["status"] in {"healthy", "degraded"}

    cleared = (await client.post("/system/cache/clear")).json()
    assert "stats" in cleared


async def test_data_store_providers_and_sim_guard(
    client: httpx.AsyncClient, tmp_path, monkeypatch
) -> None:
    # 用临时目录，避免测试清空真实的本地行情库
    monkeypatch.setattr(settings, "store_dir", tmp_path)
    reset_store()

    providers = (await client.get("/data/providers")).json()
    assert {item["key"] for item in providers["providers"]} == {
        "akshare",
        "fuyao",
        "oanda",
        "polygon",
        "ib",
    }
    for item in providers["providers"]:
        assert item["markets"]
        if not item["available"]:
            assert item["reason"]
    assert len(providers["markets"]) == 6

    store = (await client.get("/data/store")).json()
    assert "stats" in store and "series" in store
    assert store["stats"]["enabled"] is True

    # sim（离线演示）模式必须拒绝入库，避免误触发对外网络请求
    rejected = await client.post(
        "/data/store/ingest",
        json={"market": "a_share", "symbols": ["600519"], "bars": 120},
    )
    assert rejected.status_code == 400
    assert "sim" in rejected.json()["detail"]

    cleared = (await client.delete("/data/store")).json()
    assert "removed" in cleared and "stats" in cleared

    status = (await client.get("/system/markets/a_share/status")).json()
    assert "chains" in status and "store" in status
