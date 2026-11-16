"""问答编排：自然语言 -> 策略代码 -> 校验 -> 回测 -> 策略落库。

职责划分：

- Deep Agent 负责「理解需求 + 写代码 + 用工具自检」；
- 本模块负责「解析代码 -> 再次校验 -> 调用统一回测内核 -> 持久化」，
  因此问答页产出的策略与回测中心手点出来的结果完全同源。
"""

from __future__ import annotations

import asyncio
import re
import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

from app.core.config import settings
from app.core.logging import logger
from app.db.session import session_scope
from app.schemas.agent import AgentChatRequest, AgentStatus
from app.schemas.market import MarketKey, Period
from app.schemas.strategy import StrategyCreate
from app.services.agent.cache import AGENT_CACHE, invalidate_agent_cache
from app.services.agent.fallback import build_fallback_plan
from app.services.agent.history import QaRecorder
from app.services.agent.model import build_chat_model
from app.services.agent.prompts import SYSTEM_PROMPT, build_user_prompt
from app.services.agent.providers import provider_label
from app.services.agent.tools import QUANT_TOOLS
from app.services.appconfig import app_config
from app.services.backtest.runner import BacktestSpec, execute
from app.services.market.catalog import MARKET_INFO
from app.services.strategy import manager
from app.services.strategy.runtime import StrategyError, strategy_runtime

ADJUST_MARKETS = (MarketKey.A_SHARE, MarketKey.US_STOCK, MarketKey.HK_STOCK)
MAX_EQUITY_POINTS = 300

_CODE_BLOCK = re.compile(r"```(?:python|py)?[ \t]*\r?\n(.*?)```", re.S)


def event(kind: str, **payload: Any) -> dict[str, Any]:
    return {"type": kind, **payload}


# ---------------------------------------------------------------------- 状态
def framework_version() -> str:
    try:
        from importlib.metadata import version  # noqa: PLC0415

        return version("deepagents")
    except Exception:  # noqa: BLE001
        return ""


def agent_status() -> AgentStatus:
    configured = app_config.is_llm_configured()
    cfg = app_config.llm_config()
    hint = "" if configured else "未配置大模型 API Key，问答页将退化为内置规则模板"
    return AgentStatus(
        enabled=settings.agent_enabled,
        configured=configured,
        framework_version=framework_version(),
        provider=cfg["provider"],
        provider_label=provider_label(cfg["provider"]),
        model=cfg["model"],
        base_url=cfg["base_url"],
        auto_backtest=settings.agent_auto_backtest,
        auto_save_strategy=settings.agent_auto_save_strategy,
        default_bars=settings.agent_default_bars,
        hint=hint,
    )


# ---------------------------------------------------------------------- Agent
def build_agent() -> Any:
    """构造（并缓存）内置 deepagents 实例。"""
    from deepagents import create_deep_agent  # noqa: PLC0415
    from langgraph.checkpoint.memory import MemorySaver  # noqa: PLC0415

    cfg = app_config.llm_config()
    cache_key = (
        f"{cfg['provider']}|{cfg['base_url']}|{cfg['model']}|{cfg['temperature']}"
    )
    cached = AGENT_CACHE.get(cache_key)
    if cached is not None:
        return cached

    agent = create_deep_agent(
        model=build_chat_model(),
        tools=list(QUANT_TOOLS),
        system_prompt=SYSTEM_PROMPT,
        checkpointer=MemorySaver(),
        name="quant-strategy-agent",
    )
    AGENT_CACHE.clear()  # 配置变化后只保留最新一个实例
    AGENT_CACHE[cache_key] = agent
    return agent


# ---------------------------------------------------------------------- 解析
def _looks_like_strategy_code(code: str) -> bool:
    if not code:
        return False
    return ("class AkQuantStrategy" in code or "(Strategy)" in code or "(aq.Strategy)" in code) and any(
        name in code
        for name in (
            "evaluate_signals",
            "evaluate_weights",
            "evaluate_portfolio_weights",
        )
    )


def extract_strategy_code(text: str) -> str:
    if not text:
        return ""
    blocks = [block.strip() for block in _CODE_BLOCK.findall(text)]
    for block in reversed(blocks):
        if _looks_like_strategy_code(block):
            return block
    if _looks_like_strategy_code(text):
        index = text.find("import ")
        class_index = text.find("class ")
        head = index if index != -1 and index < class_index else class_index
        return text[head:].strip() if head != -1 else ""
    return ""


