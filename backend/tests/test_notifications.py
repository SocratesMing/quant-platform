from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from app.core.config import settings
from app.db.models import Strategy
from app.db.session import SessionFactory, init_db
from app.services.notify import channels
from app.services.notify import service as notify_service


@pytest.mark.asyncio
async def test_feishu_signed_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, object] = {}

    async def fake_post(url: str, payload: dict) -> tuple[int, dict]:
        captured["url"] = url
        captured["payload"] = payload
        return 200, {"code": 0, "msg": "success"}

    monkeypatch.setattr(settings, "notify_feishu_webhook_url", "https://example.com/feishu")
    monkeypatch.setattr(settings, "notify_feishu_secret", "feishu-secret")
    monkeypatch.setattr(channels, "_post_json", fake_post)

    await channels.send_feishu("测试消息")

    payload = captured["payload"]
    assert payload["msg_type"] == "text"
    assert payload["content"]["text"] == "测试消息"
    assert payload["sign"]
    assert payload["timestamp"]


@pytest.mark.asyncio
async def test_wecom_rejects_platform_error(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_post(url: str, payload: dict) -> tuple[int, dict]:
        return 200, {"errcode": 93000, "errmsg": "invalid webhook"}

    monkeypatch.setattr(settings, "notify_wecom_webhook_url", "https://example.com/wecom")
    monkeypatch.setattr(channels, "_post_json", fake_post)

    with pytest.raises(channels.NotificationError, match="errcode=93000"):
        await channels.send_wecom("测试消息")


@pytest.mark.asyncio
async def test_wecom_keys_use_fixed_endpoint_for_multiple_groups(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[tuple[str, dict]] = []

    async def fake_post(url: str, payload: dict) -> tuple[int, dict]:
        captured.append((url, payload))
        return 200, {"errcode": 0, "errmsg": "ok"}

    monkeypatch.setattr(
        settings,
        "notify_wecom_webhook_url",
        "研究群=key-one;交易群=key-two",
    )
    monkeypatch.setattr(channels, "_post_json", fake_post)

    await channels.send_wecom("测试消息")

    assert [url for url, _ in captured] == [
        f"{channels.WECOM_WEBHOOK_BASE_URL}?key=key-one",
        f"{channels.WECOM_WEBHOOK_BASE_URL}?key=key-two",
    ]
    assert all(payload["msgtype"] == "text" for _, payload in captured)


@pytest.mark.asyncio
async def test_wecom_legacy_official_url_is_normalized(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: list[str] = []

    async def fake_post(url: str, payload: dict) -> tuple[int, dict]:
        captured.append(url)
        return 200, {"errcode": 0}

    monkeypatch.setattr(
        settings,
        "notify_wecom_webhook_url",
        f"{channels.WECOM_WEBHOOK_BASE_URL}?key=legacy-key",
    )
    monkeypatch.setattr(channels, "_post_json", fake_post)

    await channels.send_wecom("测试消息")

    assert captured == [f"{channels.WECOM_WEBHOOK_BASE_URL}?key=legacy-key"]


@pytest.mark.asyncio
async def test_wecom_continues_other_groups_after_one_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[str] = []

    async def fake_post(url: str, payload: dict) -> tuple[int, dict]:
        called.append(url)
        if "bad-key" in url:
            return 200, {"errcode": 93000, "errmsg": "invalid webhook"}
        return 200, {"errcode": 0}

    monkeypatch.setattr(
        settings,
        "notify_wecom_webhook_url",
        "交易群=bad-key;研究群=good-key",
    )
    monkeypatch.setattr(channels, "_post_json", fake_post)

    with pytest.raises(channels.NotificationError, match="1/2 个群"):
        await channels.send_wecom("测试消息")

    assert len(called) == 2


@pytest.mark.asyncio
async def test_email_uses_starttls_and_multiple_recipients(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple] = []

    class FakeSMTP:
        def __init__(self, host: str, port: int, timeout: float) -> None:
            calls.append(("connect", host, port, timeout))

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return None

        def starttls(self) -> None:
            calls.append(("starttls",))

        def ehlo(self) -> None:
            calls.append(("ehlo",))

        def login(self, username: str, password: str) -> None:
            calls.append(("login", username, password))

        def send_message(self, message) -> None:
            calls.append(("send", message["To"], message["Subject"]))

    monkeypatch.setattr(settings, "notify_email_smtp_host", "smtp.example.com")
    monkeypatch.setattr(settings, "notify_email_smtp_port", 587)
    monkeypatch.setattr(settings, "notify_email_security", "starttls")
    monkeypatch.setattr(settings, "notify_email_username", "user@example.com")
    monkeypatch.setattr(settings, "notify_email_password", "secret")
    monkeypatch.setattr(settings, "notify_email_from", "user@example.com")
    monkeypatch.setattr(settings, "notify_email_recipients", "a@example.com,b@example.com")
    monkeypatch.setattr(settings, "notify_email_subject_prefix", "[测试信号]")
    monkeypatch.setattr(channels.smtplib, "SMTP", FakeSMTP)

    await channels.send_email("【量化信号】策略A\n目标仓位：多头")

    assert calls[0][0] == "connect"
    assert ("starttls",) in calls
    assert ("login", "user@example.com", "secret") in calls
    sent = next(item for item in calls if item[0] == "send")
    assert sent[1] == "a@example.com, b@example.com"
    assert sent[2].startswith("[测试信号]")


@pytest.mark.asyncio
async def test_failed_channel_retries_without_resending_successful_channel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await init_db()
    attempts: list[str] = []
    feishu_fails = True

    async def fake_send_channel(channel: str, text: str, *, meta: dict | None = None) -> None:
        nonlocal feishu_fails
        attempts.append(channel)
        if channel == "feishu" and feishu_fails:
            feishu_fails = False
            raise channels.NotificationError("飞书暂时不可用")

    monkeypatch.setattr(settings, "notify_enabled", True)
    monkeypatch.setattr(settings, "notify_email_enabled", True)
    monkeypatch.setattr(settings, "notify_feishu_enabled", True)
    monkeypatch.setattr(settings, "notify_wecom_enabled", False)
    monkeypatch.setattr(notify_service, "send_channel", fake_send_channel)

    async with SessionFactory() as session:
        strategy = Strategy(name=f"通知重试-{uuid.uuid4().hex[:8]}")
        session.add(strategy)
        await session.commit()
        await session.refresh(strategy)

        first = await notify_service.dispatch_signal(
            session,
            strategy_id=strategy.id,
            strategy_name=strategy.name,
            market="a_share",
            symbol="600519",
            period="1d",
            target_position=1,
            price=10.0,
            signal_time=datetime(2026, 11, 14, 15, tzinfo=UTC),
        )
        assert first.dispatched is True
        assert first.reason == "partial_failure"

        second = await notify_service.dispatch_signal(
            session,
            strategy_id=strategy.id,
            strategy_name=strategy.name,
            market="a_share",
            symbol="600519",
            period="1d",
            target_position=1,
            price=10.0,
            signal_time=datetime(2026, 11, 14, 15, tzinfo=UTC),
        )
        assert second.dispatched is True
        assert second.reason == "sent"

    assert attempts == ["email", "feishu", "feishu"]
