"""行情适配器接口与通用工具。"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import os
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from typing import Any, Literal, TypeVar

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


PoolName = Literal["interactive", "background"]

_EXECUTOR_LOCK = threading.Lock()
_EXECUTOR: ThreadPoolExecutor | None = None
_BG_EXECUTOR: ThreadPoolExecutor | None = None
_POOL_CONTEXT: ContextVar[PoolName] = ContextVar("market_pool", default="interactive")
_POOL_METRICS_LOCK = threading.Lock()
_POOL_METRICS: dict[str, dict[str, int]] = {
    "interactive": {"max_workers": 0, "in_flight": 0, "completed": 0, "timeouts": 0, "errors": 0},
    "background": {"max_workers": 0, "in_flight": 0, "completed": 0, "timeouts": 0, "errors": 0},
}
_V8_LOCK = threading.Lock()
_V8_READY = threading.Event()
_REQUESTS_TIMEOUT_PATCHED = False


def install_default_requests_timeout() -> None:
    """为未显式指定 timeout 的 requests 调用补充默认超时（幂等）。

    akshare 里大量接口直接调用 `requests.get(url)` 且不传 `timeout`，
    一旦上游（如东财 push2 / 期货接口）丢包挂起，即使外层 `asyncio.wait_for`
    超时退出，线程池里的工作线程仍会永久卡在系统 socket 阻塞上，最终耗尽整个
    `data_executor()` 线程池并拖死所有交互式个股请求。
    """
    global _REQUESTS_TIMEOUT_PATCHED
    if _REQUESTS_TIMEOUT_PATCHED:
        return
    try:
        import requests  # noqa: PLC0415
    except Exception:  # noqa: BLE001
        return
    original = requests.Session.request
    if getattr(original, "_qp_default_timeout", False):
        _REQUESTS_TIMEOUT_PATCHED = True
        return

    def _request_with_default_timeout(self: Any, method: str, url: str, *args: Any, **kwargs: Any) -> Any:
        if kwargs.get("timeout") is None:
            read_timeout = max(5.0, min(float(settings.akshare_timeout), 18.0))
            kwargs["timeout"] = (5.0, read_timeout)
        return original(self, method, url, *args, **kwargs)

    _request_with_default_timeout._qp_default_timeout = True  # type: ignore[attr-defined]
    requests.Session.request = _request_with_default_timeout  # type: ignore[method-assign]
    _REQUESTS_TIMEOUT_PATCHED = True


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


@contextlib.contextmanager
def use_market_pool(pool: PoolName) -> Iterator[None]:
    """在当前异步/同步上下文中切换阻塞取数所用的线程池（interactive / background）。"""
    token = _POOL_CONTEXT.set(pool)
    try:
        yield
    finally:
        _POOL_CONTEXT.reset(token)


def use_background_pool() -> contextlib.AbstractContextManager[None]:
    """标记当前上下文为后台低优先级取数（同步 / 预热 / 仿真 / 行情轮询）。"""
    return use_market_pool("background")


def interactive_executor() -> ThreadPoolExecutor:
    """前台交互式行情请求专用线程池，与后台同步/预热物理隔离。"""
    global _EXECUTOR
    with _EXECUTOR_LOCK:
        if _EXECUTOR is None:
            install_default_requests_timeout()
            prime_v8()
            workers = max(8, settings.akshare_workers)
            _EXECUTOR = ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix="market-interactive",
            )
            with _POOL_METRICS_LOCK:
                _POOL_METRICS["interactive"]["max_workers"] = workers
            logger.info("行情交互线程池：{} 个 worker", workers)
        return _EXECUTOR


def background_executor() -> ThreadPoolExecutor:
    """后台同步 / 预热 / 仿真轮询专用线程池，限流运行，避免拖慢前台接口。"""
    global _BG_EXECUTOR
    with _EXECUTOR_LOCK:
        if _BG_EXECUTOR is None:
            install_default_requests_timeout()
            prime_v8()
            workers = max(4, settings.sync_concurrency)
            _BG_EXECUTOR = ThreadPoolExecutor(
                max_workers=workers,
                thread_name_prefix="market-background",
            )
            with _POOL_METRICS_LOCK:
                _POOL_METRICS["background"]["max_workers"] = workers
            logger.info("行情后台线程池：{} 个 worker", workers)
        return _BG_EXECUTOR


def data_executor() -> ThreadPoolExecutor:
    """兼容旧调用入口：默认返回前台交互线程池。"""
    return interactive_executor()


def pool_stats() -> dict[str, dict[str, int]]:
    """返回交互池与后台池的实时运行统计，供诊断接口使用。"""
    with _POOL_METRICS_LOCK:
        return {name: dict(values) for name, values in _POOL_METRICS.items()}


async def prime_market_pool() -> None:
    """在事件循环外预热取数线程池（V8 初始化会阻塞几百毫秒）。"""
    if _V8_READY.is_set():
        interactive_executor()
        background_executor()
        return
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, interactive_executor)
    await loop.run_in_executor(None, background_executor)


async def run_blocking(
    func: Callable[..., T],
    *args: Any,
    pool: PoolName | None = None,
    timeout: float | None = None,
    **kwargs: Any,
) -> T:
    """把 akshare 等同步阻塞调用放到对应线程池执行，并施加超时保护与指标统计。"""
    target_pool: PoolName = pool or _POOL_CONTEXT.get()
    executor = background_executor() if target_pool == "background" else interactive_executor()
    effective_timeout = settings.akshare_timeout if timeout is None else max(0.05, float(timeout))
    loop = asyncio.get_running_loop()
    call = functools.partial(func, *args, **kwargs)
    with _POOL_METRICS_LOCK:
        _POOL_METRICS[target_pool]["in_flight"] += 1
    try:
        result = await asyncio.wait_for(
            loop.run_in_executor(executor, call),
            timeout=effective_timeout,
        )
        with _POOL_METRICS_LOCK:
            _POOL_METRICS[target_pool]["completed"] += 1
        return result
    except TimeoutError as exc:  # noqa: UP041 - asyncio.TimeoutError 在 3.11 即 builtins
        with _POOL_METRICS_LOCK:
            _POOL_METRICS[target_pool]["timeouts"] += 1
        raise MarketDataError(
            f"{getattr(func, '__name__', func)} 超时（>{effective_timeout}s）"
        ) from exc
    except Exception:
        with _POOL_METRICS_LOCK:
            _POOL_METRICS[target_pool]["errors"] += 1
        raise
    finally:
        with _POOL_METRICS_LOCK:
            _POOL_METRICS[target_pool]["in_flight"] = max(
                0, _POOL_METRICS[target_pool]["in_flight"] - 1
            )


#: 国内行情站点：本机开着代理时，东财会返回 502，新浪 / 同花顺则普遍超时，
#: 表现就是行情中心整片「本次未取到数据」。这些域名直连反而更快。
MARKET_DIRECT_HOSTS: tuple[str, ...] = (
    "eastmoney.com",
    "sina.com.cn",
    "sinajs.cn",
    "10jqka.com.cn",
    "aicubes.cn",
    "gtimg.cn",
    "finance.qq.com",
    "xueqiu.com",
    "163.com",
    "hexun.com",
    "cninfo.com.cn",
    "csindex.com.cn",
    "sse.com.cn",
    "szse.cn",
    "bse.cn",
    "chinabond.com.cn",
    "shibor.org",
    "cofeed.com",
    "czce.com.cn",
    "dce.com.cn",
    "shfe.com.cn",
    "cffex.com.cn",
    "ine.cn",
)


def bypass_proxy_for_market_sources() -> None:
    """让行情取数绕过系统代理，并安装默认请求超时保护（幂等）。

    akshare 走 requests 并读取环境变量里的代理配置；HTTPS_PROXY 指向本机代理时，
    东财 push2 返回 502、新浪 / 同花顺超时。这里只把行情域名追加进 NO_PROXY，
    不关闭全局代理，LLM 等其它外部请求仍然按原配置走代理。
    """
    install_default_requests_timeout()
    raw = os.environ.get("NO_PROXY") or os.environ.get("no_proxy") or ""
    entries = [item.strip() for item in raw.split(",") if item.strip()]
    if "*" in entries:
        return
    existing = {item.lower().lstrip(".") for item in entries}
    added = [host for host in MARKET_DIRECT_HOSTS if host.lower() not in existing]
    if not added:
        return
    value = ",".join([*entries, *added])
    os.environ["NO_PROXY"] = value
    os.environ["no_proxy"] = value
    logger.info("行情取数绕过系统代理：{}", ", ".join(added))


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
