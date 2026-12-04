"""设置的安全存储 / 热生效，以及问答页的兜底生成 + 回测衔接。"""

from __future__ import annotations

import json
import uuid

import httpx
import pytest

from app.core.config import settings
from app.core.secrets import SecretBox
from app.services.appconfig import store as store_module

BASE = "http://test/api/v1"


def test_akshare_channel_replaces_tushare() -> None:
    from app.services.appconfig.schema import FIELD_MAP
    from app.services.market.akshare_source import _prefer_order, availability

    assert "tushare.token" not in FIELD_MAP
    assert {
        "akshare.enabled",
        "akshare.prefer",
        "akshare.timeout",
        "akshare.spot_ttl",
    } <= set(FIELD_MAP)

    async def _noop() -> None:  # pragma: no cover - 仅用于构造 Attempt 元组
        return None

    original_prefer = settings.akshare_prefer
    original_enabled = settings.akshare_enabled
    try:
        settings.akshare_prefer = "sina"
        ordered = _prefer_order([("em:a", _noop), ("sina:b", _noop)])
        assert [label for label, _ in ordered] == ["sina:b", "em:a"]
        settings.akshare_prefer = "em"
        ordered = _prefer_order([("sina:b", _noop), ("em:a", _noop)])
        assert [label for label, _ in ordered] == ["em:a", "sina:b"]

        settings.akshare_enabled = False
        ok, reason = availability()
        assert ok is False
        assert "关闭" in reason
    finally:
        settings.akshare_prefer = original_prefer
        settings.akshare_enabled = original_enabled

    assert availability()[0] is True


def test_history_start_setting_defaults_to_listing_history() -> None:
    from app.services.appconfig.schema import FIELD_MAP, coerce

    field = FIELD_MAP["sync.history_start"]
    assert field.kind == "date"
    assert field.default == ""
    assert coerce(field, "") == ""
    assert coerce(field, "2020-01-02") == "2020-01-02"
    with pytest.raises(ValueError, match="YYYY-MM-DD"):
        coerce(field, "2020/01/02")


@pytest.fixture
def isolated_config(tmp_path, monkeypatch):
    """把全局配置对象换成临时目录里的实例，避免污染真实 settings.json。"""
    import app.api.v1.settings as settings_api
    import app.services.agent.model as agent_model
    import app.services.agent.service as agent_service

    box = SecretBox(tmp_path / ".settings.key", "unit-test-master-key")
    fresh = store_module.AppConfigStore(tmp_path / "settings.json", box)
    fresh.load()
    fresh.apply()

    monkeypatch.setattr(store_module, "app_config", fresh)
    monkeypatch.setattr(settings_api, "app_config", fresh)
    monkeypatch.setattr(agent_model, "app_config", fresh)
    monkeypatch.setattr(agent_service, "app_config", fresh)
    yield fresh
    fresh.apply()


@pytest.fixture
async def client():
    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, timeout=120.0) as http:
        yield http


@pytest.fixture(autouse=True)
async def _database() -> None:
    """问答会话落库需要 qa_sessions / qa_turns 两张表。"""
    from app.db.session import init_db

    await init_db()


