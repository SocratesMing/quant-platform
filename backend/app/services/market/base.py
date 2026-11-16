"""行情适配器接口与通用工具。"""

from __future__ import annotations

import asyncio
import functools
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from typing import Any, TypeVar

import pandas as pd

from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import (
    KlineResponse,
    MarketInfo,
    MarketKey,
    OrderBookLevel,
    OrderBookResponse,
    Period,
    QuoteSnapshot,
    SymbolInfo,
)

DF = pd.DataFrame
T = TypeVar("T")

# 各市场最小变动价位，用于盘口合成
TICK_SIZE: dict[MarketKey, float] = {
    MarketKey.A_SHARE: 0.01,
    MarketKey.US_STOCK: 0.01,
    MarketKey.HK_STOCK: 0.01,
    MarketKey.METALS: 0.01,
    MarketKey.FOREX: 0.0001,
    MarketKey.FUTURES: 1.0,
}


class MarketDataError(RuntimeError):
    """行情获取失败。"""


class MarketDataMiss(MarketDataError):
    """该数据源没有这份数据 / 不支持该品种或周期（属于正常未命中，不计入熔断）。

    与真正的故障（网络、限流、解析失败）区分开，避免一个品种缺失就把整个数据源熔断掉。
    """


_EXECUTOR_LOCK = threading.Lock()
_EXECUTOR: ThreadPoolExecutor | None = None
_V8_LOCK = threading.Lock()
_V8_READY = threading.Event()


def prime_v8() -> None:
    """在单线程里先把 py_mini_racer 的 V8 上下文初始化一次。

    akshare 依赖 py_mini_racer(V8)，并发初始化会触发
    `FATAL: partition_address_space.cc Check failed: !IsConfigurablePoolInitialized()`
    并直接 abort 整个进程；实测先单线程预热一次之后，再并发创建上下文是安全的。
    因此这里只保护「首次初始化」，之后的取数可以多线程并行。
    """
    if _V8_READY.is_set():
        return
    with _V8_LOCK:
        if _V8_READY.is_set():
            return
        try:
            from py_mini_racer import MiniRacer  # noqa: PLC0415

            MiniRacer().eval("1")
        except Exception as exc:  # noqa: BLE001 - 缺少该依赖时不影响其它数据源
            logger.debug("py_mini_racer 预热跳过：{}", exc)
        _V8_READY.set()


def data_executor() -> ThreadPoolExecutor:
    """所有阻塞式取数共用的线程池（跨数据源并行）。

    akshare 的每个接口都是同步阻塞调用，单线程排队会让「八个区块并行拉取」
    实际退化成串行：任意一个慢接口都会拖住整个行情中心。这里按
    `akshare_workers` 开多线程，先预热 V8 再放并发，兼顾稳定与速度。
    """
    global _EXECUTOR
    with _EXECUTOR_LOCK:
        if _EXECUTOR is None:
            prime_v8()
            _EXECUTOR = ThreadPoolExecutor(
                max_workers=max(1, settings.akshare_workers),
                thread_name_prefix="market-data",
            )
            logger.info("行情取数线程池：{} 个 worker", settings.akshare_workers)
        return _EXECUTOR


async def prime_market_pool() -> None:
    """在事件循环外预热取数线程池（V8 初始化会阻塞几百毫秒）。"""
    if _V8_READY.is_set():
        data_executor()
        return
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, data_executor)


