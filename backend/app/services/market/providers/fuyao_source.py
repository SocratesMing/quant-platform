"""同花顺 Fuyao A 股数据源，使用官方 marketdb Python SDK。

官方 SDK 的 ``marketdb.providers.RestProvider`` 负责鉴权、限流、重试和
业务错误解析。本适配器只做两件事：把平台取数参数转换为 SDK 调用，以及
把 SDK 返回的 Fuyao 字段归一化为平台统一的 ``KlineResponse``。
"""

from __future__ import annotations

import asyncio
import math
from datetime import datetime, time, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import (
    KlineBar,
    KlineResponse,
    MarketInfo,
    MarketKey,
    OrderBookResponse,
    Period,
    QuoteSnapshot,
    SymbolInfo,
)
from app.services.market.base import MarketAdapter, MarketDataError, MarketDataMiss
from app.services.market.catalog import find_symbol, search_catalog

KEY = "fuyao"
BASE_URL = "https://fuyao.aicubes.cn"
SHANGHAI = ZoneInfo("Asia/Shanghai")
MAX_HISTORY_DAYS = 3650

ADJUST: dict[str, str] = {
    "none": "none",
    "qfq": "forward",
    "hfq": "backward",
}


def availability() -> tuple[bool, str]:
    if not settings.fuyao_api_key.strip():
        return False, "未配置 Fuyao API Key（设置 → 数据源 → Fuyao）"
    return True, "已启用官方 marketdb SDK"


def build(market: MarketKey, info: MarketInfo) -> MarketAdapter | None:
    available, _ = availability()
    return FuyaoAdapter(market, info) if available else None


def to_thscode(symbol: str) -> str:
    """把平台常用的纯代码转换为 Fuyao SDK 要求的完整 thscode。"""
    text = symbol.strip().upper()
    if "." in text:
        return text
    if not text:
        raise MarketDataMiss("Fuyao 标的不为空")
    if text.startswith(("5", "600", "601", "603", "605", "688", "689", "900")):
        exchange = "SH"
    elif text.startswith(("000", "001", "002", "003", "15", "16", "200", "300", "301")):
        exchange = "SZ"
    elif text.startswith(("4", "8", "920")):
        exchange = "BJ"
    else:
        raise MarketDataMiss(f"无法从 {symbol!r} 推断 A 股交易所后缀")
    return f"{text}.{exchange}"


def _parse_day(value: str, *, ending: bool = False) -> datetime:
    text = value.strip()
    if len(text) == 10:
        day = datetime.fromisoformat(text).replace(tzinfo=SHANGHAI)
        return datetime.combine(day.date(), time(23, 59, 59), tzinfo=SHANGHAI) if ending else day
    parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI)
    return parsed.astimezone(SHANGHAI)


def _request_window(
    limit: int,
    start: str | None,
    end: str | None,
) -> tuple[int, int]:
    end_dt = _parse_day(end, ending=True) if end else datetime.now(SHANGHAI)
    if start:
        start_dt = _parse_day(start)
    else:
        # Fuyao 单次历史查询上限为 10 年。按请求根数预留非交易日与节假日，
        # 小窗口请求（例如 quote 仅需最近 2 根日线）不再拉满 2 年，避免拖慢实时快照。
        floor_days = 25 if limit <= 10 else (90 if limit <= 60 else 730)
        span_days = min(MAX_HISTORY_DAYS - 1, max(floor_days, math.ceil(limit * 2.15)))
        start_dt = end_dt - timedelta(days=span_days)
    if end_dt < start_dt:
        raise MarketDataMiss("Fuyao 查询结束时间早于开始时间")
    if end_dt - start_dt > timedelta(days=MAX_HISTORY_DAYS):
        raise MarketDataMiss("Fuyao 历史查询窗口不能超过 10 年")
    return round(start_dt.timestamp() * 1000), round(end_dt.timestamp() * 1000)


def _bar_time(value: Any) -> str:
    try:
        stamp = int(value)
    except (TypeError, ValueError) as exc:
        raise MarketDataError(f"Fuyao SDK 返回了无效时间戳：{value!r}") from exc
    return datetime.fromtimestamp(stamp / 1000, tz=SHANGHAI).strftime("%Y-%m-%dT00:00")


