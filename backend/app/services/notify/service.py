"""Config-driven signal fan-out with per-channel delivery state."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import logger
from app.db.models import SignalNotificationState
from app.schemas.market import MarketKey
from app.schemas.notify import (
    NotificationChannelResult,
    SignalNotificationResponse,
)
from app.services.market.symbols import symbol_cache
from app.services.notify.channels import (
    CHANNEL_LABELS,
    CHANNELS,
    NotificationError,
    format_signal_text,
    format_test_text,
    send_channel,
)
from app.services.portfolio.pnl import format_pnl_lines


def _channel_enabled(channel: str) -> bool:
    return {
        "email": bool(settings.notify_email_enabled),
        "feishu": bool(settings.notify_feishu_enabled),
        "wecom": bool(settings.notify_wecom_enabled),
        "local": bool(settings.notify_local_enabled),
    }[channel]


def enabled_channels() -> list[str]:
    return [channel for channel in CHANNELS if _channel_enabled(channel)]


async def dispatch_signal(
    session: AsyncSession,
    *,
    strategy_id: int,
    strategy_name: str,
    market: str,
    symbol: str,
    period: str,
    target_position: int,
    price: float | None,
    signal_time: datetime | str,
    extra: dict[str, Any] | None = None,
) -> SignalNotificationResponse:
    del extra
    channels = enabled_channels()
    disabled = [
        NotificationChannelResult(channel=channel, enabled=False)
        for channel in CHANNELS
        if channel not in channels
    ]
    if not settings.notify_enabled:
        return SignalNotificationResponse(
            dispatched=False,
            reason="disabled",
            channels=disabled,
        )
    if not channels:
        return SignalNotificationResponse(
            dispatched=False,
            reason="no_channels",
            channels=disabled,
        )

    states = list(
        (
            await session.execute(
                select(SignalNotificationState).where(
                    SignalNotificationState.strategy_id == strategy_id,
                    SignalNotificationState.market == market,
                    SignalNotificationState.symbol == symbol,
                    SignalNotificationState.channel.in_(channels),
                )
            )
        )
        .scalars()
        .all()
    )
    state_by_channel = {item.channel: item for item in states}
    to_send = [
        channel
        for channel in channels
        if state_by_channel.get(channel) is None
        or state_by_channel[channel].delivered_target != target_position
    ]
    skipped = [channel for channel in channels if channel not in to_send]
    if not to_send:
        return SignalNotificationResponse(
            dispatched=False,
            deduplicated=True,
            reason="duplicate",
            channels=[
                NotificationChannelResult(channel=channel, enabled=True, skipped=True) for channel in channels
            ]
            + disabled,
        )

    signal_time_text = (
        signal_time.isoformat(timespec="seconds") if isinstance(signal_time, datetime) else str(signal_time)
    )
    try:
        instrument_name = symbol_cache.name_map(MarketKey(market), [symbol]).get(symbol, "")
    except ValueError:
        instrument_name = ""
    pnl_lines = (
        format_pnl_lines({symbol: float(price)}, symbols=[symbol])
        if price is not None and float(price) > 0
        else []
    )
    text = format_signal_text(
        strategy_name=strategy_name,
        market=market,
        symbol=symbol,
        period=period,
        target_position=target_position,
        price=price,
        signal_time=signal_time_text,
        instrument_name=instrument_name,
        pnl_lines=pnl_lines,
    )

    async def send_one(channel: str) -> tuple[str, bool, str | None]:
        try:
            await send_channel(
                channel,
                text,
                meta={"kind": "strategy", "source": f"strategy-{strategy_id}"},
            )
            return channel, True, None
        except Exception as exc:  # noqa: BLE001 - one channel must not stop the others
            message = str(exc) if isinstance(exc, NotificationError) else type(exc).__name__
            logger.warning("{}通知发送失败：{}", CHANNEL_LABELS[channel], message)
            return channel, False, message

    results = await asyncio.gather(*(send_one(channel) for channel in to_send))
    result_map = {channel: (ok, error) for channel, ok, error in results}
    now = datetime.now(UTC)
    channel_results: list[NotificationChannelResult] = []
    for channel in channels:
        state = state_by_channel.get(channel)
        if channel in skipped:
            channel_results.append(NotificationChannelResult(channel=channel, enabled=True, skipped=True))
            continue
        ok, error = result_map[channel]
        if state is None:
            state = SignalNotificationState(
                strategy_id=strategy_id,
                market=market,
                symbol=symbol,
                channel=channel,
            )
            session.add(state)
            state_by_channel[channel] = state
        state.last_attempt_at = now
        state.last_error = error or ""
        if ok:
            state.delivered_target = target_position
            state.delivered_signal_time = signal_time_text
            state.last_sent_at = now
        channel_results.append(
            NotificationChannelResult(
                channel=channel,
                enabled=True,
                sent=ok,
                error=error,
            )
        )
    await session.commit()

    sent_count = sum(1 for item in channel_results if item.sent)
    failed_count = sum(1 for item in channel_results if item.enabled and item.error)
    reason = "sent" if failed_count == 0 else "partial_failure"
    return SignalNotificationResponse(
        dispatched=sent_count > 0,
        deduplicated=False,
        reason=reason,
        channels=channel_results + disabled,
    )


async def probe_channel(channel: str) -> tuple[bool, str, dict[str, Any]]:
    """Send a user-triggered test message without touching deduplication state."""
    if channel not in CHANNELS:
        return False, f"未知通知渠道：{channel}", {}
    try:
        await send_channel(channel, format_test_text(channel), meta={"kind": "test"})
    except Exception as exc:  # noqa: BLE001
        message = str(exc) if isinstance(exc, NotificationError) else type(exc).__name__
        return False, f"{CHANNEL_LABELS[channel]}测试失败：{message}", {"channel": channel}
    return True, f"{CHANNEL_LABELS[channel]}测试消息已发送", {"channel": channel}
