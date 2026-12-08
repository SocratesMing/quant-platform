"""akshare 行情适配器：统一对接 A 股 / 期货 / 贵金属 / 外汇 / 美股 / 港股。

设计要点
--------
1. **多源链路**：每个市场准备多个上游（东财 → 新浪 → 中行 / ECB → 上金所），
   依次尝试，第一个成功的结果胜出，`source` 字段会记录真实上游。
2. **数据源熔断**：某个上游连续失败会被短期跳过，避免每次请求都等它超时。
3. **列名漂移兼容**：akshare 各版本列名经常变化，统一用候选列名匹配。
4. **周期重采样**：日线以上周期统一按日线抓取后本地重采样，减少对上游周期的依赖。

akshare 的实时接口在不同网络环境下可用性差异很大（东财会拒绝部分来源），
因此 `QUANT_DATA_MODE=auto` 时任何失败都会自动降级到合成行情。
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime, timedelta
from typing import Any

import httpx
import pandas as pd

from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import (
    KlineBar,
    KlineResponse,
    MarketInfo,
    MarketKey,
    OrderBookLevel,
    OrderBookResponse,
    Period,
    QuoteSnapshot,
    SymbolInfo,
)
from app.services.market.a_share_realtime import (
    _FAST_SNAP_CACHE as _FAST_SNAP_CACHE,
)
from app.services.market.a_share_realtime import (
    fetch_a_share_fast_snapshot,
    parse_sina_hq_line,
    parse_tencent_qt_line,
    request_a_share_fast_http,
    sina_a_code,
)
from app.services.market.base import (
    MarketAdapter,
    MarketDataError,
    pick_column,
    run_blocking,
    series_or_default,
    to_float,
)
from app.services.market.catalog import find_symbol, search_catalog
from app.services.market.health import health

KEY = "akshare"


def _spot_ttl() -> float:
    """全市场快照缓存秒数（设置页可调）。"""
    try:
        return max(0.0, float(settings.akshare_spot_ttl))
    except (TypeError, ValueError):
        return 60.0


def availability() -> tuple[bool, str]:
    """akshare 通道是否可用：免费、无需密钥，只需已安装依赖且未在设置中关闭。"""
    if not settings.akshare_enabled:
        return False, "akshare 通道已在设置中关闭"
    import importlib.util  # noqa: PLC0415

    if importlib.util.find_spec("akshare") is None:
        return False, "未安装 akshare，请执行 `uv sync`"
    preference = str(settings.akshare_prefer or "auto")
    label = {"auto": "内置顺序", "em": "东方财富优先", "sina": "新浪优先"}.get(preference, preference)
    return True, f"已启用（{label}）"


def build(market: MarketKey, info: MarketInfo) -> AkshareAdapter | None:
    available, _ = availability()
    return AkshareAdapter(market, info) if available else None


_AK_CACHE: dict[str, tuple[float, pd.DataFrame, str]] = {}
_AK_LOCKS: dict[str, asyncio.Lock] = {}
_AK_GUARD = asyncio.Lock()

MINUTE_PERIODS: dict[Period, str] = {
    Period.M1: "1",
    Period.M5: "5",
    Period.M15: "15",
    Period.M30: "30",
    Period.H1: "60",
}

# 只有日线及以上的市场（上金所现货、中行牌价）
DAILY_ONLY: set[MarketKey] = {MarketKey.METALS, MarketKey.FOREX}

# 中行牌价支持的币种名（不同版本可能用「澳元 / 澳大利亚元」这类差异，逐个尝试）
BOC_SYMBOLS: dict[str, tuple[str, ...]] = {
    "USD": ("美元",),
    "EUR": ("欧元",),
    "GBP": ("英镑",),
    "JPY": ("日元",),
    "AUD": ("澳大利亚元", "澳元"),
    "CHF": ("瑞士法郎",),
    "HKD": ("港币", "港元"),
    "CAD": ("加拿大元",),
    "SGD": ("新加坡元",),
}

# 外盘贵金属代码映射：伦敦金/银用东财外盘期货数据
METAL_UNDERLYING: dict[str, str] = {
    "XAUUSD": "XAU",
    "XAGUSD": "XAG",
    "XPTUSD": "XPT",
}


def health_report() -> dict[str, dict[str, float]]:
    """兼容旧调用：返回全局数据源健康表。"""
    return health.report()


def _ak() -> Any:
    """延迟导入 akshare（导入耗时约 1~3 秒，且可能未安装）。"""
    try:
        import akshare  # noqa: PLC0415
    except ImportError as exc:  # pragma: no cover - 依赖缺失时的显式提示
        raise MarketDataError("未安装 akshare，请执行 `uv sync` 后重试") from exc
    return akshare


def _ymd(value: str | None, fallback: datetime) -> str:
    if not value:
        return fallback.strftime("%Y%m%d")
    text = value.strip().replace("-", "").replace("/", "")
    return text[:8] if len(text) >= 8 else fallback.strftime("%Y%m%d")


def _iso(value: Any) -> str:
    if isinstance(value, (datetime, pd.Timestamp)):
        return value.isoformat(timespec="minutes")
    text = str(value).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).isoformat(timespec="minutes")
        except ValueError:
            continue
    return text


def _adjust_value(adjust: str) -> str:
    return {"none": "", "qfq": "qfq", "hfq": "hfq"}.get(adjust or "none", "")


_sina_a_code = sina_a_code


def _boc_symbols(pair: str) -> tuple[str, ...]:
    """中行牌价是「每 100 外币兑人民币」，只有人民币交叉盘才能直接当行情代理。

    USDCNH -> ("美元",) ；EURCNY -> ("欧元",) ；
    EURUSD / USDJPY 这类不含人民币的货币对返回空，交给东财或合成行情处理。
    """
    text = pair.strip().upper().replace("/", "")
    if text.endswith(("CNY", "CNH")):
        return BOC_SYMBOLS.get(text[:3], ())
    return ()


Attempt = tuple[str, Callable[[], Awaitable[pd.DataFrame]]]


def _prefer_order(attempts: list[Attempt]) -> list[Attempt]:
    """按设置页的站点偏好重排 akshare 上游尝试顺序。"""
    preference = str(settings.akshare_prefer or "auto").lower()
    if preference not in {"em", "sina"}:
        return attempts
    prefix = f"{preference}:"
    preferred = [item for item in attempts if item[0].startswith(prefix)]
    others = [item for item in attempts if not item[0].startswith(prefix)]
    return preferred + others


TENCENT_KLINE_URL = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"


class AkshareAdapter(MarketAdapter):
    """真实行情适配器（多上游 + 熔断 + 降级）。"""

    name = "akshare"

    def __init__(self, market: MarketKey, info: MarketInfo) -> None:
        super().__init__(market, info)

    # ------------------------------------------------------------------ 搜索
    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
        text = keyword.strip()
        if not text:
            # 空关键词走内置目录，避免首屏为「默认品种列表」去拉全市场快照
            local = search_catalog(self.market, "", limit)
            if local:
                return local
        try:
            frame, _source = await self._spot_frame()
        except Exception as exc:  # noqa: BLE001 - 搜索失败允许纯目录兜底
            self.log_fallback("search", text or "*", exc)
            return search_catalog(self.market, text, limit)

        upper = text.upper()
        mask = pd.Series([True] * len(frame), index=frame.index)
        if upper:
            symbols = frame["symbol"].astype(str).str.upper()
            names = frame["name"].astype(str).str.upper()
            mask = symbols.str.contains(upper, regex=False, na=False) | names.str.contains(
                upper, regex=False, na=False
            )
        subset = frame[mask].head(limit)

        results: list[SymbolInfo] = []
        for _, row in subset.iterrows():
            symbol = str(row["symbol"])
            known = find_symbol(self.market, symbol)
            results.append(
                SymbolInfo(
                    symbol=symbol,
                    name=str(row["name"]) or (known.name if known else ""),
                    market=self.market,
                    exchange=(known.exchange if known else ""),
                    currency=self.info.currency,
                    industry=(known.industry if known else ""),
                    extra={
                        "price": to_float(row.get("price")),
                        "change_pct": to_float(row.get("change_pct")),
                    },
                )
            )
        if results:
            return results
        return search_catalog(self.market, text, limit)

    # ------------------------------------------------------------------ 快照表
    async def _spot_frame(self) -> tuple[pd.DataFrame, str]:
        key = f"spot:{self.market.value}"
        cached = _AK_CACHE.get(key)
        if cached and cached[0] > time.monotonic():
            return cached[1], cached[2]

        async with _AK_GUARD:
            lock = _AK_LOCKS.setdefault(key, asyncio.Lock())
        async with lock:
            cached = _AK_CACHE.get(key)
            if cached and cached[0] > time.monotonic():
                return cached[1], cached[2]
            frame, source = await self._fetch_spot_frame()
            _AK_CACHE[key] = (time.monotonic() + _spot_ttl(), frame, source)
            return frame, source

    async def _fetch_spot_frame(self) -> tuple[pd.DataFrame, str]:
        if self.market is MarketKey.A_SHARE:
            attempts: list[Attempt] = [
                ("em:stock_zh_a_spot_em", self._a_share_spot_em),
                ("sina:stock_zh_a_spot", self._a_share_spot_sina),
            ]
        elif self.market is MarketKey.US_STOCK:
            attempts = [("em:stock_us_spot_em", self._us_spot_em)]
        elif self.market is MarketKey.HK_STOCK:
            attempts = [("em:stock_hk_spot_em", self._hk_spot_em)]
        else:
            # 期货 / 贵金属 / 外汇：直接由日线快照合成，避免依赖不稳定的实时接口
            attempts = []

        for label, factory in _prefer_order(attempts):
            if not health.is_healthy(label):
                continue
            try:
                frame = await factory()
            except Exception as exc:  # noqa: BLE001
                health.record(label, False, str(exc))
                logger.debug("[{}] 快照源 {} 失败：{}", self.market.value, label, exc)
                continue
            if frame is not None and not frame.empty:
                health.record(label, True)
                return frame, label
            health.record(label, False, "空数据")

        frame = await self._spot_from_klines()
        return frame, "kline:snapshot"

    async def _a_share_spot_em(self) -> pd.DataFrame:
        ak = _ak()
        frame = await run_blocking(ak.stock_zh_a_spot_em)
        return self._normalize_spot(
            frame,
            symbol="代码",
            name="名称",
            price="最新价",
            prev_close="昨收",
            open="今开",
            high="最高",
            low="最低",
            volume="成交量",
            amount="成交额",
            change_pct="涨跌幅",
        )

    async def _a_share_spot_sina(self) -> pd.DataFrame:
        ak = _ak()
        frame = await run_blocking(ak.stock_zh_a_spot)
        return self._normalize_spot(
            frame,
            symbol="代码",
            name="名称",
            price="最新价",
            prev_close="昨收",
            open="今开",
            high="最高",
            low="最低",
            volume="成交量",
            amount="成交额",
            change_pct="涨跌幅",
        )

    async def _us_spot_em(self) -> pd.DataFrame:
        ak = _ak()
        frame = await run_blocking(ak.stock_us_spot_em)
        return self._normalize_spot(
            frame,
            symbol="代码",
            name="名称",
            price="最新价",
            prev_close="昨收价",
            open="开盘价",
            high="最高价",
            low="最低价",
            volume="成交量",
            amount="成交额",
            change_pct="涨跌幅",
        )

    async def _hk_spot_em(self) -> pd.DataFrame:
        ak = _ak()
        frame = await run_blocking(ak.stock_hk_spot_em)
        return self._normalize_spot(
            frame,
            symbol="代码",
            name="名称",
            price="最新价",
            prev_close="昨收",
            open="今开",
            high="最高",
            low="最低",
            volume="成交量",
            amount="成交额",
            change_pct="涨跌幅",
        )

    async def spot_frame(self, symbols: Sequence[str] | None = None) -> tuple[pd.DataFrame, str]:
        """全市场快照优先（A 股 / 美股 / 港股）；拿不到时回落到给定品种的日线合成。"""
        if symbols:
            return await super().spot_frame(symbols)
        try:
            frame, source = await self._fetch_spot_frame()
            if frame is not None and not frame.empty:
                return frame, source
        except Exception as exc:  # noqa: BLE001 - 快照失败一律允许回落
            self.log_fallback("spot_frame", "*", exc)
        return await super().spot_frame()

    async def _spot_from_klines(self, symbols: Sequence[str] | None = None) -> pd.DataFrame:
        """用最近两根日线合成快照：价格、涨跌幅、开高低量都能拿到，且各市场通用。"""
        targets = [item for item in (symbols or self.info.default_symbols) if item] or [
            item.symbol for item in search_catalog(self.market, "", limit=8)
        ]
        semaphore = asyncio.Semaphore(4)

        async def one(symbol: str) -> dict[str, Any] | None:
            async with semaphore:
                try:
                    response = await self.kline(symbol, Period.D1, limit=2)
                except Exception as exc:  # noqa: BLE001
                    logger.debug("[{}] 快照合成 {} 失败：{}", self.market.value, symbol, exc)
                    return None
            bars = response.bars
            if not bars:
                return None
            last = bars[-1]
            prev = bars[-2] if len(bars) > 1 else last
            change = last.close - prev.close
            return {
                "symbol": symbol,
                "name": response.name or symbol,
                "price": last.close,
                "prev_close": prev.close,
                "open": last.open,
                "high": last.high,
                "low": last.low,
                "volume": last.volume,
                "amount": last.amount,
                "change_pct": round(change / prev.close * 100, 4) if prev.close else 0.0,
            }

        rows = await asyncio.gather(*(one(symbol) for symbol in targets))
        collected = [row for row in rows if row is not None]
        if not collected:
            raise MarketDataError(f"{self.market.value} 快照不可用")
        return pd.DataFrame(collected)

    def _normalize_spot(
        self,
        frame: pd.DataFrame,
        *,
        symbol: str,
        name: str,
        price: str,
        prev_close: str,
        open: str,  # noqa: A002 - 与列名保持一致
        high: str,
        low: str,
        volume: str,
        amount: str,
        change_pct: str,
    ) -> pd.DataFrame:
        if frame is None or frame.empty:
            raise MarketDataError(f"{self.market.value} 快照为空")

        symbol_col = pick_column(frame, symbol, "代码", "symbol", "品种", "货币对", "名称")
        name_col = pick_column(frame, name, "名称", "品种", "货币对")
        if symbol_col is None:
            raise MarketDataError(f"{self.market.value} 快照缺少代码列：{list(frame.columns)[:8]}")

        price_col = pick_column(frame, price, "最新价", "现价", "买报价", "收盘", "收盘价")
        if price_col is None:
            bid_col = pick_column(frame, "买报价", "买价")
            ask_col = pick_column(frame, "卖报价", "卖价")
            if bid_col and ask_col:
                frame = frame.assign(_mid=(frame[bid_col].map(to_float) + frame[ask_col].map(to_float)) / 2)
                price_col = "_mid"
            else:
                raise MarketDataError(f"{self.market.value} 快照缺少价格列：{list(frame.columns)[:8]}")

        out = pd.DataFrame(
            {
                "symbol": frame[symbol_col].astype(str).str.strip(),
                "name": frame[name_col].astype(str).str.strip() if name_col else "",
                "price": series_or_default(frame, price_col),
                "prev_close": series_or_default(frame, pick_column(frame, prev_close, "昨收", "昨收价")),
                "open": series_or_default(frame, pick_column(frame, open, "今开", "开盘", "开盘价")),
                "high": series_or_default(frame, pick_column(frame, high, "最高", "最高价")),
                "low": series_or_default(frame, pick_column(frame, low, "最低", "最低价")),
                "volume": series_or_default(frame, pick_column(frame, volume, "成交量")),
                "amount": series_or_default(frame, pick_column(frame, amount, "成交额")),
                "change_pct": series_or_default(frame, pick_column(frame, change_pct, "涨跌幅")),
            }
        )
        return out[out["symbol"].astype(bool)].reset_index(drop=True)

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
        limit = max(2, min(limit, 20_000))
        if period in MINUTE_PERIODS and self.market in DAILY_ONLY:
            raise MarketDataError(f"{self.info.name} 无分钟级公开数据源，请使用日线及以上周期")
        frame, source = await self._kline_frame(symbol, period, limit, start, end, adjust)
        bars = self._frame_to_bars(frame)
        if period in (Period.W1, Period.MON1):
            bars = self._resample_bars(bars, "W-FRI" if period is Period.W1 else "ME")
        if not bars:
            raise MarketDataError(f"{self.market.value}/{symbol} K 线为空")
        bars = bars[-limit:]
        known = find_symbol(self.market, symbol)
        source_label = source if source.startswith("tencent:") else f"akshare:{source}"
        return KlineResponse(
            market=self.market,
            symbol=symbol,
            name=known.name if known else symbol,
            period=period,
            adjust=adjust,
            source=source_label,
            bars=bars,
        )

    def _kline_attempts(
        self,
        symbol: str,
        period: Period,
        start_ymd: str,
        end_ymd: str,
        adjust: str,
    ) -> list[Attempt]:
        ak = _ak()
        minute = MINUTE_PERIODS.get(period)
        adjust_value = _adjust_value(adjust)
        attempts: list[Attempt] = []

        if self.market is MarketKey.A_SHARE:
            sina_code = _sina_a_code(symbol)
            if minute:
                attempts.append(
                    (
                        "em:stock_zh_a_hist_min_em",
                        lambda: run_blocking(
                            ak.stock_zh_a_hist_min_em, symbol=symbol, period=minute, adjust=adjust_value
                        ),
                    )
                )
                attempts.append(
                    (
                        "sina:stock_zh_a_minute",
                        lambda: run_blocking(
                            ak.stock_zh_a_minute, symbol=sina_code, period=minute, adjust=adjust_value
                        ),
                    )
                )
            else:
                attempts.append(
                    (
                        "em:stock_zh_a_hist",
                        lambda: run_blocking(
                            ak.stock_zh_a_hist,
                            symbol=symbol,
                            period="daily",
                            start_date=start_ymd,
                            end_date=end_ymd,
                            adjust=adjust_value,
                        ),
                    )
                )
                attempts.append(
                    (
                        "sina:stock_zh_a_daily",
                        lambda: run_blocking(
                            ak.stock_zh_a_daily,
                            symbol=sina_code,
                            start_date=start_ymd,
                            end_date=end_ymd,
                            adjust=adjust_value or "qfq",
                        ),
                    )
                )
                # 东财 / 新浪都取不到时（常见于 ETF、LOF 或网络被拦），
                # 用腾讯免费日 K 兜底，保证仿真与图表至少有真实收盘价。
                attempts.append(
                    (
                        "tencent:ifzq",
                        lambda: self._tencent_a_share_kline(
                            symbol, start_ymd, end_ymd, adjust
                        ),
                    )
                )
            return attempts

        if self.market is MarketKey.US_STOCK:
            codes = [symbol] if "." in symbol else [f"105.{symbol}", f"106.{symbol}"]
            for code in codes:
                attempts.append(
                    (
                        f"em:stock_us_hist({code})",
                        lambda code=code: run_blocking(
                            ak.stock_us_hist,
                            symbol=code,
                            period="daily",
                            start_date=start_ymd,
                            end_date=end_ymd,
                            adjust=adjust_value,
                        ),
                    )
                )
            if not minute:
                attempts.append(
                    (
                        "sina:stock_us_daily",
                        lambda: run_blocking(
                            ak.stock_us_daily, symbol=symbol.upper(), adjust=adjust_value or "qfq"
                        ),
                    )
                )
            else:
                attempts.append(
                    (
                        "em:stock_us_hist_min_em",
                        lambda: self._us_minute_frame(symbol, minute, start_ymd, end_ymd),
                    )
                )
            return attempts

        if self.market is MarketKey.HK_STOCK:
            if minute:
                attempts.append(
                    (
                        "em:stock_hk_hist_min_em",
                        lambda: run_blocking(ak.stock_hk_hist_min_em, symbol=symbol, period=minute),
                    )
                )
                return attempts
            attempts.append(
                (
                    "em:stock_hk_hist",
                    lambda: run_blocking(
                        ak.stock_hk_hist,
                        symbol=symbol,
                        period="daily",
                        start_date=start_ymd,
                        end_date=end_ymd,
                        adjust=adjust_value,
                    ),
                )
            )
            attempts.append(
                (
                    "sina:stock_hk_daily",
                    lambda: run_blocking(ak.stock_hk_daily, symbol=symbol, adjust=adjust_value or "qfq"),
                )
            )
            return attempts

        if self.market is MarketKey.FUTURES:
            if minute:
                attempts.append(
                    (
                        "sina:futures_zh_minute_sina",
                        lambda: run_blocking(ak.futures_zh_minute_sina, symbol=symbol, period=minute),
                    )
                )
            else:
                attempts.append(
                    (
                        "sina:futures_zh_daily_sina",
                        lambda: run_blocking(ak.futures_zh_daily_sina, symbol=symbol),
                    )
                )
            return attempts

        if self.market is MarketKey.METALS:
            underlying = METAL_UNDERLYING.get(symbol.strip().upper())
            if underlying:
                attempts.append(
                    (
                        f"em:futures_foreign_hist({underlying})",
                        lambda underlying=underlying: run_blocking(
                            ak.futures_foreign_hist, symbol=underlying
                        ),
                    )
                )
            attempts.append(
                (f"sge:spot_hist_sge({symbol})", lambda: run_blocking(ak.spot_hist_sge, symbol=symbol))
            )
            return attempts

        if self.market is MarketKey.FOREX:
            attempts.append(("em:forex_hist_em", lambda: run_blocking(ak.forex_hist_em, symbol=symbol)))
            boc_names = _boc_symbols(symbol)
            if boc_names:
                attempts.append(
                    (
                        "boc:currency_boc_sina",
                        lambda names=boc_names: self._boc_frame(names, start_ymd, end_ymd),
                    )
                )
            if period in (Period.D1, Period.W1, Period.MON1) and not symbol.strip().upper().replace(
                "/", ""
            ).endswith("CNH"):
                attempts.append(
                    (
                        "frankfurter:ecb",
                        lambda: self._frankfurter_frame(symbol, start_ymd, end_ymd),
                    )
                )
            return attempts

        return attempts

    @staticmethod
    async def _boc_frame(names: tuple[str, ...], start_ymd: str, end_ymd: str) -> pd.DataFrame:
        """中行牌价：币种名在不同 akshare 版本间存在差异，逐个尝试；并把「每 100 外币」
        统一换算成「每 1 外币」，否则 USDCNH 会显示成 668 而不是 6.69。"""
        ak = _ak()
        last_error: Exception | None = None
        for name in names:
            try:
                frame = await run_blocking(
                    ak.currency_boc_sina, symbol=name, start_date=start_ymd, end_date=end_ymd
                )
                for column in (
                    "中行汇买价",
                    "中行钞买价",
                    "中行钞卖价/汇卖价",
                    "央行中间价",
                    "中行折算价",
                ):
                    if column in frame.columns:
                        frame[column] = frame[column].map(to_float) / 100.0
                return frame
            except Exception as exc:  # noqa: BLE001
                last_error = exc
        raise MarketDataError(f"中行牌价获取失败：{last_error}")

    @staticmethod
    async def _frankfurter_frame(pair: str, start_ymd: str, end_ymd: str) -> pd.DataFrame:
        """欧洲央行参考汇率备用源。

        只提供每日定盘价，因此 OHLC 统一使用当日收盘汇率，成交量记为 0。
        不伪造盘中高低点或成交量；用于保证真实历史序列在商业数据源异常时仍可读取。
        """
        text = pair.strip().upper().replace("/", "")
        if len(text) != 6:
            raise MarketDataError(f"无法识别的外汇对：{pair}")
        base, quote = text[:3], text[3:]
        start = f"{start_ymd[:4]}-{start_ymd[4:6]}-{start_ymd[6:]}"
        end = f"{end_ymd[:4]}-{end_ymd[4:6]}-{end_ymd[6:]}"
        url = f"https://api.frankfurter.dev/v1/{start}..{end}"
        async with httpx.AsyncClient(timeout=settings.akshare_timeout, follow_redirects=True) as client:
            response = await client.get(url, params={"from": base, "to": quote})
            response.raise_for_status()
            payload = response.json()
        rates = payload.get("rates") if isinstance(payload, dict) else None
        if not isinstance(rates, dict) or not rates:
            raise MarketDataError("欧洲央行参考汇率返回空数据")
        rows = []
        for day, values in sorted(rates.items()):
            close = to_float((values or {}).get(quote))
            if close <= 0:
                continue
            rows.append(
                {
                    "date": day,
                    "open": close,
                    "high": close,
                    "low": close,
                    "close": close,
                    "volume": 0.0,
                    "amount": 0.0,
                }
            )
        if not rows:
            raise MarketDataError("欧洲央行参考汇率缺少目标货币")
        return pd.DataFrame(rows)

    async def _us_minute_frame(self, symbol: str, minute: str, start_ymd: str, end_ymd: str) -> pd.DataFrame:
        """东财美股分钟接口只提供 1 分钟原始序列（签名里没有 period），需要本地聚合。"""
        ak = _ak()
        code = symbol if "." in symbol else f"105.{symbol}"
        start = f"{start_ymd[:4]}-{start_ymd[4:6]}-{start_ymd[6:]} 09:32:00"
        end = f"{end_ymd[:4]}-{end_ymd[4:6]}-{end_ymd[6:]} 09:32:00"
        raw = await run_blocking(ak.stock_us_hist_min_em, symbol=code, start_date=start, end_date=end)
        if raw is None or raw.empty or minute == "1":
            return raw
        bars = self._resample_bars(self._frame_to_bars(raw), f"{minute}min")
        return pd.DataFrame([bar.model_dump() for bar in bars])

    async def _tencent_a_share_kline(
        self,
        symbol: str,
        start_ymd: str,
        end_ymd: str,
        adjust: str,
    ) -> pd.DataFrame:
        """腾讯免费日 K 兜底：覆盖 ETF / LOF，东财与新浪不可达时使用。"""
        code = sina_a_code(symbol)
        fq = {"qfq": "qfq", "hfq": "hfq"}.get(str(adjust or "").lower(), "")
        param = f"{code},day,,,2000,{fq}" if fq else f"{code},day,,,2000"
        timeout = max(8.0, float(settings.akshare_timeout))
        async with httpx.AsyncClient(
            timeout=timeout, follow_redirects=True, trust_env=False
        ) as client:
            response = await client.get(TENCENT_KLINE_URL, params={"param": param})
            response.raise_for_status()
            payload = response.json()
        data = (payload.get("data") or {}).get(code) or {}
        rows = data.get(f"{fq}day" if fq else "day") or data.get("day") or []
        if not rows:
            return pd.DataFrame()
        frame = pd.DataFrame(
            [list(item[:6]) for item in rows],
            columns=["date", "open", "close", "high", "low", "volume"],
        )
        start_text = f"{start_ymd[:4]}-{start_ymd[4:6]}-{start_ymd[6:]}"
        end_text = f"{end_ymd[:4]}-{end_ymd[4:6]}-{end_ymd[6:]}"
        frame = frame[(frame["date"] >= start_text) & (frame["date"] <= end_text)]
        for column in ("open", "close", "high", "low", "volume"):
            frame[column] = pd.to_numeric(frame[column], errors="coerce")
        return frame.dropna(subset=["close"]).reset_index(drop=True)

    async def _kline_frame(
        self,
        symbol: str,
        period: Period,
        limit: int,
        start: str | None,
        end: str | None,
        adjust: str,
    ) -> tuple[pd.DataFrame, str]:
        now = datetime.now()
        span_days = max(30, int(limit * (1.6 if period in (Period.D1, Period.W1, Period.MON1) else 0.2)) + 10)
        start_ymd = _ymd(start, now - timedelta(days=span_days) if not start else now)
        end_ymd = _ymd(end, now)

        attempts = _prefer_order(self._kline_attempts(symbol, period, start_ymd, end_ymd, adjust))
        if not attempts:
            raise MarketDataError(f"{self.market.value} 未配置数据源")

        # 优先可用源；全部处于熔断冷却期时，仍然按原顺序尝试一次
        ordered = [item for item in attempts if health.is_healthy(item[0])]
        ordered += [item for item in attempts if not health.is_healthy(item[0])]

        errors: list[str] = []
        for label, factory in ordered:
            try:
                frame = await factory()
            except Exception as exc:  # noqa: BLE001
                health.record(label, False, f"{type(exc).__name__}: {exc}")
                errors.append(f"{label}: {type(exc).__name__}: {exc}")
                logger.debug("[{}] {} 源 {} 失败：{}", self.market.value, symbol, label, exc)
                continue
            if frame is None or frame.empty:
                health.record(label, False, "空数据")
                errors.append(f"{label}: 空数据")
                continue
            health.record(label, True)
            return frame, label

        raise MarketDataError(f"{self.market.value}/{symbol} K 线获取失败：{' | '.join(errors[-2:])}")

    @staticmethod
    def _resample_bars(bars: list[KlineBar], rule: str) -> list[KlineBar]:
        """按 pandas 规则重采样：日线 → 周/月线，1 分钟 → 5/15/30/60 分钟。"""
        if not bars:
            return bars
        frame = pd.DataFrame([bar.model_dump() for bar in bars])
        frame["__dt"] = pd.to_datetime(frame["time"], errors="coerce")
        frame = frame.dropna(subset=["__dt"]).set_index("__dt")
        # 分钟线按「区间末端」标注，符合国内行情惯例
        options = {"label": "right", "closed": "right"} if rule.endswith("min") else {}
        grouped = frame.resample(rule, **options).agg(
            {
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
                "amount": "sum",
                "open_interest": "last",
            }
        )
        grouped = grouped.dropna(subset=["close"])
        return [
            KlineBar(
                time=index.isoformat(timespec="minutes"),
                open=round(float(row["open"]), 6),
                high=round(float(row["high"]), 6),
                low=round(float(row["low"]), 6),
                close=round(float(row["close"]), 6),
                volume=round(float(row["volume"]), 2),
                amount=round(float(row["amount"]), 2),
                open_interest=round(float(row["open_interest"]), 2),
            )
            for index, row in grouped.iterrows()
        ]

    def _frame_to_bars(self, frame: pd.DataFrame) -> list[KlineBar]:
        if frame is None or frame.empty:
            return []
        time_col = pick_column(frame, "日期", "时间", "date", "datetime", "day")
        close_col = pick_column(
            frame,
            "收盘",
            "收盘价",
            "最新价",
            "现价",
            "中行汇买价",
            "央行中间价",
            "中行折算价",
            "close",
            "价格",
        )
        open_col = pick_column(frame, "开盘", "开盘价", "今开", "今开盘", "open")
        high_col = pick_column(frame, "最高", "最高价", "high")
        low_col = pick_column(frame, "最低", "最低价", "low")
        volume_col = pick_column(frame, "成交量", "volume")
        amount_col = pick_column(frame, "成交额", "amount")
        oi_col = pick_column(frame, "持仓量", "hold", "open_interest")
        if close_col is None:
            raise MarketDataError(f"K 线缺少收盘价列：{list(frame.columns)[:10]}")

        closes = series_or_default(frame, close_col)
        opens = series_or_default(frame, open_col) if open_col else closes
        highs = series_or_default(frame, high_col) if high_col else closes
        lows = series_or_default(frame, low_col) if low_col else closes
        volumes = series_or_default(frame, volume_col) if volume_col else pd.Series([0.0] * len(frame))
        amounts = series_or_default(frame, amount_col) if amount_col else volumes * closes
        interests = series_or_default(frame, oi_col) if oi_col else pd.Series([0.0] * len(frame))
        times = frame[time_col] if time_col else pd.Series([""] * len(frame))

        bars: list[KlineBar] = []
        for index in range(len(frame)):
            close = to_float(closes.iloc[index])
            if close <= 0:
                continue
            bars.append(
                KlineBar(
                    time=_iso(times.iloc[index]),
                    open=to_float(opens.iloc[index], close),
                    high=to_float(highs.iloc[index], close),
                    low=to_float(lows.iloc[index], close),
                    close=close,
                    volume=to_float(volumes.iloc[index]),
                    amount=to_float(amounts.iloc[index]),
                    open_interest=to_float(interests.iloc[index]),
                )
            )
        bars.sort(key=lambda bar: bar.time)
        return bars

    # ------------------------------------------------------------------ 快照
    _parse_sina_hq_line = staticmethod(parse_sina_hq_line)
    _parse_tencent_qt_line = staticmethod(parse_tencent_qt_line)

    async def _request_a_share_fast_http(self, symbol: str, code: str) -> dict[str, Any] | None:
        return await request_a_share_fast_http(symbol, code)

    async def _fetch_a_share_fast_snapshot(self, symbol: str) -> dict[str, Any] | None:
        """A 股单标的高速异步快照（委托给独立模块 a_share_realtime）。"""
        if self.market is not MarketKey.A_SHARE:
            return None
        return await fetch_a_share_fast_snapshot(symbol, requester=self._request_a_share_fast_http)

    def _cached_spot_frame(self) -> tuple[pd.DataFrame, str] | None:
        """只读缓存：单品种报价不主动拉全市场快照（那是 search/snapshot 才需要的重操作）。"""
        cached = _AK_CACHE.get(f"spot:{self.market.value}")
        if cached and cached[0] > time.monotonic():
            return cached[1], cached[2]
        return None

    async def quote(self, symbol: str) -> QuoteSnapshot:
        if self.market is MarketKey.A_SHARE:
            fast = await self._fetch_a_share_fast_snapshot(symbol)
            if fast is not None:
                return QuoteSnapshot(
                    market=self.market,
                    symbol=symbol,
                    name=str(fast["name"]),
                    price=float(fast["price"]),
                    prev_close=float(fast["prev_close"]),
                    open=float(fast["open"]),
                    high=float(fast["high"]),
                    low=float(fast["low"]),
                    change=float(fast["change"]),
                    change_pct=float(fast["change_pct"]),
                    volume=float(fast["volume"]),
                    amount=float(fast["amount"]),
                    bid=float(fast["bid"]),
                    ask=float(fast["ask"]),
                    amplitude=float(fast["amplitude"]),
                    turnover_rate=float(fast["turnover_rate"]),
                    currency=self.info.currency,
                    timestamp=datetime.now().isoformat(timespec="seconds"),
                    data_as_of=str(fast["data_as_of"]),
                    source=f"{self.name}:{fast['source']}",
                )

        try:
            cached = self._cached_spot_frame()
            frame, source = cached if cached else (None, "")
            hit = (
                frame[frame["symbol"].astype(str).str.upper() == symbol.strip().upper()]
                if frame is not None
                else None
            )
            if hit is not None and not hit.empty:
                row = hit.iloc[0]
                price = to_float(row["price"])
                if price > 0:
                    prev_close = to_float(row["prev_close"]) or price
                    change = price - prev_close
                    high = to_float(row["high"]) or price
                    low = to_float(row["low"]) or price
                    return QuoteSnapshot(
                        market=self.market,
                        symbol=symbol,
                        name=str(row["name"]) or symbol,
                        price=price,
                        prev_close=prev_close,
                        open=to_float(row["open"]) or price,
                        high=high,
                        low=low,
                        change=round(change, 6),
                        change_pct=to_float(row["change_pct"])
                        or (round(change / prev_close * 100, 4) if prev_close else 0.0),
                        volume=to_float(row["volume"]),
                        amount=to_float(row["amount"]),
                        bid=price,
                        ask=price,
                        amplitude=round((high - low) / prev_close * 100, 4) if prev_close else 0.0,
                        currency=self.info.currency,
                        timestamp=datetime.now().isoformat(timespec="seconds"),
                        source=f"{self.name}:{source}",
                    )
        except Exception as exc:  # noqa: BLE001
            self.log_fallback("quote", symbol, exc)

        # 快照表未命中时退回最近日线
        response = await self.kline(symbol, Period.D1, limit=3)
        bars = response.bars
        last, prev = bars[-1], bars[-2] if len(bars) > 1 else bars[-1]
        change = last.close - prev.close
        return QuoteSnapshot(
            market=self.market,
            symbol=symbol,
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
            bid=last.close,
            ask=last.close,
            currency=self.info.currency,
            timestamp=datetime.now().isoformat(timespec="seconds"),
            data_as_of=last.time,
            source=response.source,  # kline 响应里已经带了 akshare: 前缀
        )

    # ------------------------------------------------------------------ 盘口
    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        if self.market is MarketKey.A_SHARE:
            fast = await self._fetch_a_share_fast_snapshot(symbol)
            if fast is not None:
                bids = list(fast["bids"])[:depth]
                asks = list(fast["asks"])[:depth]
                source = f"{fast['source']}:native"
                if not bids or not asks:
                    snapshot = QuoteSnapshot(
                        market=self.market,
                        symbol=symbol,
                        name=str(fast["name"]),
                        price=float(fast["price"]),
                        data_as_of=str(fast["data_as_of"]),
                    )
                    bids, asks = self._synthetic_ladder(snapshot, depth)
                    source = f"{fast['source']}:derived"
                bid_volume = sum(item.volume for item in bids)
                ask_volume = sum(item.volume for item in asks)
                return OrderBookResponse(
                    market=self.market,
                    symbol=symbol,
                    bids=bids,
                    asks=asks,
                    bids_volume=bid_volume,
                    asks_volume=ask_volume,
                    spread=round(asks[0].price - bids[0].price, 6) if bids and asks else 0.0,
                    timestamp=datetime.now().isoformat(timespec="seconds"),
                    data_as_of=str(fast["data_as_of"]),
                    source=f"{self.name}:{source}",
                )

        quote = await self.quote(symbol)
        bids, asks = await self._native_orderbook(symbol, depth)
        source = "native"
        if not bids or not asks:
            bids, asks = self._synthetic_ladder(quote, depth)
            source = "derived"

        bid_volume = sum(item.volume for item in bids)
        ask_volume = sum(item.volume for item in asks)
        return OrderBookResponse(
            market=self.market,
            symbol=symbol,
            bids=bids,
            asks=asks,
            bids_volume=bid_volume,
            asks_volume=ask_volume,
            spread=round(asks[0].price - bids[0].price, 6) if bids and asks else 0.0,
            timestamp=datetime.now().isoformat(timespec="seconds"),
            data_as_of=quote.data_as_of,
            source=f"{self.name}:{source}",
        )

    async def _native_orderbook(
        self, symbol: str, depth: int
    ) -> tuple[list[OrderBookLevel], list[OrderBookLevel]]:
        """A 股使用东财五档盘口；其它市场 akshare 无稳定五档接口，返回空由调用方合成。"""
        if self.market is not MarketKey.A_SHARE:
            return [], []
        label = "em:stock_bid_ask_em"
        if not health.is_healthy(label):
            return [], []
        try:
            ak = _ak()
            frame = await run_blocking(ak.stock_bid_ask_em, symbol=symbol)
            row = frame.iloc[-1]
            bids = [
                OrderBookLevel(
                    level=i + 1,
                    price=to_float(row.get(f"buy_{i + 1}")),
                    volume=to_float(row.get(f"buy_{i + 1}_vol")),
                )
                for i in range(depth)
            ]
            asks = [
                OrderBookLevel(
                    level=i + 1,
                    price=to_float(row.get(f"sell_{i + 1}")),
                    volume=to_float(row.get(f"sell_{i + 1}_vol")),
                )
                for i in range(depth)
            ]
            if any(level.price > 0 for level in bids + asks):
                health.record(label, True)
                return bids, asks
            health.record(label, False, "五档价格全为 0")
        except Exception as exc:  # noqa: BLE001
            health.record(label, False, str(exc))
            self.log_fallback("orderbook", symbol, exc)
        return [], []

    def _synthetic_ladder(
        self, quote: QuoteSnapshot, depth: int
    ) -> tuple[list[OrderBookLevel], list[OrderBookLevel]]:
        """基于快照与固定 tick 合成盘口，保证前端展示与下单测算可用。"""
        tick = {
            MarketKey.A_SHARE: 0.01,
            MarketKey.US_STOCK: 0.01,
            MarketKey.HK_STOCK: 0.01,
            MarketKey.METALS: 0.01,
            MarketKey.FOREX: 0.0001,
            MarketKey.FUTURES: 1.0,
        }[self.market]
        base = quote.price or 1.0
        seed = int(datetime.now().timestamp() // 3)
        import random  # noqa: PLC0415

        rng = random.Random(hash((self.market.value, quote.symbol, seed)))
        bids = [
            OrderBookLevel(
                level=i + 1,
                price=round(base - tick * (i + 1), 6),
                volume=round(rng.uniform(100, 6000), 0),
            )
            for i in range(depth)
        ]
        asks = [
            OrderBookLevel(
                level=i + 1,
                price=round(base + tick * (i + 1), 6),
                volume=round(rng.uniform(100, 6000), 0),
            )
            for i in range(depth)
        ]
        return bids, asks
