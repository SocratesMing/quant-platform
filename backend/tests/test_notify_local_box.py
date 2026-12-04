"""本地信号盒子：消息落库、列表、未读与裁剪。"""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.db.models import LocalSignalMessage
from app.db.session import SessionFactory, init_db
from app.services.notify.channels import send_channel
from app.services.notify.local_store import (
    list_messages,
    mark_read,
    save_message,
    trim,
    unread_count,
)


@pytest.fixture(autouse=True)
async def _clean_local_box() -> None:
    """每个用例从空表开始，避免相互影响未读数与裁剪断言。"""
    await init_db()
    async with SessionFactory() as session:
        await session.execute(LocalSignalMessage.__table__.delete())
        await session.commit()


async def test_local_store_saves_lists_and_marks_read() -> None:
    await init_db()
    message_id = await save_message(
        "【尾盘强势·三日持有 · 收盘】2026-12-04\n600176 中国巨石：持有｜仓位 20.00%",
        kind="simulation",
        source="sim-7",
    )
    rows = await list_messages(limit=10)
    assert rows[0].id == message_id
    assert rows[0].title == "尾盘强势·三日持有 · 收盘"
    assert rows[0].body.endswith("600176 中国巨石：持有｜仓位 20.00%")
    assert rows[0].read_at is None
    assert await unread_count() >= 1

    assert await mark_read(ids=[message_id]) == 1
    assert (await list_messages(limit=10))[0].read_at is not None

    await save_message("【测试 · 早盘】2026-12-04\n空仓", kind="test")
    assert await unread_count() == 1
    assert await mark_read() == 1
    assert await unread_count() == 0


async def test_local_store_trims_old_rows() -> None:
    await init_db()
    await save_message("【测试】旧消息", kind="test")
    assert await trim(keep_days=0) >= 1
    assert await list_messages(limit=5) == []

async def test_send_channel_local_persists_exact_text() -> None:
    await init_db()
    text = "【策略A · 收盘】2026-12-04\n开多｜仓位 20.00%｜价格 4.12"
    await send_channel("local", text, meta={"kind": "simulation", "source": "sim-1"})
    row = (await list_messages(limit=1))[0]
    assert row.body == text
    assert row.kind == "simulation"
    assert row.source == "sim-1"


async def test_local_channel_disabled_writes_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.services.notify.service import enabled_channels

    monkeypatch.setattr(settings, "notify_enabled", True)
    monkeypatch.setattr(settings, "notify_local_enabled", False)
    assert "local" not in enabled_channels()

BASE = "http://test/api/v1"


@pytest.fixture
async def client():
    import httpx

    from app.main import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE, timeout=60.0) as http:
        yield http


async def test_local_box_api_lists_and_marks_read(client) -> None:
    await save_message("【测试 · 收盘】2026-12-04\n空仓", kind="test")
    payload = (await client.get("/notifications/local?limit=20")).json()
    assert payload["items"][0]["title"] == "测试 · 收盘"
    assert payload["unread"] >= 1

    unread = (await client.get("/notifications/local/unread")).json()
    assert unread["latest_id"] == payload["items"][0]["id"]

    result = (await client.post("/notifications/local/read", json={"all": True})).json()
    assert result["unread"] == 0


async def test_local_read_requires_ids_or_all(client) -> None:
    await save_message("【测试 · 夜盘】2026-12-04\n空仓", kind="test")
    result = (await client.post("/notifications/local/read", json={})).json()
    assert result["updated"] == 0
    assert result["unread"] == 1

@pytest.fixture
def isolated_config(tmp_path, monkeypatch):
    """把全局配置对象换成临时目录里的实例，避免污染真实 settings.json。"""
    import app.api.v1.settings as settings_api
    from app.core.secrets import SecretBox
    from app.services.appconfig import store as store_module

    box = SecretBox(tmp_path / ".settings.key", "unit-test-master-key")
    fresh = store_module.AppConfigStore(tmp_path / "settings.json", box)
    fresh.load()
    fresh.apply()
    monkeypatch.setattr(store_module, "app_config", fresh)
    monkeypatch.setattr(settings_api, "app_config", fresh)
    yield fresh
    fresh.apply()


async def test_settings_exposes_local_box_next_to_wecom(client, isolated_config) -> None:
    view = (await client.get("/settings")).json()
    fields = {field["key"]: field for group in view["groups"] for field in group["fields"]}
    assert fields["notify.local.enabled"]["section"] == "本地信号盒子"
    assert fields["notify.local.enabled"]["provider"] == "local"
    assert fields["notify.wecom.enabled"]["section"] == "企业微信"


async def test_local_box_can_be_the_only_enabled_channel(client, isolated_config) -> None:
    response = await client.put(
        "/settings",
        json={"values": {"notify.enabled": True, "notify.api_token": "t", "notify.local.enabled": True}},
    )
    assert response.status_code == 200, response.text
    # 还原全局配置，避免污染其它用例（isolated_config 的 teardown 会重新 apply）。
    await client.put(
        "/settings",
        json={
            "values": {"notify.enabled": False, "notify.local.enabled": False},
            "clear": ["notify.api_token"],
        },
    )
