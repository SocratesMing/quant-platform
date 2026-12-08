"""仿真策略的早盘 / 日盘收盘 / 夜盘信号生成与推送。

信号口径
--------
- 早盘（默认 08:55）：把上一交易日收盘的目标仓位翻译成「今天开盘做什么」；
- 日盘收盘（默认 15:05）：先强制重跑一次策略，再给出下一交易日开盘要执行的目标；
- 期货日盘：默认在 15:00 收盘前 10 分钟，即 14:50 生成；
- 期货夜盘：按品种在 23:00 / 01:00 / 02:30 收盘前 10 分钟生成，无夜盘品种跳过；
- 每个适用时段都会记录信号，但自动推送只在上次成功通知的目标变化时发送；
- 手动“立即推送”仍可显式重发当前状态。

动作定义
--------
- ``open_long``  开多：目标由空仓 / 空头变为多头
- ``open_short`` 开空：目标由空仓 / 多头变为空头
- ``close``      平仓：目标由多头 / 空头变为空仓
- ``hold``       持有不动：目标与上次决策一致且非空仓
- ``flat``       空仓：目标与上次决策都是空仓

投递方式
--------
1. 信号全文始终写入 ``simulation_signal_outbox``（默认 backend/data/signal_outbox），
   没有配置任何推送渠道时也能在运行日志与本地存档中看到；
2. 配置中心开启邮件 / 飞书 / 企业微信任一渠道后，会并行推送到全部渠道；
3. 每次生成都会落一条 ``SimulationSignal``（slot=morning / close / night），供前端信号页查看。
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from datetime import time as dt_time
from pathlib import Path
from typing import Any, Literal

from sqlalchemy import select

from app.core.config import settings
from app.core.logging import logger
from app.db.models import (
    SimulationAccount,
    SimulationLog,
    SimulationPosition,
    SimulationSignal,
    Strategy,
)
from app.db.session import SessionFactory
from app.schemas.market import MarketKey
from app.services.backtest.instruments import resolve_instrument
from app.services.market.market_time import market_timezone
from app.services.market.service import market_service
from app.services.market.symbols import symbol_cache
from app.services.market.trading_calendar import is_trading_day, latest_closed_session
from app.services.notify.channels import send_channel
from app.services.notify.service import enabled_channels
from app.services.simulation.futures_sessions import futures_signal_times
from app.services.simulation.signal_details import build_detail, summarize_details

Slot = Literal["morning", "close", "night"]

ACTION_CN: dict[str, str] = {
    "open_long": "开多",
    "open_short": "开空",
    "close": "平仓",
    "hold": "持有不动",
    "flat": "空仓",
    "mixed": "多标的混合",
}
_ACTIONABLE = {"open_long", "open_short", "close"}
_POSITION_CN = {1: "多头", -1: "空头", 0: "空仓"}
_SLOT_CN = {"morning": "早盘", "close": "收盘", "night": "夜盘"}
_STATE_KEYS: dict[Slot, str] = {
    "morning": "last_morning",
    "close": "last_close",
    "night": "last_night",
}
_MORNING_GRACE = timedelta(hours=3)
_CLOSE_GRACE = timedelta(minutes=10)


@dataclass(slots=True)
class SignalPushResult:
    account_id: int
    slot: Slot
    action: str = ""
    action_cn: str = ""
    message: str = ""
    saved_path: str = ""
    dispatched: bool = False
    reason: str = ""
    catch_up: bool = False
    channels: list[dict[str, Any]] = field(default_factory=list)


# ------------------------------------------------------------------ 动作语义
def sign(value: Any) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    if number > 1e-9:
        return 1
    if number < -1e-9:
        return -1
    return 0


def derive_action(current: int, target: int) -> str:
    """由「当前 / 上一目标」与「新目标」推断开多 / 开空 / 平仓 / 持有 / 空仓。"""
    if target == 0:
        return "close" if current != 0 else "flat"
    if target == current:
        return "hold"
    return "open_long" if target > 0 else "open_short"


def summarize_actions(actions: dict[str, str]) -> str:
    values = {value for value in actions.values() if value}
    if not values:
        return ""
    if len(values) == 1:
        return values.pop()
    return "mixed"


def action_label(action: str, target: int = 0) -> str:
    text = ACTION_CN.get(action, action or "--")
    if action in {"hold", "open_long", "open_short"}:
        return f"{text}（{_POSITION_CN.get(target, '未知')}）" if action == "hold" else text
    return text


def _active_symbols(
    targets: dict[str, float],
    positions: dict[str, float],
    prior: dict[str, float] | None = None,
) -> set[str]:
    """只保留有目标、有持仓或上一目标非零的标的。

    组合策略的 ``last_targets`` 会包含整个候选池（未选中的都是 0），
    信号推送不能把几百个 0 目标全部列出来。
    """
    active = {
        str(symbol)
        for symbol, value in targets.items()
        if abs(float(value)) > 1e-9
    }
    active |= {
        str(symbol)
        for symbol, value in positions.items()
        if abs(float(value)) > 1e-9
    }
    if prior:
        active |= {
            str(symbol)
            for symbol, value in prior.items()
            if abs(float(value)) > 1e-9
        }
    return active


def _position_mismatch_notes(
    rows: list[dict[str, Any]],
    positions: dict[str, float],
) -> list[str]:
    """目标仓位与仿真持仓方向不一致时给出提示（常见于资金 / 保证金不足）。"""
    mismatched = [
        f"{row.get('name')}（{row['symbol']}）" if row.get("name") else str(row["symbol"])
        for row in rows
        if int(row["target"]) != 0
        and sign(positions.get(str(row["symbol"]), 0.0)) != int(row["target"])
    ]
    if not mismatched:
        return []
    return [
        "仿真账本持仓与信号目标不一致（"
        + ", ".join(mismatched)
        + "），可能是可用资金 / 保证金不足，请核对账户本金与手数"
    ]


# ------------------------------------------------------------------ 时间与参数
def _parse_clock(text: Any) -> dt_time | None:
    value = str(text or "").strip()
    if not value:
        return None
    try:
        hour, minute = value.split(":", 1)
        parsed = dt_time(int(hour), int(minute))
    except (TypeError, ValueError):
        return None
    return parsed


def _slot_times(
    execution: dict[str, Any],
    market: MarketKey,
    symbol: str,
) -> tuple[dt_time, dt_time, dt_time | None]:
    morning = (
        _parse_clock(execution.get("signal_push_morning"))
        or _parse_clock(settings.simulation_signal_morning_time)
        or dt_time(8, 55)
    )
    if market is MarketKey.FUTURES:
        defaults = futures_signal_times(symbol)
        close = _parse_clock(execution.get("signal_push_close")) or defaults.day
        night = _parse_clock(execution.get("signal_push_night")) or defaults.night
    else:
        close = (
            _parse_clock(execution.get("signal_push_close"))
            or _parse_clock(settings.simulation_signal_close_time)
            or dt_time(15, 5)
        )
        night = None
    if close <= morning:
        close = (
            futures_signal_times(symbol).day
            if market is MarketKey.FUTURES
            else dt_time(15, 5)
        )
    return morning, close, night


def _night_session_date(
    market: MarketKey,
    now: datetime,
) -> str | None:
    """Return the trading date represented by the currently relevant night session."""
    today = now.date()
    if now.time() >= dt_time(18, 0):
        tomorrow = today + timedelta(days=1)
        if is_trading_day(market, now=now, day=today) and is_trading_day(
            market, now=now, day=tomorrow
        ):
            return tomorrow.isoformat()
        return None
    previous = today - timedelta(days=1)
    if is_trading_day(market, now=now, day=previous) and is_trading_day(
        market, now=now, day=today
    ):
        return today.isoformat()
    return None


def _within_window(now: datetime, target: dt_time, grace: timedelta) -> bool:
    started_at = now.replace(
        hour=target.hour,
        minute=target.minute,
        second=0,
        microsecond=0,
    )
    return started_at <= now < started_at + grace


def _active_target_values(targets: dict[str, float]) -> dict[str, float]:
    return {
        str(symbol): round(float(value), 6)
        for symbol, value in targets.items()
        if abs(float(value)) > 1e-9
    }


def _latest_push_snapshot(state: dict[str, Any]) -> dict[str, Any]:
    snapshots = [
        dict(state[key])
        for key in _STATE_KEYS.values()
        if isinstance(state.get(key), dict)
    ]
    if not snapshots:
        return {}
    return max(
        snapshots,
        key=lambda item: str(item.get("at") or item.get("date") or ""),
    )


def _targets_match_last_delivery(
    state: dict[str, Any],
    targets: dict[str, float],
) -> bool:
    current = _active_target_values(targets)
    last_delivered = state.get("last_delivered")
    if isinstance(last_delivered, dict):
        previous = _active_target_values(last_delivered.get("targets") or {})
        return current == previous

    # Compatibility for state written before ``last_delivered`` was introduced.
    # Legacy per-slot targets store direction only, so exact weighted portfolios
    # are sent once more before strict weight-level deduplication takes over.
    previous_snapshot = _latest_push_snapshot(state)
    if not previous_snapshot:
        return False
    raw_previous = previous_snapshot.get("weights") or previous_snapshot.get("targets")
    if not isinstance(raw_previous, dict):
        return False
    previous = _active_target_values(raw_previous)
    if current == previous == {}:
        return True
    values = [*current.values(), *previous.values()]
    return set(current) == set(previous) and all(abs(value) == 1 for value in values)


def _push_state(account: SimulationAccount) -> dict[str, Any]:
    execution = dict(account.execution or {})
    raw = execution.get("signal_push")
    return dict(raw) if isinstance(raw, dict) else {}


# ------------------------------------------------------------------ 文案
def _price_text(value: float, market: MarketKey) -> str:
    if market is MarketKey.FUTURES:
        return f"{value:,.0f}"
    return f"{value:,.2f}"


def _decision_text(action: str, target: int) -> str:
    if action == "hold":
        return "持有"
    return ACTION_CN.get(action) or action_label(action, target)


def _weight_text(weight: float, target: int) -> str:
    """仓位文案：多头 ``仓位 20.00%``，空头 ``仓位 20.00%（空）``。"""
    value = abs(float(weight or 0.0))
    if value <= 1e-9:
        return ""
    side = "（空）" if target < 0 else ""
    return f"仓位 {value:.2%}{side}"


def _quantity_text(value: float) -> str:
    """持仓数量：整数不带小数，碎股/零头保留两位。"""
    number = float(value or 0.0)
    if abs(number - round(number)) < 1e-6:
        return f"{number:,.0f}"
    return f"{number:,.2f}"


def _important_note(note: str) -> str:
    markers = ("失败", "尚未", "不足", "不一致", "未就绪", "数据", "风险")
    parts = [
        part.strip()
        for part in str(note or "").split("；")
        if part.strip() and any(marker in part for marker in markers)
    ]
    return "；".join(parts)


def format_signal_message(
    *,
    title: str,
    account_name: str,
    strategy_name: str,
    market: MarketKey,
    slot: Slot,
    signal_date: str,
    rows: list[dict[str, Any]],
    equity: float,
    initial_capital: float = 0.0,
    note: str = "",
    details: dict[str, dict[str, Any]] | None = None,
    catch_up: bool = False,
) -> str:
    del account_name, strategy_name
    suffix = "（补发）" if catch_up else ""
    lines = [f"【{title} · {_SLOT_CN[slot]}】{signal_date}{suffix}"]
    if catch_up:
        lines.append("补发：错过定时推送，信号可能滞后，请结合最新行情使用")
    if not rows:
        lines.append("空仓｜无符合条件的标的")
    for row in rows:
        symbol = str(row["symbol"])
        name = str(row.get("name") or "").strip()
        instrument = f"{symbol} {name}" if name else symbol
        action = str(row.get("action") or "")
        target = int(row.get("target", 0))
        price = float(row.get("price") or 0.0)
        segments = [f"{instrument}：{_decision_text(action, target)}"]
        # 开仓 / 持有要能看到目标仓位；平仓要能看到平仓价。
        if action in {"open_long", "open_short", "hold"}:
            weight_text = _weight_text(float(row.get("weight") or 0.0), target)
            if weight_text:
                segments.append(weight_text)
        if action == "close":
            if price > 0:
                segments.append(f"平仓价 {_price_text(price, market)}")
        elif action != "flat" and price > 0:
            segments.append(f"价格 {_price_text(price, market)}")
        lines.append("｜".join(segments))
        detail = (details or {}).get(symbol)
        if detail and action == "close" and detail.get("pnl") is not None:
            lines.append(
                "  └ 成本 "
                f"{_price_text(float(detail.get('avg_price') or 0), market)}｜"
                f"损益 {_money(float(detail['pnl']))}｜"
                f"收益率 {float(detail.get('pnl_pct') or 0):+.2%}｜"
                f"持有 {detail.get('holding_text') or '—'}"
            )
        elif detail and action == "hold" and detail.get("pnl") is not None:
            # 持有不动也要看到当前持仓成本、浮盈亏和收益率。
            lines.append(
                "  └ 数量 "
                f"{_quantity_text(float(detail.get('quantity') or 0.0))}｜"
                f"成本 {_price_text(float(detail.get('avg_price') or 0), market)}｜"
                f"损益 {_money(float(detail['pnl']))}｜"
                f"收益率 {float(detail.get('pnl_pct') or 0):+.2%}｜"
                f"持有 {detail.get('holding_text') or '—'}"
            )
    flat_detail_map = {
        str(item.get("symbol")): item
        for item in (details or {}).values()
        if item and str(item.get("action") or "") == "close" and item.get("pnl") is not None
    }
    if flat_detail_map:
        total = summarize_details(flat_detail_map)
        pct = f"｜收益率 {float(total['pnl_pct']):+.2%}" if total.get("pnl_pct") is not None else ""
        lines.append(
            f"平仓合计：{total['count']} 只｜损益 {_money(float(total['pnl'] or 0))}{pct}"
            f"｜平均持有 {total.get('holding_text') or '—'}"
        )
    # 仍在持有的标的：给出组合层面的浮动损益与收益率。
    hold_detail_map = {
        str(item.get("symbol")): item
        for item in (details or {}).values()
        if item and str(item.get("action") or "") == "hold" and item.get("pnl") is not None
    }
    if hold_detail_map:
        total = summarize_details(hold_detail_map)
        pct = f"｜收益率 {float(total['pnl_pct']):+.2%}" if total.get("pnl_pct") is not None else ""
        lines.append(
            f"持仓合计：{total['count']} 只｜损益 {_money(float(total['pnl'] or 0))}{pct}"
        )
    if equity > 0:
        total_return = equity / initial_capital - 1.0 if initial_capital > 0 else None
        suffix = f"｜总收益率 {total_return:+.2%}" if total_return is not None else ""
        lines.extend(("", f"总资产 {equity:,.2f}{suffix}"))
    warning = _important_note(note)
    if warning:
        lines.append(f"注意：{warning}")
    return "\n".join(lines)


def _money(value: float) -> str:
    return f"{value:+,.2f}"


# ------------------------------------------------------------------ 推送服务
class SimulationSignalNotifier:
    """每个运行中的仿真账户按适用交易时段推送信号。"""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._last_check: datetime | None = None

    async def push_due(self) -> int:
        """扫描运行中的账户，对到点的早盘、日盘收盘和夜盘信号执行推送。"""
        if not settings.simulation_signal_push_enabled:
            return 0
        now = datetime.now()
        if self._last_check and (now - self._last_check).total_seconds() < 30:
            return 0
        self._last_check = now

        async with SessionFactory() as session:
            rows = list(
                (
                    await session.execute(
                        select(SimulationAccount.id, SimulationAccount.execution).where(
                            SimulationAccount.status == "running"
                        )
                    )
                ).all()
            )
        pushed = 0
        for account_id, execution in rows:
            config = dict(execution or {})
            if not config.get("signal_push_enabled", True):
                continue
            # 周频外部调度账户由各自的脚本发布信号，不参与日内早晚推送。
            if config.get("external_scheduler"):
                continue
            try:
                result = await self.push_account(int(account_id))
            except Exception as exc:  # noqa: BLE001 - 单账户失败不阻塞其它账户
                logger.warning("仿真账户 {} 信号推送失败：{}", account_id, exc)
                continue
            if result.message:
                pushed += 1
        return pushed

    async def push_account(
        self,
        account_id: int,
        slot: Slot | None = None,
        *,
        force: bool = False,
        evaluate: bool = True,
    ) -> SignalPushResult:
        async with self._lock:
            async with SessionFactory() as session:
                account = await session.get(SimulationAccount, account_id)
                if account is None:
                    raise ValueError("仿真账户不存在")
                market = MarketKey(account.market)
                zone = market_timezone(market)
                now = datetime.now(zone)
                execution = dict(account.execution or {})
                if not force and account.status != "running":
                    return SignalPushResult(account_id, slot or "morning", reason="not_running")
                if not force and not execution.get("signal_push_enabled", True):
                    return SignalPushResult(account_id, slot or "morning", reason="disabled")
                if not force and execution.get("external_scheduler"):
                    return SignalPushResult(account_id, slot or "morning", reason="external_scheduler")
                if (
                    not force
                    and settings.simulation_signal_weekdays_only
                    and not is_trading_day(market, now=now)
                ):
                    return SignalPushResult(account_id, slot or "morning", reason="holiday")

                symbol = account.symbol
                morning_at, close_at, night_at = _slot_times(
                    execution,
                    market,
                    symbol,
                )
                night_date = _night_session_date(market, now) if night_at else None
                catch_up = False
                if slot is None:
                    slot = self._due_slot(
                        execution,
                        now,
                        morning_at,
                        close_at,
                        night_at,
                        night_date,
                    )
                    if slot is None:
                        # 到点窗口已过（服务重启 / 长时间离线 / 调度漏跑）时补发：
                        # 判断今天该发而未发的时段，补发一条并标记「补发」。
                        slot = self._missed_slot(
                            execution,
                            now,
                            morning_at,
                            close_at,
                            night_at,
                            night_date,
                        )
                        catch_up = slot is not None
                    if slot is None:
                        return SignalPushResult(account_id, "morning", reason="not_due")
                today = now.date().isoformat()
                signal_date = (
                    night_date
                    if slot == "night" and night_date is not None
                    else today
                )
                if (
                    not force
                    and execution.get(f"signal_push_last_{slot}") == signal_date
                ):
                    return SignalPushResult(account_id, slot, reason="already_sent")
                prior_targets = {
                    str(key): float(value)
                    for key, value in (account.last_targets or {}).items()
                }
                account_name = account.name
                strategy_name = await self._strategy_name(session, account)
                # 组合账户的 symbol 是策略标识（如 LS_MOM3），不是可交易标的；
                # 单标的账户才在空仓时保留合约/标的名。
                is_portfolio = bool(execution.get("symbols")) or len(
                    account.last_targets or {}
                ) > 1
                primary_symbol = "" if is_portfolio else symbol

            error_note = ""
            pnl_error_note = ""
            evaluation_refreshed = False
            if slot in {"close", "night"} and evaluate:
                # 收盘 / 夜盘信号必须先拿到最新目标；失败时仍用最近一次结果兜底。
                try:
                    from app.services.simulation.service import simulation_service

                    await simulation_service.run_account(account_id, force=True)
                    evaluation_refreshed = True
                except Exception as exc:  # noqa: BLE001 - 行情 / 策略异常时仍发送兜底信号
                    error_note = f"策略重跑失败（{type(exc).__name__}），本次使用最近一次目标"
                    logger.warning(
                        "仿真账户 {} {}重跑失败：{}",
                        account_id,
                        _SLOT_CN[slot],
                        exc,
                    )

            if not evaluation_refreshed:
                try:
                    from app.services.simulation.service import simulation_service

                    await simulation_service.refresh_pnl_now(account_id)
                except Exception as exc:  # noqa: BLE001 - 损益刷新失败不应阻断信号发送
                    pnl_error_note = f"损益快照刷新失败（{type(exc).__name__}）"
                    logger.warning(
                        "仿真账户 {} 补发信号前损益刷新失败：{}",
                        account_id,
                        exc,
                    )

            async with SessionFactory() as session:
                account = await session.get(SimulationAccount, account_id)
                if account is None:
                    raise ValueError("仿真账户不存在")
                equity = float(account.equity)
                state = _push_state(account)
                prior_state = dict(
                    state.get("last_night")
                    or state.get("last_close")
                    or {}
                )
                targets = {
                    str(key): float(value)
                    for key, value in (account.last_targets or {}).items()
                }
                if not targets and symbol:
                    targets = {symbol: 0.0}
                positions = await self._positions(session, account.id)
                if slot == "morning":
                    rows, prices, actions, changed, bar_time, note = await self._morning_rows(
                        account,
                        market,
                        targets,
                        prior_state,
                        positions,
                        primary_symbol=primary_symbol,
                    )
                else:
                    # 优先用「昨天收盘推送给用户的目标」做对比；没有历史状态时
                    # 才退回到本次强制重跑前的账户目标。
                    signal_prior = prior_targets
                    if (
                        prior_state.get("targets")
                        and str(prior_state.get("date") or "") < signal_date
                    ):
                        signal_prior = {
                            str(key): float(value)
                            for key, value in (prior_state.get("targets") or {}).items()
                        }
                    rows, prices, actions, changed, bar_time, note = await self._close_rows(
                        session,
                        account,
                        market,
                        targets,
                        signal_prior,
                        positions,
                        primary_symbol=primary_symbol,
                        slot=slot,
                    )
                if error_note:
                    note = f"{note}；{error_note}" if note else error_note
                if pnl_error_note:
                    note = f"{note}；{pnl_error_note}" if note else pnl_error_note
                detail_actions = {
                    str(row["symbol"]): str(row.get("action") or "") for row in rows
                }
                details = await self._position_details(
                    session,
                    account,
                    {str(row["symbol"]) for row in rows},
                    prices,
                    actions=detail_actions,
                    as_of=now,
                )
                for row in rows:
                    detail = details.get(str(row["symbol"]))
                    if not detail:
                        continue
                    row["name"] = row.get("name") or detail.get("name") or ""
                    row["pnl"] = detail.get("pnl")
                    row["pnl_pct"] = detail.get("pnl_pct")
                    row["holding_text"] = detail.get("holding_text") or ""
                action_summary = summarize_actions(actions) or ("flat" if not rows else "")
                active_targets = _active_target_values(targets)
                always_push_session = (
                    slot == "close"
                    and bool(execution.get("signal_push_close_always", False))
                ) or (
                    slot == "night"
                    and bool(execution.get("signal_push_night_always", False))
                )
                unchanged = not force and not always_push_session and _targets_match_last_delivery(
                    state,
                    targets,
                )
                message = format_signal_message(
                    title=self._title(account, strategy_name),
                    account_name=account_name,
                    strategy_name=strategy_name,
                    market=market,
                    slot=slot,
                    signal_date=signal_date,
                    rows=rows,
                    equity=equity,
                    initial_capital=float(account.notional_capital or 0.0),
                    note=note,
                    details=details,
                    catch_up=catch_up,
                )
                saved_path = self._save_outbox(
                    account,
                    signal_date,
                    slot,
                    message,
                    rows,
                    actions,
                    details=details,
                    catch_up=catch_up,
                )
                if unchanged:
                    channels: list[dict[str, Any]] = []
                    reason = "unchanged"
                    dispatched = False
                else:
                    channels, reason = await self._deliver(message, account_id=account.id)
                    dispatched = any(item["sent"] for item in channels)

                await self._persist_signal(
                    session,
                    account,
                    slot=slot,
                    today=signal_date,
                    targets={row["symbol"]: row["target"] for row in rows},
                    prices=prices,
                    action=action_summary,
                    changed=changed,
                    bar_time=bar_time,
                    event_time=now.isoformat(timespec="seconds"),
                    details=details,
                    catch_up=catch_up,
                )
                state[_STATE_KEYS[slot]] = {
                    "date": signal_date,
                    "at": now.isoformat(timespec="seconds"),
                    "targets": {row["symbol"]: row["target"] for row in rows},
                    "weights": active_targets,
                    "actions": actions,
                    "prices": prices,
                    "bar": bar_time,
                    "action": action_summary,
                    "saved_path": saved_path,
                    "reason": reason,
                }
                if dispatched:
                    state["last_delivered"] = {
                        "date": signal_date,
                        "at": now.isoformat(timespec="seconds"),
                        "slot": slot,
                        "targets": active_targets,
                        "action": action_summary,
                    }
                execution = dict(account.execution or {})
                execution["signal_push"] = state
                execution[f"signal_push_last_{slot}"] = signal_date
                account.execution = execution
                primary_target = next(
                    (
                        int(row["target"])
                        for row in rows
                        if str(row["symbol"]) == account.symbol
                    ),
                    int(rows[0]["target"]) if rows else 0,
                )
                summary = action_label(action_summary, primary_target)
                target_text = ", ".join(
                    (f"{row['name']}（{row['symbol']}）" if row.get("name") else row["symbol"])
                    + f"={int(row['target']):+d}"
                    for row in rows
                )
                sent_count = sum(1 for item in channels if item["sent"])
                slot_label = ("补发" if catch_up else "") + _SLOT_CN[slot]
                if unchanged:
                    log_message = (
                        f"{slot_label}信号无变化，跳过推送 · "
                        f"{target_text or '空仓'} · 存档 {saved_path}"
                    )
                else:
                    log_message = (
                        f"{slot_label}信号：{summary} · {target_text} · "
                        f"推送 {sent_count}/{len(channels)} 渠道 · 存档 {saved_path}"
                    )
                session.add(
                    SimulationLog(
                        simulation_id=account.id,
                        level="info",
                        message=log_message,
                    )
                )
                await session.commit()

                return SignalPushResult(
                    account_id=account_id,
                    slot=slot,
                    action=action_summary,
                    action_cn=ACTION_CN.get(action_summary, ""),
                    message=message,
                    saved_path=saved_path,
                    dispatched=dispatched,
                    reason=reason,
                    catch_up=catch_up,
                    channels=channels,
                )

    # -------------------------------------------------------------- 到点判断
    @staticmethod
    def _due_slot(
        execution: dict[str, Any],
        now: datetime,
        morning_at: dt_time,
        close_at: dt_time,
        night_at: dt_time | None = None,
        night_date: str | None = None,
    ) -> Slot | None:
        today = now.date().isoformat()
        if (
            night_at is not None
            and night_date is not None
            and _within_window(now, night_at, _CLOSE_GRACE)
        ):
            if execution.get("signal_push_last_night") == night_date:
                return None
            return "night"
        if _within_window(now, close_at, _CLOSE_GRACE):
            if execution.get("signal_push_last_close") == today:
                return None
            return "close"
        if now.time() < morning_at:
            return None
        if execution.get("signal_push_last_morning") == today:
            return None
        latest_morning = now.replace(
            hour=morning_at.hour,
            minute=morning_at.minute,
            second=0,
            microsecond=0,
        ) + _MORNING_GRACE
        if now > latest_morning:
            # 早盘窗口已过（服务重启 / 长时间离线），避免下午补发一条「早盘」信号。
            return None
        return "morning"

    @staticmethod
    def _missed_slot(
        execution: dict[str, Any],
        now: datetime,
        morning_at: dt_time,
        close_at: dt_time,
        night_at: dt_time | None = None,
        night_date: str | None = None,
    ) -> Slot | None:
        """返回「已过点但尚未发送」的时段，用于服务重启 / 调度漏跑后的补发。"""
        today = now.date().isoformat()
        # 收盘信号：当天收盘点已过、且仍在当天（留到 23:30，避免次日补发旧信号）。
        if (
            now.time() >= close_at
            and now.time() < dt_time(23, 30)
            and execution.get("signal_push_last_close") != today
        ):
            return "close"
        # 夜盘信号：夜盘点已到（或已跨零点凌晨）且未发送，补到早盘前。
        if (
            night_at is not None
            and night_date is not None
            and execution.get("signal_push_last_night") != night_date
            and (now.time() >= night_at or now.time() < morning_at)
        ):
            return "night"
        return None

    # -------------------------------------------------------------- 数据组装
    @staticmethod
    async def _strategy_name(session: Any, account: SimulationAccount) -> str:
        if account.strategy_id is None:
            return ""
        strategy = await session.get(Strategy, account.strategy_id)
        return strategy.name if strategy is not None else ""

    @staticmethod
    def _title(account: SimulationAccount, strategy_name: str) -> str:
        if strategy_name:
            return strategy_name.split(" · ")[0]
        return account.name.split(" · ")[0]

    @staticmethod
    async def _positions(session: Any, account_id: int) -> dict[str, float]:
        rows = list(
            (
                await session.execute(
                    select(SimulationPosition).where(
                        SimulationPosition.simulation_id == account_id
                    )
                )
            )
            .scalars()
            .all()
        )
        return {row.symbol: float(row.quantity) for row in rows}

    @staticmethod
    def _multiplier(
        account: SimulationAccount,
        symbol: str,
        execution: dict[str, Any],
        price: float,
    ) -> float:
        market = MarketKey(account.market)
        if market in (MarketKey.A_SHARE, MarketKey.FUTURES):
            try:
                spec = resolve_instrument(
                    market,
                    symbol,
                    contract_multiplier=execution.get("contract_multiplier"),
                    margin_rate=execution.get("margin_rate"),
                    lot_size=execution.get("lot_size"),
                    tick_size=execution.get("tick_size"),
                    commission_rate=execution.get("commission_rate"),
                    min_commission=execution.get("min_commission"),
                    stamp_duty=execution.get("stamp_duty"),
                    commission_per_lot=execution.get("commission_per_lot"),
                    close_today_commission_rate=execution.get("close_today_commission_rate"),
                )
                return float(spec.contract_multiplier or 1.0)
            except Exception:  # noqa: BLE001 - 合约信息缺失时按乘数 1 处理
                pass
        return float(execution.get("contract_multiplier") or 1.0)

    async def _position_details(
        self,
        session: Any,
        account: SimulationAccount,
        symbols: set[str],
        prices: dict[str, float],
        *,
        actions: dict[str, str] | None = None,
        as_of: datetime | None = None,
    ) -> dict[str, dict[str, Any]]:
        """按当前仿真持仓生成逐标的明细（名称/成本/参考价/盈亏/持有时间）。"""
        if not symbols:
            return {}
        rows = list(
            (
                await session.execute(
                    select(SimulationPosition).where(
                        SimulationPosition.simulation_id == account.id,
                        SimulationPosition.symbol.in_(sorted(symbols)),
                    )
                )
            )
            .scalars()
            .all()
        )
        execution = dict(account.execution or {})
        details: dict[str, dict[str, Any]] = {}
        for row in rows:
            price = float(prices.get(row.symbol) or 0.0)
            if price <= 0:
                price = float(row.last_price or row.avg_price or 0.0)
            details[row.symbol] = build_detail(
                symbol=row.symbol,
                name=row.name,
                quantity=float(row.quantity),
                avg_price=float(row.avg_price),
                price=price,
                multiplier=self._multiplier(account, row.symbol, execution, price),
                opened_at=row.opened_at,
                action=str((actions or {}).get(row.symbol) or ""),
                as_of=as_of,
                source="estimate",
            )
        return details

    @staticmethod
    async def _latest_plan_prices(session: Any, account_id: int) -> dict[str, float]:
        row = await session.scalar(
            select(SimulationSignal)
            .where(
                SimulationSignal.simulation_id == account_id,
                SimulationSignal.slot == "bar",
            )
            .order_by(SimulationSignal.id.desc())
            .limit(1)
        )
        return {str(key): float(value) for key, value in ((row.prices or {}) if row else {}).items()}

    async def _reference_prices(
        self,
        market: MarketKey,
        symbols: list[str],
        fallback: dict[str, float],
    ) -> dict[str, float]:
        semaphore = asyncio.Semaphore(6)

        async def one(symbol: str) -> tuple[str, float]:
            async with semaphore:
                try:
                    quote = await market_service.quote(market, symbol)
                    if quote.price > 0:
                        return symbol, float(quote.price)
                except Exception:  # noqa: BLE001 - 取价失败不阻塞信号文案
                    pass
            return symbol, float(fallback.get(symbol, 0.0))

        rows = await asyncio.gather(*(one(symbol) for symbol in symbols))
        return dict(rows)

    async def _morning_rows(
        self,
        account: SimulationAccount,
        market: MarketKey,
        targets: dict[str, float],
        last_close: dict[str, Any],
        positions: dict[str, float],
        *,
        primary_symbol: str = "",
    ) -> tuple[list[dict[str, Any]], dict[str, float], dict[str, str], bool, str, str]:
        prior = {str(key): float(value) for key, value in (last_close.get("targets") or {}).items()}
        active = _active_symbols(targets, positions, prior)
        if not active and primary_symbol:
            active = {primary_symbol}
        symbols = sorted(active)
        bar_time = account.last_market_time or str(last_close.get("bar") or "")
        if not symbols:
            return [], {}, {}, False, bar_time, "全市场无符合条件的标的，空仓"
        names = symbol_cache.name_map(market, symbols)
        stored = {str(key): str(value) for key, value in (last_close.get("actions") or {}).items()}
        fallback_prices = {str(k): float(v) for k, v in (last_close.get("prices") or {}).items()}
        prices = await self._reference_prices(market, symbols, fallback_prices)
        rows: list[dict[str, Any]] = []
        actions: dict[str, str] = {}
        for symbol in symbols:
            target = sign(targets.get(symbol, 0))
            previous = sign(prior.get(symbol, 0))
            if prior:
                if target != previous:
                    action = derive_action(previous, target)
                else:
                    action = stored.get(symbol) or derive_action(previous, target)
            else:
                action = derive_action(sign(positions.get(symbol, 0)), target)
            actions[symbol] = action
            rows.append(
                {
                    "symbol": symbol,
                    "name": names.get(symbol, ""),
                    "target": target,
                    "previous_target": previous if prior else None,
                    "action": action,
                    "price": prices.get(symbol, 0.0),
                    "weight": float(targets.get(symbol, 0.0)),
                    "position": positions.get(symbol, 0.0),
                    "bar": bar_time,
                }
            )
        changed = any(action in _ACTIONABLE for action in actions.values())
        notes = ["按上一交易日收盘信号执行；目标未变时显示持有不动"]
        if not prior:
            notes = ["首次生成今日执行信号，动作按当前仿真持仓与目标推断"]
        notes.extend(_position_mismatch_notes(rows, positions))
        expected = latest_closed_session(market)
        if (
            bar_time
            and expected is not None
            and bar_time[:10] < expected.isoformat()
        ):
            notes.append(
                f"日线尚未更新到最近收盘日（最近信号K线 {bar_time[:10]}），"
                "开盘价以实际成交为准"
            )
        return rows, prices, actions, changed, bar_time, "；".join(notes)

    async def _close_rows(
        self,
        session: Any,
        account: SimulationAccount,
        market: MarketKey,
        targets: dict[str, float],
        prior_targets: dict[str, float],
        positions: dict[str, float],
        *,
        primary_symbol: str = "",
        slot: Literal["close", "night"] = "close",
    ) -> tuple[list[dict[str, Any]], dict[str, float], dict[str, str], bool, str, str]:
        active = _active_symbols(targets, positions, prior_targets)
        if not active and primary_symbol:
            active = {primary_symbol}
        symbols = sorted(active)
        bar_time = account.last_market_time
        if not symbols:
            return [], {}, {}, False, bar_time, "全市场无符合条件的标的，空仓"
        names = symbol_cache.name_map(market, symbols)
        plan_prices = await self._latest_plan_prices(session, account.id)
        if not plan_prices:
            plan_prices = await self._reference_prices(market, symbols, {})
        rows: list[dict[str, Any]] = []
        actions: dict[str, str] = {}
        for symbol in symbols:
            target = sign(targets.get(symbol, 0))
            previous = sign(prior_targets.get(symbol, 0))
            action = derive_action(previous, target)
            actions[symbol] = action
            rows.append(
                {
                    "symbol": symbol,
                    "name": names.get(symbol, ""),
                    "target": target,
                    "previous_target": previous,
                    "action": action,
                    "price": plan_prices.get(symbol, 0.0),
                    "weight": float(targets.get(symbol, 0.0)),
                    "position": positions.get(symbol, 0.0),
                    "bar": bar_time,
                }
            )
        changed = any(action in _ACTIONABLE for action in actions.values())
        notes = [
            "夜盘收盘前 10 分钟生成，按当前夜盘行情执行"
            if slot == "night"
            else "日盘收盘信号于下一交易日开盘执行"
        ]
        notes.extend(_position_mismatch_notes(rows, positions))
        if bar_time and bar_time[:10] < datetime.now(market_timezone(market)).date().isoformat():
            notes.append(
                f"今日日线尚未入库，本次基于 {bar_time[:10]} 的收盘数据；"
                "数据更新后仿真会按新目标自动调仓"
            )
        return rows, plan_prices, actions, changed, bar_time, "；".join(notes)

    # -------------------------------------------------------------- 落库 / 投递
    @staticmethod
    async def _persist_signal(
        session: Any,
        account: SimulationAccount,
        *,
        slot: Slot,
        today: str,
        targets: dict[str, float],
        prices: dict[str, float],
        action: str,
        changed: bool,
        bar_time: str,
        event_time: str | None = None,
        details: dict[str, dict[str, Any]] | None = None,
        catch_up: bool = False,
    ) -> None:
        if slot == "night":
            signal_time = event_time or f"{today}T21:00+08:00"
        else:
            signal_time = f"{today}T{'09:00' if slot == 'morning' else '15:00'}"
        source = f"push:{slot}{':late' if catch_up else ''};bar:{(bar_time or 'na')[:10]}"
        existing = await session.scalar(
            select(SimulationSignal).where(
                SimulationSignal.simulation_id == account.id,
                SimulationSignal.signal_time == signal_time,
            )
        )
        normalized_targets = {key: round(float(value), 6) for key, value in targets.items()}
        normalized_prices = {key: round(float(value), 6) for key, value in prices.items()}
        normalized_details = dict(details or {})
        if existing is None:
            session.add(
                SimulationSignal(
                    simulation_id=account.id,
                    signal_time=signal_time,
                    market_time=bar_time,
                    source=source,
                    targets=normalized_targets,
                    prices=normalized_prices,
                    details=normalized_details,
                    slot=slot,
                    action=action,
                    changed=changed,
                    order_count=0,
                )
            )
            return
        existing.market_time = bar_time
        existing.source = source
        existing.targets = normalized_targets
        existing.prices = normalized_prices
        existing.details = normalized_details
        existing.slot = slot
        existing.action = action
        existing.changed = changed

    @staticmethod
    def _save_outbox(
        account: SimulationAccount,
        today: str,
        slot: Slot,
        message: str,
        rows: list[dict[str, Any]],
        actions: dict[str, str],
        *,
        details: dict[str, dict[str, Any]] | None = None,
        catch_up: bool = False,
    ) -> str:
        root = Path(settings.simulation_signal_outbox) / f"sim-{account.id}"
        root.mkdir(parents=True, exist_ok=True)
        path = root / f"{today}-{slot}.txt"
        path.write_text(message, encoding="utf-8")
        record = {
            "account_id": account.id,
            "account_name": account.name,
            "date": today,
            "slot": slot,
            "actions": actions,
            "rows": rows,
            "details": dict(details or {}),
            "catch_up": catch_up,
            "message": message,
            "saved_at": datetime.now().isoformat(timespec="seconds"),
        }
        with (root / "history.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return str(path)

    async def _deliver(self, message: str, *, account_id: int = 0) -> tuple[list[dict[str, Any]], str]:
        if not settings.notify_enabled:
            return [], "push_disabled"
        channels = enabled_channels()
        if not channels:
            return [], "no_channels"

        async def one(channel: str) -> dict[str, Any]:
            try:
                await send_channel(
                    channel,
                    message,
                    meta={"kind": "simulation", "source": f"sim-{account_id}"},
                )
                return {"channel": channel, "enabled": True, "sent": True, "error": ""}
            except Exception as exc:  # noqa: BLE001 - 单个渠道失败不影响其它渠道
                error = type(exc).__name__ if not str(exc) else str(exc)
                logger.warning("仿真信号 {} 渠道发送失败：{}", channel, error)
                return {"channel": channel, "enabled": True, "sent": False, "error": error}

        results = await asyncio.gather(*(one(channel) for channel in channels))
        sent = sum(1 for item in results if item["sent"])
        if sent == 0:
            reason = "failed"
        elif sent < len(results):
            reason = "partial_failure"
        else:
            reason = "sent"
        return list(results), reason


signal_notifier = SimulationSignalNotifier()