def _number(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


class FuyaoAdapter(MarketAdapter):
    """A 股日线适配器。历史与快照都由 SDK 的 historical() 提供。"""

    name = KEY

    def __init__(
        self,
        market: MarketKey,
        info: MarketInfo,
        *,
        provider: Any | None = None,
    ) -> None:
        super().__init__(market, info)
        self._sdk = provider

    def _provider(self) -> Any:
        if self._sdk is not None:
            return self._sdk
        try:
            from marketdb.providers import RestProvider  # noqa: PLC0415
        except ImportError as exc:  # pragma: no cover - uv sync 后应始终可用
            raise MarketDataError(
                "Fuyao 官方 SDK 未安装，请在后端运行 uv sync"
            ) from exc
        self._sdk = RestProvider(
            base_url=BASE_URL,
            api_key=settings.fuyao_api_key,
            timeout=settings.fuyao_timeout,
            max_retries=3,
            backoff_seconds=1.0,
            min_interval_seconds=0.2,
        )
        return self._sdk

    async def _historical(
        self,
        *,
        thscode: str,
        start_ms: int,
        end_ms: int,
        adjust: str,
    ) -> list[dict[str, Any]]:
        provider = self._provider()
        try:
            return await asyncio.to_thread(
                provider.historical,
                thscode=thscode,
                start_ms=start_ms,
                end_ms=end_ms,
                interval="1d",
                adjust=adjust,
            )
        except Exception as exc:  # noqa: BLE001 - SDK 的 RestApiError / requests 异常统一转换
            logger.warning("Fuyao SDK 取数失败 {}：{}", thscode, exc)
            raise MarketDataError(f"Fuyao SDK：{exc}") from exc

    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
        # SDK 提供全量代码表，但搜索框高并发场景优先复用平台已同步的本地代码表；
        # 未命中时由行情链路继续尝试 akshare。
        return search_catalog(self.market, keyword, limit)

    async def kline(
        self,
        symbol: str,
        period: Period = Period.D1,
        limit: int = 500,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
    ) -> KlineResponse:
        if not settings.fuyao_api_key.strip():
            raise MarketDataMiss("Fuyao API Key 未配置")
        if self.market is not MarketKey.A_SHARE:
            raise MarketDataMiss("Fuyao 公开 SDK 当前仅接入 A 股")
        if period is not Period.D1:
            raise MarketDataMiss(f"Fuyao 单标的历史 SDK 不支持周期 {period.value}")
        if adjust not in ADJUST:
            raise MarketDataMiss(f"Fuyao 不支持复权方式 {adjust}")

        thscode = to_thscode(symbol)
        start_ms, end_ms = _request_window(limit, start, end)
        rows = await self._historical(
            thscode=thscode,
            start_ms=start_ms,
            end_ms=end_ms,
            adjust=ADJUST[adjust],
        )
        bars: list[KlineBar] = []
        for item in rows:
            close = _number(item.get("close_price"))
            if close <= 0:
                continue
            open_price = _number(item.get("open_price")) or close
            high = _number(item.get("high_price")) or max(open_price, close)
            low = _number(item.get("low_price")) or min(open_price, close)
            bars.append(
                KlineBar(
                    time=_bar_time(item.get("date_ms")),
                    open=open_price,
                    high=max(high, open_price, close),
                    low=min(low, open_price, close),
                    close=close,
                    volume=_number(item.get("volume")),
                    amount=_number(item.get("turnover")),
                    open_interest=0.0,
                )
            )
        if not bars:
            raise MarketDataMiss(f"Fuyao SDK 返回空数据（{thscode}）")
        bars.sort(key=lambda item: item.time)
        known = find_symbol(self.market, symbol)
        return KlineResponse(
            market=self.market,
            symbol=known.symbol if known else symbol,
            name=known.name if known else thscode,
            period=Period.D1,
            adjust=adjust,
            source=f"{KEY}:sdk:historical",
            bars=bars[-limit:],
        )

    async def quote(self, symbol: str) -> QuoteSnapshot:
        # Fuyao 公开 SDK 只提供日线历史，不含盘中实时价与五档盘口；
        # 在「智能自动路由」且允许降级到内置实时通道（腾讯/新浪 ~100ms）时直接让路，
        # 避免每次打开个股都等数秒去拉历史日线。显式选择 Fuyao 主源时仍正常兜底。
        override = str(getattr(settings, "market_source_a_share", "inherit") or "inherit")
        selected = override if override != "inherit" else str(getattr(settings, "market_data_source", "auto") or "auto")
        if (
            self._sdk is None
            and selected == "auto"
            and bool(getattr(settings, "market_data_fallback", True))
            and bool(getattr(settings, "akshare_enabled", True))
        ):
            raise MarketDataMiss("Fuyao 仅提供日线历史，自动路由下实时快照交由高速实时通道")

        response = await self.kline(symbol, Period.D1, limit=2, adjust="qfq")
        last = response.bars[-1]
        prev = response.bars[-2] if len(response.bars) > 1 else last
        change = last.close - prev.close
        return QuoteSnapshot(
            market=self.market,
            symbol=response.symbol,
            name=response.name,
            price=last.close,
            prev_close=prev.close,
            open=last.open,
            high=last.high,
            low=last.low,
            change=round(change, 6),
            change_pct=round(change / prev.close * 100, 4) if prev.close else 0.0,
            volume=last.volume,
            amount=last.amount,
            currency="CNY",
            timestamp=last.time,
            data_as_of=last.time,
            source=f"{KEY}:sdk:historical:D1",
        )

    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        raise MarketDataMiss("Fuyao 公开 SDK 不提供 Level-2 盘口")