def code_from_messages(messages: list[Any]) -> str:
    """兜底：从工具调用参数里取最后一段策略代码。"""
    found = ""
    for message in messages:
        for call in getattr(message, "tool_calls", None) or []:
            args = call.get("args") if isinstance(call, dict) else None
            if isinstance(args, dict) and isinstance(args.get("code"), str):
                candidate = args["code"]
                if _looks_like_strategy_code(candidate):
                    found = candidate
    return found


def context_from_messages(messages: list[Any]) -> dict[str, Any]:
    """从 Agent 的工具调用里推断它实际使用的市场 / 标的 / 周期。"""
    context: dict[str, Any] = {}
    for message in messages:
        for call in getattr(message, "tool_calls", None) or []:
            name = call.get("name") if isinstance(call, dict) else None
            args = call.get("args") if isinstance(call, dict) else None
            if not isinstance(args, dict):
                continue
            if name in ("get_market_overview", "preview_backtest") and args.get("market"):
                context["market"] = args.get("market")
                context["symbol"] = args.get("symbol")
                context["period"] = args.get("period")
                if args.get("bars"):
                    context["bars"] = args.get("bars")
    return context


def strip_code_blocks(text: str) -> str:
    cleaned = _CODE_BLOCK.sub("", text or "")
    return cleaned.strip()


def _message_text(message: Any) -> str:
    if message is None:
        return ""
    content = getattr(message, "content", message)
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
        return "".join(parts)
    return str(content)


def _model_output_text(output: Any) -> str:
    if output is None:
        return ""
    generations = getattr(output, "generations", None)
    if generations:
        try:
            return _message_text(generations[0][0].message)
        except (IndexError, AttributeError, TypeError):
            return ""
    return _message_text(output)


def _short(value: Any, limit: int = 160) -> str:
    text = value if isinstance(value, str) else str(value)
    text = " ".join(text.split())
    return text[:limit] + ("…" if len(text) > limit else "")


# ---------------------------------------------------------------------- 上下文
def resolve_context(
    request: AgentChatRequest, context: dict[str, Any] | None = None
) -> tuple[MarketKey, str, Period, int]:
    inferred = context or {}
    market = request.market or _safe_market(inferred.get("market")) or MarketKey.A_SHARE
    info = MARKET_INFO.get(market)
    default_symbols = list(getattr(info, "default_symbols", []) or [])
    symbol = (
        request.symbol
        or (str(inferred.get("symbol")) if inferred.get("symbol") else "")
        or (default_symbols[0] if default_symbols else "600519")
    )
    periods = list(getattr(info, "periods", []) or [])
    period = request.period or _safe_period(inferred.get("period")) or (periods[0] if periods else Period.D1)
    bars = request.bars or int(inferred.get("bars") or 0) or settings.agent_default_bars
    return market, symbol, period, bars


def _safe_market(raw: Any) -> MarketKey | None:
    if raw is None or raw == "":
        return None
    try:
        return MarketKey(str(raw))
    except ValueError:
        return None


def _safe_period(raw: Any) -> Period | None:
    if raw is None or raw == "":
        return None
    try:
        return Period(str(raw))
    except ValueError:
        return None


def _strategy_name(request: AgentChatRequest) -> str:
    if request.name:
        base = request.name.strip()
        return f"{base}-{uuid.uuid4().hex[:4]}"
    return f"AI 策略 {datetime.now():%m-%d %H:%M:%S}-{uuid.uuid4().hex[:4]}"