async def test_settings_mask_encrypt_and_runtime_apply(client: httpx.AsyncClient, isolated_config) -> None:
    view = (await client.get("/settings")).json()
    assert {group["key"] for group in view["groups"]} == {
        "datasource",
        "market",
        "sync",
        "strategy",
        "llm",
        "notify",
        "agent",
    }
    assert view["llm"]["configured"] is False

    updated = (
        await client.put(
            "/settings",
            json={
                "values": {
                    "llm.base_url": "https://api.example.com/v1",
                    "llm.provider": "deepseek",
                    "llm.api_key": "sk-very-secret-1234",
                    "llm.model": "unit-test-model",
                    "polygon.api_key": "polygon-secret-abcd",
                    "fuyao.api_key": "fuyao-secret-efgh",
                }
            },
        )
    ).json()

    body = json.dumps(updated, ensure_ascii=False)
    assert "sk-very-secret-1234" not in body
    fields = {item["key"]: item for group in updated["groups"] for item in group["fields"]}
    assert fields["llm.api_key"]["value"].startswith("sk-v")
    assert fields["llm.api_key"]["secret"] is True
    assert fields["llm.base_url"]["secret"] is False
    assert updated["llm"]["configured"] is True
    assert updated["llm"]["provider"] == "deepseek"
    assert updated["llm"]["provider_label"] == "DeepSeek"
    providers = {item["id"]: item for item in updated["llm_providers"]}
    assert providers["opencode_go"]["base_url"] == (
        "https://opencode.ai/inference/go/openai/v1"
    )
    assert "deepseek-v4.1-flash" in providers["opencode_go"]["models"]
    assert providers["custom"]["base_url"] == ""

    raw = (isolated_config.file_path).read_text(encoding="utf-8")
    assert "sk-very-secret-1234" not in raw
    assert "polygon-secret-abcd" not in raw
    assert "fuyao-secret-efgh" not in raw
    stored = json.loads(raw)
    assert "llm.api_key" in stored["secrets"]
    assert "fuyao.api_key" in stored["secrets"]
    assert stored["values"]["llm.model"] == "unit-test-model"
    assert stored["values"]["llm.provider"] == "deepseek"

    # 数据源密钥保存后立即生效：provider 可用性翻转，无需重启
    providers = (await client.get("/data/providers")).json()
    polygon = next(item for item in providers["providers"] if item["key"] == "polygon")
    assert polygon["available"] is True
    fuyao = next(item for item in providers["providers"] if item["key"] == "fuyao")
    assert fuyao["available"] is True
    assert fuyao["markets"] == ["a_share"]

    # 清除后回落到环境 / 默认值，provider 重新变为不可用
    cleared = (
        await client.put(
            "/settings",
            json={"values": {}, "clear": ["polygon.api_key", "fuyao.api_key"]},
        )
    ).json()
    polygon_field = next(
        item for group in cleared["groups"] for item in group["fields"] if item["key"] == "polygon.api_key"
    )
    assert polygon_field["configured"] is False
    providers = (await client.get("/data/providers")).json()
    polygon = next(item for item in providers["providers"] if item["key"] == "polygon")
    assert polygon["available"] is False
    fuyao = next(item for item in providers["providers"] if item["key"] == "fuyao")
    assert fuyao["available"] is False


async def test_settings_rejects_unknown_key(client: httpx.AsyncClient, isolated_config) -> None:
    response = await client.put("/settings", json={"values": {"nope.key": "x"}})
    assert response.status_code == 400


async def test_ollama_provider_can_run_without_api_key(
    client: httpx.AsyncClient, isolated_config
) -> None:
    saved = (
        await client.put(
            "/settings",
            json={
                "values": {
                    "llm.provider": "ollama",
                    "llm.base_url": "http://127.0.0.1:11434/v1",
                    "llm.model": "qwen3:8b",
                }
            },
        )
    ).json()
    assert saved["llm"]["configured"] is True
    assert saved["llm"]["provider"] == "ollama"


async def test_notification_config_encrypts_secrets_and_validates(
    client: httpx.AsyncClient, isolated_config
) -> None:
    missing_token = await client.put(
        "/settings",
        json={
            "values": {
                "notify.enabled": True,
                "notify.wecom.enabled": True,
                "notify.wecom.webhook_url": "https://example.com/wecom-secret",
            }
        },
    )
    assert missing_token.status_code == 400
    assert "API Token" in missing_token.json()["detail"]

    saved = (
        await client.put(
            "/settings",
            json={
                "values": {
                    "notify.enabled": True,
                    "notify.api_token": "strong-notification-token",
                    "notify.wecom.enabled": True,
                    "notify.wecom.webhook_url": "https://example.com/wecom-secret",
                }
            },
        )
    ).json()
    fields = {item["key"]: item for group in saved["groups"] for item in group["fields"]}
    assert fields["notify.api_token"]["secret"] is True
    assert fields["notify.api_token"]["value"] != "strong-notification-token"
    assert fields["notify.wecom.webhook_url"]["secret"] is True
    raw = isolated_config.file_path.read_text(encoding="utf-8")
    assert "strong-notification-token" not in raw
    assert "https://example.com/wecom-secret" not in raw


async def test_wecom_key_config_supports_multiple_groups_and_validates(
    client: httpx.AsyncClient, isolated_config
) -> None:
    invalid = await client.put(
        "/settings",
        json={
            "values": {
                "notify.enabled": True,
                "notify.api_token": "strong-notification-token",
                "notify.wecom.enabled": True,
                "notify.wecom.webhook_url": "研究群=bad key",
            }
        },
    )
    assert invalid.status_code == 400
    assert "Key 格式无效" in invalid.json()["detail"]

    saved = (
        await client.put(
            "/settings",
            json={
                "values": {
                    "notify.enabled": True,
                    "notify.api_token": "strong-notification-token",
                    "notify.wecom.enabled": True,
                    "notify.wecom.webhook_url": "研究群=key-one;交易群=key-two",
                }
            },
        )
    ).json()
    fields = {item["key"]: item for group in saved["groups"] for item in group["fields"]}
    field = fields["notify.wecom.webhook_url"]
    assert field["configured"] is True
    assert field["secret"] is True
    raw = isolated_config.file_path.read_text(encoding="utf-8")
    assert "key-one" not in raw
    assert "key-two" not in raw


