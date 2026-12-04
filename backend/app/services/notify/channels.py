"""Email, Feishu and WeCom notification transports."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import re
import smtplib
import time
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from app.core.config import settings

CHANNELS = ("email", "feishu", "wecom", "local")
CHANNEL_LABELS = {
    "email": "邮件",
    "feishu": "飞书",
    "wecom": "企业微信",
    "local": "本地信号盒子",
}
REQUEST_TIMEOUT_SECONDS = 10.0
WECOM_WEBHOOK_BASE_URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
WECOM_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._~-]+$")


class NotificationError(RuntimeError):
    """A channel failed without exposing credentials or webhook URLs."""


@dataclass(frozen=True)
class WecomTarget:
    """A named WeCom bot key resolved to the fixed official webhook URL."""

    name: str
    url: str


def target_position_label(target_position: int) -> str:
    return {-1: "空头", 0: "空仓", 1: "多头"}.get(target_position, "未知")


def format_signal_text(
    *,
    strategy_name: str,
    market: str,
    symbol: str,
    period: str,
    target_position: int,
    price: float | None,
    signal_time: str,
    instrument_name: str = "",
    pnl_lines: list[str] | None = None,
) -> str:
    instrument = f"{instrument_name}（{symbol}）" if instrument_name else symbol
    lines = [
        f"【量化信号】{strategy_name}",
        f"{market}/{instrument} · {period}",
        f"目标仓位：{target_position_label(target_position)}",
        f"信号时间：{signal_time}",
    ]
    if price is not None:
        lines.append(f"参考价格：{price:,.4f}".rstrip("0").rstrip("."))
    if pnl_lines:
        lines.extend(("", *pnl_lines))
    lines.extend(("", "仅供研究观察，不构成投资建议。"))
    return "\n".join(lines)


def format_test_text(channel: str) -> str:
    return (
        f"【量化平台通知测试】\n"
        f"{CHANNEL_LABELS[channel]}推送通道配置成功。\n\n"
        "这是一条测试消息，不包含交易信号。"
    )


def _email_recipients() -> list[str]:
    raw = str(settings.notify_email_recipients or "")
    return [item.strip() for item in raw.replace(";", ",").split(",") if item.strip()]


def _send_email_sync(text: str) -> None:
    host = str(settings.notify_email_smtp_host or "").strip()
    sender = str(settings.notify_email_from or settings.notify_email_username or "").strip()
    recipients = _email_recipients()
    if not host or not sender or not recipients:
        raise NotificationError("邮件配置不完整：需要 SMTP 主机、发件地址和收件人")

    message = EmailMessage()
    prefix = str(settings.notify_email_subject_prefix or "[量化信号]").strip()
    subject_tail = text.splitlines()[0].removeprefix("【量化信号】").strip()
    message["Subject"] = f"{prefix} {subject_tail}".strip()
    message["From"] = sender
    message["To"] = ", ".join(recipients)
    message.set_content(text)

    port = int(settings.notify_email_smtp_port or 587)
    security = str(settings.notify_email_security or "starttls")
    username = str(settings.notify_email_username or "").strip()
    password = str(settings.notify_email_password or "")
    try:
        if security == "ssl":
            client: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=REQUEST_TIMEOUT_SECONDS)
        else:
            client = smtplib.SMTP(host, port, timeout=REQUEST_TIMEOUT_SECONDS)
            if security == "starttls":
                client.starttls()
                client.ehlo()
        with client:
            if username:
                client.login(username, password)
            client.send_message(message)
    except (OSError, smtplib.SMTPException) as exc:
        raise NotificationError(f"邮件发送失败：{type(exc).__name__}") from exc


async def send_email(text: str) -> None:
    await asyncio.to_thread(_send_email_sync, text)


def _feishu_signature(secret: str, timestamp: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(string_to_sign.encode(), digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode()


async def _post_json(url: str, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
    try:
        async with httpx.AsyncClient(
            timeout=REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
        ) as client:
            response = await client.post(url, json=payload)
    except httpx.HTTPError as exc:
        raise NotificationError(f"网络请求失败：{type(exc).__name__}") from exc
    try:
        body = response.json()
    except ValueError:
        body = {}
    return response.status_code, body if isinstance(body, dict) else {}


async def send_feishu(text: str) -> None:
    url = str(settings.notify_feishu_webhook_url or "").strip()
    if not url:
        raise NotificationError("飞书机器人 Webhook 未配置")
    payload: dict[str, Any] = {
        "msg_type": "text",
        "content": {"text": text[:4000]},
    }
    secret = str(settings.notify_feishu_secret or "").strip()
    if secret:
        timestamp = str(int(time.time()))
        payload["timestamp"] = timestamp
        payload["sign"] = _feishu_signature(secret, timestamp)
    status_code, body = await _post_json(url, payload)
    if status_code < 200 or status_code >= 300 or int(body.get("code", -1)) != 0:
        raise NotificationError(f"飞书返回错误：HTTP {status_code}, code={body.get('code', 'unknown')}")


def _wecom_url(key: str) -> str:
    if not WECOM_KEY_PATTERN.fullmatch(key):
        raise NotificationError("企业微信机器人 Key 格式无效")
    return f"{WECOM_WEBHOOK_BASE_URL}?{urlencode({'key': key})}"


def parse_wecom_targets(raw_value: str) -> list[WecomTarget]:
    """Parse keys, ``群名称=key`` entries or legacy full webhook URLs."""
    items = [item.strip() for item in re.split(r"[\n\r;；]+", str(raw_value or "")) if item.strip()]
    targets: dict[str, WecomTarget] = {}
    for index, item in enumerate(items, start=1):
        name = f"企业微信群 {index}"
        value = item
        if not item.lower().startswith(("http://", "https://")):
            possible_name, separator, possible_value = item.partition("=")
            if separator and possible_name.strip() and possible_value.strip():
                name = possible_name.strip()[:64]
                value = possible_value.strip()

        if "://" in value:
            try:
                parsed = urlsplit(value)
            except ValueError as exc:
                raise NotificationError(f"企业微信第 {index} 条 Webhook 地址格式无效") from exc
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise NotificationError(f"企业微信第 {index} 条 Webhook 地址格式无效")
            keys = parse_qs(parsed.query).get("key", [])
            if (
                parsed.hostname == "qyapi.weixin.qq.com"
                and parsed.path.rstrip("/") == "/cgi-bin/webhook/send"
                and keys
            ):
                url = _wecom_url(keys[0].strip())
            else:
                # Keep custom gateway URLs working; official WeCom URLs are normalized
                # back to the fixed endpoint above.
                url = value
        else:
            url = _wecom_url(value)

        targets.setdefault(url, WecomTarget(name=name, url=url))
    return list(targets.values())


async def send_wecom(text: str) -> None:
    targets = parse_wecom_targets(str(settings.notify_wecom_webhook_url or ""))
    if not targets:
        raise NotificationError("企业微信机器人 Key 未配置")
    payload = {"msgtype": "text", "text": {"content": text[:2000]}}

    async def send_one(target: WecomTarget) -> str:
        try:
            status_code, body = await _post_json(target.url, payload)
        except NotificationError:
            raise
        except Exception as exc:  # noqa: BLE001
            raise NotificationError(f"{target.name}网络请求失败：{type(exc).__name__}") from exc
        if status_code < 200 or status_code >= 300 or int(body.get("errcode", -1)) != 0:
            raise NotificationError(
                f"{target.name}返回错误：HTTP {status_code}, "
                f"errcode={body.get('errcode', 'unknown')}"
            )
        return target.name

    results = await asyncio.gather(*(send_one(target) for target in targets), return_exceptions=True)
    failures = [result for result in results if isinstance(result, Exception)]
    if failures:
        details = "; ".join(str(item) for item in failures)
        raise NotificationError(
            f"企业微信发送失败（{len(failures)}/{len(targets)} 个群）：{details}"
        )


async def send_channel(
    channel: str, text: str, *, meta: dict[str, Any] | None = None
) -> None:
    if channel == "email":
        await send_email(text)
    elif channel == "feishu":
        await send_feishu(text)
    elif channel == "wecom":
        await send_wecom(text)
    elif channel == "local":
        from app.services.notify.local_store import save_message  # noqa: PLC0415

        payload = dict(meta or {})
        await save_message(
            text,
            kind=str(payload.get("kind") or "test"),
            source=str(payload.get("source") or ""),
        )
    else:
        raise NotificationError(f"未知通知渠道：{channel}")