def _downsample(points: list[Any], limit: int = MAX_EQUITY_POINTS) -> list[dict[str, Any]]:
    if len(points) <= limit:
        return [point.model_dump() if hasattr(point, "model_dump") else dict(point) for point in points]
    step = max(1, len(points) // limit)
    sampled = [points[index] for index in range(0, len(points), step)]
    if sampled[-1] is not points[-1]:
        sampled.append(points[-1])
    return [point.model_dump() if hasattr(point, "model_dump") else dict(point) for point in sampled]


# ---------------------------------------------------------------------- 主流程
async def stream_chat(request: AgentChatRequest) -> AsyncIterator[dict[str, Any]]:
    """对外入口：在事件流外面套一层「历史会话」记录。

    无论走 Agent、规则兜底还是中途报错，都会把这一轮的问题与产出落库；
    客户端中途断开（GeneratorExit）时也会尽力保存。
    """
    thread_id = request.thread_id or f"qa-{uuid.uuid4().hex[:12]}"
    recorder = QaRecorder(request, thread_id)
    yield event("session", thread_id=thread_id)
    try:
        async for item in _stream_events(request, thread_id):
            recorder.observe(item)
            yield item
    finally:
        await recorder.finish()


async def _stream_events(request: AgentChatRequest, thread_id: str) -> AsyncIterator[dict[str, Any]]:
    """真正的事件流：Agent 优先，未配置 / 已关闭时退化到内置规则模板。"""
    yield event("stage", stage="intake", label="正在理解你的需求")
    await asyncio.sleep(0)

    if not settings.agent_enabled:
        yield event("error", message="问答 Agent 已在设置中关闭，请先在左下角「设置」中启用")
        yield event("done")
        return

    if not app_config.is_llm_configured():
        async for item in _run_fallback(request, "未配置大模型，使用内置规则模板生成策略"):
            yield item
        return

    async for item in _run_agent(request, thread_id):
        yield item


async def _run_agent(request: AgentChatRequest, thread_id: str) -> AsyncIterator[dict[str, Any]]:
    yield event("stage", stage="planning", label="Agent 正在规划并调用平台工具")

    try:
        agent = await asyncio.to_thread(build_agent)
    except Exception as exc:  # noqa: BLE001
        logger.exception("构建 Agent 失败")
        yield event("warning", message=f"Agent 初始化失败：{exc}，已退化为内置规则模板")
        async for item in _run_fallback(request, "Agent 初始化失败"):
            yield item
        return

    config = {
        "configurable": {"thread_id": thread_id},
        "recursion_limit": max(6, int(settings.agent_max_steps)),
    }
    prompt = build_user_prompt(
        request.message,
        market=request.market.value if request.market else None,
        symbol=request.symbol,
        period=request.period.value if request.period else None,
        bars=request.bars,
    )

    final_text = ""
    try:
        async for raw in agent.astream_events(
            {"messages": [{"role": "user", "content": prompt}]}, config=config, version="v2"
        ):
            kind = raw.get("event")
            data = raw.get("data") or {}
            if kind == "on_tool_start":
                yield event(
                    "tool", tool=raw.get("name") or "tool", status="start", detail=_short(data.get("input"))
                )
            elif kind == "on_tool_end":
                yield event(
                    "tool", tool=raw.get("name") or "tool", status="end", detail=_short(data.get("output"))
                )
            elif kind == "on_chat_model_stream":
                text = _message_text(data.get("chunk"))
                if text:
                    yield event("token", text=text)
            elif kind == "on_chat_model_end":
                text = _model_output_text(data.get("output"))
                if text and _looks_like_strategy_code(text):
                    final_text = text
    except Exception as exc:  # noqa: BLE001
        logger.exception("Agent 执行失败")
        yield event("warning", message=f"大模型调用失败：{type(exc).__name__}: {exc}，已退化为内置规则模板")
        async for item in _run_fallback(request, "大模型调用失败"):
            yield item
        return

    messages: list[Any] = []
    try:
        state = await agent.aget_state(config)
        messages = list((state.values or {}).get("messages", []))
        for message in reversed(messages):
            candidate = _message_text(message)
            if _looks_like_strategy_code(candidate):
                final_text = candidate
                break
    except Exception as exc:  # noqa: BLE001
        logger.debug("读取 Agent 最终状态失败：{}", exc)

    code = extract_strategy_code(final_text) or code_from_messages(messages)
    if not code:
        yield event(
            "error",
            message="未能从模型输出中解析出策略代码。请换一种说法（说明市场、标的、指标与买卖规则）后重试。",
        )
        yield event("done")
        return

    summary = strip_code_blocks(final_text) or final_summary_placeholder()
    context = context_from_messages(messages)
    async for item in _finish(request, code, mode="agent", summary=summary, context=context):
        yield item


async def _run_fallback(request: AgentChatRequest, reason: str) -> AsyncIterator[dict[str, Any]]:
    yield event("warning", message=reason)
    yield event("stage", stage="planning", label="使用内置规则模板匹配策略")
    plan = build_fallback_plan(request.message)
    if request.market:
        plan.market = request.market
        info = MARKET_INFO.get(request.market)
        symbols = list(getattr(info, "default_symbols", []) or [])
        plan.symbol = request.symbol or (symbols[0] if symbols else plan.symbol)
    if request.symbol:
        plan.symbol = request.symbol
    if request.period:
        plan.period = request.period
    context = {
        "market": plan.market.value,
        "symbol": plan.symbol,
        "period": plan.period.value,
    }
    async for item in _finish(request, plan.code, mode="fallback", summary=plan.summary, context=context):
        yield item


async def _finish(
    request: AgentChatRequest,
    code: str,
    *,
    mode: str,
    summary: str,
    context: dict[str, Any] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    ok, message, param_specs = await _validate(code)
    yield event(
        "code",
        code=code,
        language="python",
        validated=ok,
        message=message,
        param_specs=param_specs,
    )
    if not ok:
        yield event("error", message=f"生成的策略代码未通过校验：{message}")
        yield event("done")
        return

    market, symbol, period, bars = resolve_context(request, context)
    auto_backtest = settings.agent_auto_backtest if request.auto_backtest is None else request.auto_backtest
    auto_save = settings.agent_auto_save_strategy if request.save_strategy is None else request.save_strategy

    strategy_id: int | None = None
    strategy_name = _strategy_name(request)
    if auto_save:
        try:
            async with session_scope() as session:
                created = await manager.create_strategy(
                    session,
                    StrategyCreate(
                        name=strategy_name,
                        description=f"由问答 Agent 生成：{request.message[:180]}",
                        market=market,
                        symbol=symbol,
                        period=period,
                        tags=["AI 生成"],
                        params={},
                        code=code,
                    ),
                )
                strategy_id = created.id
                strategy_name = created.name
            yield event(
                "strategy",
                id=strategy_id,
                name=strategy_name,
                market=market.value,
                symbol=symbol,
                period=period.value,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("自动保存策略失败：{}", exc)
            yield event("warning", message=f"自动保存策略失败：{exc}")

    if auto_backtest:
        yield event("stage", stage="backtesting", label=f"正在回测 {market.value}/{symbol} · {period.value}")
        spec = BacktestSpec(
            code=code,
            market=market,
            symbol=symbol,
            period=period,
            params={},
            strategy_id=strategy_id,
            strategy_version_no=1 if strategy_id else None,
            bars=bars,
            adjust="qfq" if market in ADJUST_MARKETS else "none",
            name=f"{symbol} · AI 策略",
            engine="domestic",
            persist=True,
        )
        try:
            async with session_scope() as session:
                result = await execute(session, spec)
        except StrategyError as exc:
            yield event("error", message=f"回测失败（策略错误）：{exc}")
            yield event("done")
            return
        except Exception as exc:  # noqa: BLE001
            logger.exception("问答回测失败")
            yield event("error", message=f"回测失败：{type(exc).__name__}: {exc}")
            yield event("done")
            return

        yield event(
            "backtest",
            run_id=result.run_id,
            status=result.status,
            name=result.name,
            engine=result.engine,
            market=result.market.value,
            symbol=result.symbol,
            period=result.period.value,
            duration_ms=result.duration_ms,
            metrics=result.metrics.model_dump(),
            equity_curve=_downsample(list(result.equity_curve)),
            trades=[trade.model_dump() for trade in result.trades[-50:]],
            logs=result.logs[-12:],
            error=result.error,
        )

    yield event("message", content=summary, mode=mode)
    yield event("done")


def final_summary_placeholder() -> str:
    return "策略已生成并完成回测，完整说明见上方模型输出。"


async def _validate(code: str) -> tuple[bool, str, list[dict[str, Any]]]:
    try:
        namespace = await asyncio.to_thread(strategy_runtime.load, code, use_cache=False)
    except StrategyError as exc:
        return False, str(exc), []
    except Exception as exc:  # noqa: BLE001
        return False, f"{type(exc).__name__}: {exc}", []
    return True, "代码校验通过", [spec.model_dump() for spec in namespace.param_specs]


__all__ = [
    "agent_status",
    "build_agent",
    "extract_strategy_code",
    "invalidate_agent_cache",
    "stream_chat",
]