async def run_blocking(func: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """把 akshare 等同步阻塞调用放到专用线程执行，并施加超时保护。"""
    loop = asyncio.get_running_loop()
    call = functools.partial(func, *args, **kwargs)
    try:
        return await asyncio.wait_for(
            loop.run_in_executor(data_executor(), call),
            timeout=settings.akshare_timeout,
        )
    except TimeoutError as exc:  # noqa: UP041 - asyncio.TimeoutError 在 3.11 即 builtins
        raise MarketDataError(f"{getattr(func, '__name__', func)} 超时（>{settings.akshare_timeout}s）") from exc


def pick_column(df: pd.DataFrame, *candidates: str) -> str | None:
    """按候选名（支持包含匹配）找列，兼容 akshare 不同版本的列名漂移。"""
    if df is None or df.empty:
        return None
    columns = list(df.columns)
    for name in candidates:
        if name in columns:
            return name
    lowered = {str(col).lower(): col for col in columns}
    for name in candidates:
        if name.lower() in lowered:
            return lowered[name.lower()]
    for name in candidates:
        for col in columns:
            if name in str(col):
                return col
    return None


def to_float(value: Any, default: float = 0.0) -> float:
    """宽容的数值转换：处理 '-'、'--'、空串、带千分位与百分号的字符串。"""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        try:
            result = float(value)
        except (TypeError, ValueError):
            return default
        return default if pd.isna(result) else result
    text = str(value).strip().replace(",", "").replace("%", "")
    if text in {"", "-", "--", "None", "nan", "NaN"}:
        return default
    try:
        result = float(text)
    except ValueError:
        return default
    return default if pd.isna(result) else result


def series_or_default(df: pd.DataFrame, column: str | None, default: float = 0.0) -> pd.Series:
    if column and column in df.columns:
        return df[column].map(lambda value: to_float(value, default))
    return pd.Series([default] * len(df), index=df.index, dtype="float64")


def synthetic_ladder(
    market: MarketKey,
    symbol: str,
    price: float,
    depth: int = 5,
    *,
    tick: float | None = None,
    seed_seconds: int = 3,
) -> tuple[list[OrderBookLevel], list[OrderBookLevel], float]:
    """按固定 tick 合成五档盘口，返回 (bids, asks, spread)。

    仅在上游没有真实盘口时使用，`source` 会标注 derived 以免误读。
    """
    import random  # noqa: PLC0415
    import time  # noqa: PLC0415

    tick_size = tick or TICK_SIZE.get(market, 0.01)
    base = price or tick_size * 100
    seed = int(time.time() // max(1, seed_seconds))
    rng = random.Random(hash((market.value, symbol, seed)))
    bids = [
        OrderBookLevel(
            level=i + 1,
            price=round(base - tick_size * (i + 1), 8),
            volume=round(rng.uniform(100, 6000), 0),
        )
        for i in range(depth)
    ]
    asks = [
        OrderBookLevel(
            level=i + 1,
            price=round(base + tick_size * (i + 1), 8),
            volume=round(rng.uniform(100, 6000), 0),
        )
        for i in range(depth)
    ]
    return bids, asks, round(tick_size, 8)


class MarketAdapter(ABC):
    """所有行情源的统一接口。新增数据源只需实现这 4 个方法。"""

    market: MarketKey
    info: MarketInfo
    name: str = "base"

    def __init__(self, market: MarketKey, info: MarketInfo) -> None:
        self.market = market
        self.info = info

    @abstractmethod
    async def search(self, keyword: str, limit: int = 20) -> list[SymbolInfo]:
        """按代码 / 名称 / 行业模糊搜索品种。"""

    @abstractmethod
    async def kline(
        self,
        symbol: str,
        period: Period = Period.D1,
        limit: int = 500,
        start: str | None = None,
        end: str | None = None,
        adjust: str = "none",
    ) -> KlineResponse:
        """获取 K 线。实现方负责统一列名与时间格式。"""

    @abstractmethod
    async def quote(self, symbol: str) -> QuoteSnapshot:
        """获取最新快照。"""

    @abstractmethod
    async def orderbook(self, symbol: str, depth: int = 5) -> OrderBookResponse:
        """获取盘口。无原生盘口的数据源可基于快照合成。"""

    # --- 工具 ---
    def log_fallback(self, action: str, symbol: str, exc: Exception) -> None:
        logger.warning("[{}] {} {} 失败，降级处理：{}", self.name, action, symbol, exc)

    # --- 市场级快照 ---
    async def spot_frame(self, symbols: Sequence[str] | None = None) -> tuple[pd.DataFrame, str]:
        """市场级快照：`symbol / name / price / change_pct / amount ...`。

        默认实现用最近两根日线合成，各市场通吃，但样本只有给定品种
        （缺省为默认品种）。有原生全市场快照的数据源（akshare 的
        A 股 / 美股 / 港股）会覆盖本方法返回真正的全市场数据。
        """
        targets = [item for item in (symbols or self.info.default_symbols) if item]
        if not targets:
            return pd.DataFrame(), "empty"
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
        return pd.DataFrame(collected), "kline:snapshot"