async def test_notification_channel_probe_endpoint(
    client: httpx.AsyncClient, isolated_config, monkeypatch
) -> None:
    import app.services.appconfig.probe as probe_module

    async def fake_probe(target: str, *, market=None, symbol=None):
        assert target == "wecom"
        return True, "企业微信测试消息已发送", {"channel": target}

    monkeypatch.setattr(probe_module, "probe", fake_probe)
    response = await client.post("/settings/test", json={"target": "wecom"})
    assert response.status_code == 200
    assert response.json()["ok"] is True


async def test_notification_publish_api_auth_running_scope_and_dedup(
    client: httpx.AsyncClient, isolated_config, monkeypatch
) -> None:
    from app.services.notify import service as notify_service

    sent_targets: list[int] = []

    async def fake_send_channel(channel: str, text: str, *, meta: dict | None = None) -> None:
        assert channel == "wecom"
        sent_targets.append(1 if "目标仓位：多头" in text else 0)

    monkeypatch.setattr(notify_service, "send_channel", fake_send_channel)
    await client.put(
        "/settings",
        json={
            "values": {
                "notify.enabled": True,
                "notify.api_token": "publish-token-123",
                "notify.wecom.enabled": True,
                "notify.wecom.webhook_url": "https://example.com/hook",
            }
        },
    )
    name = f"通知策略-{uuid.uuid4().hex[:8]}"
    created = (await client.post("/strategies", json={"name": name, "template": "dual_ma"})).json()
    strategy_id = created["id"]
    payload = {
        "strategy_id": strategy_id,
        "market": "a_share",
        "symbol": "600519",
        "period": "1d",
        "target_position": 1,
        "price": 10.5,
        "signal_time": "2026-11-14T15:00:00+08:00",
        "params": {},
    }

    unauthorized = await client.post(
        "/notifications/signals",
        json=payload,
        headers={"Authorization": "Bearer wrong"},
    )
    assert unauthorized.status_code == 401

    draft = await client.post(
        "/notifications/signals",
        json=payload,
        headers={"Authorization": "Bearer publish-token-123"},
    )
    assert draft.status_code == 409

    await client.post(f"/strategies/{strategy_id}/actions/start")
    first = await client.post(
        "/notifications/signals",
        json=payload,
        headers={"Authorization": "Bearer publish-token-123"},
    )
    assert first.status_code == 200
    assert first.json()["dispatched"] is True
    second = await client.post(
        "/notifications/signals",
        json=payload,
        headers={"Authorization": "Bearer publish-token-123"},
    )
    assert second.json()["deduplicated"] is True
    assert sent_targets == [1]

    payload["target_position"] = 0
    changed = await client.post(
        "/notifications/signals",
        json=payload,
        headers={"Authorization": "Bearer publish-token-123"},
    )
    assert changed.json()["dispatched"] is True
    assert sent_targets == [1, 0]


async def test_strategy_debug_notifies_only_when_running(
    client: httpx.AsyncClient, isolated_config, monkeypatch
) -> None:
    import app.api.v1.strategies as strategies_api
    from app.schemas.notify import SignalNotificationResponse

    calls: list[dict] = []

    async def fake_dispatch(session, **kwargs):
        calls.append(kwargs)
        return SignalNotificationResponse(dispatched=True, reason="sent")

    monkeypatch.setattr(strategies_api, "dispatch_signal", fake_dispatch)
    monkeypatch.setattr(settings, "notify_enabled", True)
    name = f"调试通知策略-{uuid.uuid4().hex[:8]}"
    created = (await client.post("/strategies", json={"name": name, "template": "dual_ma"})).json()
    strategy_id = created["id"]

    draft = await client.post(
        f"/strategies/{strategy_id}/debug",
        json={"limit": 160, "preview_bars": 20, "persist": False},
    )
    assert draft.status_code == 200
    assert calls == []

    await client.post(f"/strategies/{strategy_id}/actions/start")
    running = await client.post(
        f"/strategies/{strategy_id}/debug",
        json={"limit": 160, "preview_bars": 20, "persist": False},
    )
    assert running.status_code == 200
    assert calls
    assert calls[-1]["target_position"] in {-1, 0, 1}


async def read_sse(client: httpx.AsyncClient, url: str, payload: dict) -> list[dict]:
    events: list[dict] = []
    async with client.stream("POST", url, json=payload) as response:
        assert response.status_code == 200
        buffer = ""
        async for chunk in response.aiter_text():
            buffer += chunk
            while "\n\n" in buffer:
                block, buffer = buffer.split("\n\n", 1)
                for line in block.splitlines():
                    if line.startswith("data: "):
                        events.append(json.loads(line[6:]))
    return events


