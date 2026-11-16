"""Interactive Brokers 数据源（外汇 / 贵金属 CFD / 美股 / 期货）。

通过 TWS 或 IB Gateway 取数：需要本地运行 TWS/Gateway 并安装可选依赖
（`uv sync --extra ib`），同时设置 `QUANT_IB_ENABLED=true`。

注意：本机没有 IB 环境，这条链路未做真实连通性验证——它被完全隔离在配置开关之后，
未启用时对平台没有任何影响；启用后如果连不上，链路会记录失败并降级到其它数据源。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from app.core.config import settings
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
from app.services.market.base import MarketAdapter, MarketDataError, MarketDataMiss, to_float
from app.services.market.catalog import find_symbol, search_catalog

KEY = "ib"

BAR_SIZE: dict[Period, str] = {
    Period.M1: "1 min",
    Period.M5: "5 mins",
    Period.M15: "15 mins",
    Period.M30: "30 mins",
    Period.H1: "1 hour",
    Period.D1: "1 day",
    Period.W1: "1 week",
    Period.MON1: "1 month",
}

DAILY_PERIODS = {Period.D1, Period.W1, Period.MON1}


def _ib_module() -> Any | None:
    for name in ("ib_async", "ib_insync"):
        try:
            return __import__(name, fromlist=["IB"])
        except ImportError:
            continue
    return None


def availability() -> tuple[bool, str]:
    if not settings.ib_enabled:
        return False, "未启用（设置 QUANT_IB_ENABLED=true 并启动 TWS/Gateway）"
    if _ib_module() is None:
        return False, "未安装 ib_async / ib_insync（uv sync --extra ib）"
    return True, f"已启用（{settings.ib_host}:{settings.ib_port}）"


def build(market: MarketKey, info: MarketInfo) -> MarketAdapter | None:
    available, _ = availability()
    return IbAdapter(market, info) if available else None


class IbAdapter(MarketAdapter):
    """每次请求独立连接/断开，避免长时间空闲导致 TWS 断线难以定位。"""

    name = KEY

    def __init__(self, market: MarketKey, info: MarketInfo) -> None:
        super().__init__(market, info)

    # ------------------------------------------------------------------ 连接
    def _contract(self, symbol: str) -> Any:
        module = _ib_module()
        assert module is not None
        text = symbol.strip().upper()
        if self.market is MarketKey.FOREX:
            compact = text.replace("/", "").replace("_", "")
            if len(compact) != 6:
                raise MarketDataError(f"IB 外汇代码需为 6 位货币对：{symbol}")
            return module.Forex(compact[:3], compact[3:])
        if self.market is MarketKey.METALS:
            if text in {"XAUUSD", "XAGUSD"}:
                return module.Cfd(text, "SMART", "USD")
            return module.Commodity(text, "SMART", "USD")
        if self.market is MarketKey.US_STOCK:
            return module.Stock(text, "SMART", "USD")
        raise MarketDataError("IB 期货需要指定到期月份，暂未自动化")

    async def _session(self):  # noqa: ANN202 - ib_async 无类型存根
        module = _ib_module()
        if module is None:
            raise MarketDataError("未安装 ib_async / ib_insync")
        client = module.IB()
        try:
            await client.connectAsync(
                settings.ib_host,
                settings.ib_port,
                clientId=settings.ib_client_id,
                timeout=settings.ib_timeout,
                readonly=True,
            )
        except Exception as exc:  # noqa: BLE001
            raise MarketDataError(f"IB 连接失败（{settings.ib_host}:{settings.ib_port}）：{exc}") from exc
        return module, client

    # ------------------------------------------------------------------ 搜索
    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
        return search_catalog(self.market, keyword, limit)

    # ------------------------------------------------------------------ K 线
    async def kline(
        self,
        symbol: str,
        period: Period = Period.D1,
        limit: int = 500,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
    ) -> KlineResponse:
        bar_size = BAR_SIZE.get(period)
        if bar_size is None:
            raise MarketDataMiss(f"IB 不支持周期 {period.value}")
        module, client = await self._session()
        try:
            contract = self._contract(symbol)
            duration = f"{max(2, min(limit * (2 if period in DAILY_PERIODS else 3), 20000))} D"
            raw = await client.reqHistoricalDataAsync(
                contract,
                endDateTime="",
                durationStr=duration,
                barSizeSetting=bar_size,
                whatToShow="MIDPOINT" if self.market is not MarketKey.US_STOCK else "TRADES",
                useRTH=False,
                formatDate=2,
            )
            frame = module.util.df(raw) if raw is not None else None
        finally:
            client.disconnect()

        if frame is None or len(frame) == 0:
            raise MarketDataMiss(f"IB 返回空数据（{symbol} {period.value}）")

        bars: list[KlineBar] = []
        for _, row in frame.iterrows():
            close = to_float(row.get("close"))
            if close <= 0:
                continue
            stamp = row.get("date")
            stamp_text = (
                stamp.isoformat(timespec="minutes")
                if isinstance(stamp, datetime)
                else str(stamp).replace(" ", "T")[:16]
            )
            if period in DAILY_PERIODS and len(stamp_text) == 10:
                stamp_text = f"{stamp_text}T15:00"
            bars.append(
                KlineBar(
                    time=stamp_text,
                    open=to_float(row.get("open"), close),
                    high=to_float(row.get("high"), close),
                    low=to_float(row.get("low"), close),
                    close=close,
                    volume=to_float(row.get("volume")),
                    amount=0.0,
                    open_interest=to_float(row.get("barCount")),
                )
            )
        if not bars:
            raise MarketDataMiss("IB 数据解析后为空")
        bars.sort(key=lambda bar: bar.time)
        known = find_symbol(self.market, symbol)
        return KlineResponse(
            market=self.market,
            symbol=symbol,
            name=known.name if known else symbol,
            period=period,
            adjust=adjust,
            source=f"{KEY}:reqHistoricalData",
            bars=bars[-limit:],
        )

    # ------------------------------------------------------------------ 快照
    async def quote(self, symbol: str) -> QuoteSnapshot:
        module, client = await self._session()
        try:
            contract = self._contract(symbol)
            await client.qualifyContractsAsync(contract)
            ticker = client.reqMktData(contract, "", True, False)
            await module.util.sleep(2)
            price = to_float(ticker.last) or to_float(ticker.close) or to_float(ticker.marketPrice())
            bid, ask = to_float(ticker.bid), to_float(ticker.ask)
            client.cancelMktData(contract)
        finally:
            client.disconnect()
        if price <= 0:
            raise MarketDataMiss("IB 快照价格为 0（可能需要行情订阅权限）")
        prev = to_float(getattr(ticker, "close", 0.0)) or price
        change = price - prev
        known = find_symbol(self.market, symbol)
        return QuoteSnapshot(
            market=self.market,
            symbol=symbol,
            name=known.name if known else symbol,
            price=price,
            prev_close=prev,
            open=to_float(ticker.open) or price,
            high=to_float(ticker.high) or price,
            low=to_float(ticker.low) or price,
            change=round(change, 6),
            change_pct=round(change / prev * 100, 4) if prev else 0.0,
            volume=to_float(ticker.volume),
            bid=bid,
            ask=ask,
            currency="USD",
            timestamp=datetime.now().isoformat(timespec="seconds"),
            source=f"{KEY}:reqMktData",
        )

    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        raise MarketDataMiss("IB 盘口（reqMktDepth）暂未接入")