async def test_agent_status_and_fallback_backtest(client: httpx.AsyncClient, isolated_config) -> None:
    status = (await client.get("/agent/status")).json()
    assert status["framework"] == "deepagents"
    assert status["configured"] is False
    assert status["hint"]

    events = await read_sse(
        client,
        "/agent/chat",
        {"message": "用 RSI 超卖反转做一个 EURUSD 的小时级策略"},
    )
    kinds = [item["type"] for item in events]
    assert kinds[-1] == "done"
    assert "code" in kinds
    assert "backtest" in kinds

    code_event = next(item for item in events if item["type"] == "code")
    assert code_event["validated"] is True
    assert "class AkQuantStrategy" in code_event["code"]
    assert "evaluate_signals" in code_event["code"]
    assert code_event["param_specs"]

    strategy_event = next(item for item in events if item["type"] == "strategy")
    backtest_event = next(item for item in events if item["type"] == "backtest")
    assert backtest_event["status"] == "success"
    assert backtest_event["run_id"] is not None
    assert backtest_event["metrics"]["trade_count"] >= 1

    # 生成的策略与回测都落到统一存储，可被回测中心 / 策略管理读取
    detail = (await client.get(f"/backtests/{backtest_event['run_id']}")).json()
    assert detail["metrics"]["total_return"] == backtest_event["metrics"]["total_return"]
    strategy = (await client.get(f"/strategies/{strategy_event['id']}")).json()
    assert strategy["latest_version"] == 1
    assert "class AkQuantStrategy" in strategy["code"]
    assert "evaluate_signals" in strategy["code"]


async def test_qa_history_records_every_turn(client: httpx.AsyncClient, isolated_config) -> None:
    """问答页的历史会话：每轮都落库，可按 thread_id 续聊并回读。"""
    await client.delete("/agent/sessions")

    question = "用双均线做一个 000001 的日线趋势策略"
    events = await read_sse(
        client,
        "/agent/chat",
        {"message": question, "market": "a_share", "symbol": "000001", "period": "1d"},
    )
    thread_id = next(item["thread_id"] for item in events if item["type"] == "session")
    assert thread_id

    listing = (await client.get("/agent/sessions")).json()
    assert len(listing) == 1
    summary = listing[0]
    assert summary["thread_id"] == thread_id
    assert summary["turn_count"] == 1
    assert summary["title"] == question
    assert summary["market"] == "a_share"
    assert summary["symbol"] == "000001"
    assert summary["preview"]

    detail = (await client.get(f"/agent/sessions/{summary['id']}")).json()
    assert len(detail["turns"]) == 1
    payload = detail["turns"][0]["payload"]
    assert payload["question"] == question
    assert payload["status"] == "done"
    assert "class AkQuantStrategy" in payload["code"]
    assert "evaluate_signals" in payload["code"]
    assert payload["validated"] is True
    assert payload["result"]["status"] == "success"
    assert payload["result"]["metrics"]["trade_count"] >= 1

    # 复用 thread_id 再问一轮 -> 追加到同一个会话
    await read_sse(client, "/agent/chat", {"message": "把快线参数改成 10", "thread_id": thread_id})
    detail = (await client.get(f"/agent/sessions/{summary['id']}")).json()
    assert [turn["seq"] for turn in detail["turns"]] == [1, 2]
    assert detail["turn_count"] == 2
    assert (await client.get("/agent/sessions")).json()[0]["turn_count"] == 2

    # 删除单条 / 清空全部
    assert (await client.delete(f"/agent/sessions/{summary['id']}")).status_code == 200
    assert (await client.get(f"/agent/sessions/{summary['id']}")).status_code == 404
    assert (await client.delete(f"/agent/sessions/{summary['id']}")).status_code == 404
    cleared = (await client.delete("/agent/sessions")).json()
    assert cleared["removed"] == 0
    assert (await client.get("/agent/sessions")).json() == []


async def test_qa_history_survives_client_disconnect(client: httpx.AsyncClient, isolated_config) -> None:
    """用户中途关掉页面（客户端断开）时，这一轮也要尽力落库。"""
    import asyncio

    await client.delete("/agent/sessions")
    async with client.stream(
        "POST", "/agent/chat", json={"message": "断开也要记录：600519 日线双均线策略"}
    ) as response:
        assert response.status_code == 200
        async for chunk in response.aiter_text():
            if "data: " in chunk:
                break

    for _ in range(40):  # 落库在后台任务里跑完
        await asyncio.sleep(0.05)
        if (await client.get("/agent/sessions")).json():
            break

    listing = (await client.get("/agent/sessions")).json()
    assert len(listing) == 1
    assert listing[0]["turn_count"] == 1
