"""A 股高速异步直连行情（腾讯主通道 + 新浪备用通道）。

一次 HTTP 请求同时拿到实时报价（含换手率、振幅、买一/卖一）与真实五档盘口，
使用按事件循环复用的 keep-alive 连接池与 2s 单飞缓存，完全不占用同步取数线程池。
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from app.core.logging import logger
from app.schemas.market import OrderBookLevel
from app.services.market.base import to_float
from app.services.market.health import health

SINA_HQ_URL = "https://hq.sinajs.cn/list="
SINA_HQ_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Referer": "https://finance.sina.com.cn/",
}
TENCENT_QT_URL = "https://qt.gtimg.cn/q="
FAST_QUOTE_TIMEOUT = 4.0
FAST_SNAP_TTL = 2.0

_FAST_SNAP_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_FAST_SNAP_LOCKS: dict[str, asyncio.Lock] = {}
_FAST_SNAP_GUARD = asyncio.Lock()
_FAST_HTTP_CLIENTS: dict[int, httpx.AsyncClient] = {}


def sina_a_code(symbol: str) -> str:
    """600519 -> sh600519 / 000001 -> sz000001 / 430047 -> bj430047。"""
    code = symbol.strip().lower()
    if code[:2] in {"sh", "sz", "bj"}:
        return code
    digits = "".join(ch for ch in code if ch.isdigit()) or code
    if digits.startswith(("6", "9")):
        return f"sh{digits}"
    if digits.startswith(("4", "8")):
        return f"bj{digits}"
    return f"sz{digits}"


def fast_http_client() -> httpx.AsyncClient:
    """按事件循环复用 keep-alive 连接池，避免每次查新标的重复做 ~2s TLS 握手。"""
    loop_id = id(asyncio.get_running_loop())
    client = _FAST_HTTP_CLIENTS.get(loop_id)
    if client is None or client.is_closed:
        client = httpx.AsyncClient(
            timeout=httpx.Timeout(FAST_QUOTE_TIMEOUT, connect=2.5),
            headers=SINA_HQ_HEADERS,
            trust_env=False,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        _FAST_HTTP_CLIENTS[loop_id] = client
    return client


def parse_sina_hq_line(symbol: str, text: str) -> dict[str, Any] | None:
    """解析新浪 hq.sinajs.cn 单只 A 股行情（含实时报价与真实五档盘口）。"""
    matched = re.search(r'"([^"]+)"', text or "")
    if not matched:
        return None
    fields = matched.group(1).split(",")
    if len(fields) < 32:
        return None
    price = to_float(fields[3])
    prev_close = to_float(fields[2])
    if price <= 0:
        price = prev_close
    if price <= 0:
        return None
    prev_close = prev_close or price
    open_price = to_float(fields[1]) or price
    high = to_float(fields[4]) or price
    low = to_float(fields[5]) or price
    volume = to_float(fields[8])
    amount = to_float(fields[9])

    bids: list[OrderBookLevel] = []
    asks: list[OrderBookLevel] = []
    for idx in range(5):
        b_vol = to_float(fields[10 + idx * 2])
        b_price = to_float(fields[11 + idx * 2])
        if b_price > 0:
            bids.append(OrderBookLevel(level=idx + 1, price=b_price, volume=b_vol))
        a_vol = to_float(fields[20 + idx * 2])
        a_price = to_float(fields[21 + idx * 2])
        if a_price > 0:
            asks.append(OrderBookLevel(level=idx + 1, price=a_price, volume=a_vol))

    day = fields[30].strip()
    clock = fields[31].strip()
    data_as_of = f"{day}T{clock}" if day and clock else day
    change = price - prev_close
    return {
        "symbol": symbol,
        "name": fields[0].strip() or symbol,
        "price": price,
        "prev_close": prev_close,
        "open": open_price,
        "high": high,
        "low": low,
        "change": round(change, 6),
        "change_pct": round(change / prev_close * 100, 4) if prev_close else 0.0,
        "volume": volume,
        "amount": amount,
        "bid": bids[0].price if bids else (to_float(fields[6]) or price),
        "ask": asks[0].price if asks else (to_float(fields[7]) or price),
        "amplitude": round((high - low) / prev_close * 100, 4) if prev_close else 0.0,
        "turnover_rate": 0.0,
        "bids": bids,
        "asks": asks,
        "data_as_of": data_as_of,
        "source": "sina:hq",
    }


def parse_tencent_qt_line(symbol: str, text: str) -> dict[str, Any] | None:
    """解析腾讯 qt.gtimg.cn 单只 A 股行情（含实时报价、换手率与真实五档盘口）。"""
    matched = re.search(r'"([^"]+)"', text or "")
    if not matched:
        return None
    fields = matched.group(1).split("~")
    if len(fields) < 40:
        return None
    price = to_float(fields[3])
    prev_close = to_float(fields[4])
    if price <= 0:
        price = prev_close
    if price <= 0:
        return None
    prev_close = prev_close or price
    open_price = to_float(fields[5]) or price
    high = to_float(fields[33]) or price
    low = to_float(fields[34]) or price
    # 腾讯成交量单位为「手」（100 股），换算成股与新浪/东财保持一致；成交额（fields[37]）单位为万元
    volume = to_float(fields[6]) * 100.0
    amount = to_float(fields[37]) * 1e4 if len(fields) > 37 else 0.0
    turnover_rate = to_float(fields[38]) if len(fields) > 38 else 0.0
    amplitude = to_float(fields[43]) if len(fields) > 43 else (
        round((high - low) / prev_close * 100, 4) if prev_close else 0.0
    )

    bids: list[OrderBookLevel] = []
    asks: list[OrderBookLevel] = []
    for idx in range(5):
        b_price = to_float(fields[9 + idx * 2])
        b_vol = to_float(fields[10 + idx * 2]) * 100.0
        if b_price > 0:
            bids.append(OrderBookLevel(level=idx + 1, price=b_price, volume=b_vol))
        a_price = to_float(fields[19 + idx * 2])
        a_vol = to_float(fields[20 + idx * 2]) * 100.0
        if a_price > 0:
            asks.append(OrderBookLevel(level=idx + 1, price=a_price, volume=a_vol))

    raw_ts = fields[30].strip() if len(fields) > 30 else ""
    if len(raw_ts) >= 14 and raw_ts[:14].isdigit():
        data_as_of = (
            f"{raw_ts[0:4]}-{raw_ts[4:6]}-{raw_ts[6:8]}"
            f"T{raw_ts[8:10]}:{raw_ts[10:12]}:{raw_ts[12:14]}"
        )
    else:
        data_as_of = ""
    change = price - prev_close
    return {
        "symbol": symbol,
        "name": fields[1].strip() or symbol,
        "price": price,
        "prev_close": prev_close,
        "open": open_price,
        "high": high,
        "low": low,
        "change": round(change, 6),
        "change_pct": round(change / prev_close * 100, 4) if prev_close else 0.0,
        "volume": volume,
        "amount": amount,
        "bid": bids[0].price if bids else price,
        "ask": asks[0].price if asks else price,
        "amplitude": amplitude,
        "turnover_rate": turnover_rate,
        "bids": bids,
        "asks": asks,
        "data_as_of": data_as_of,
        "source": "tencent:qt",
    }


async def request_a_share_fast_http(symbol: str, code: str) -> dict[str, Any] | None:
    """优先腾讯（自带换手率/振幅/五档）与新浪直连，跳过不可达的东财 push2。"""
    attempts = [
        ("tencent:qt", f"{TENCENT_QT_URL}{code}", parse_tencent_qt_line),
        ("sina:hq", f"{SINA_HQ_URL}{code}", parse_sina_hq_line),
    ]
    healthy = [item for item in attempts if health.is_healthy(item[0])]
    ordered = healthy or attempts

    client = fast_http_client()
    for label, url, parser in ordered:
        try:
            response = await client.get(url)
            response.raise_for_status()
            response.encoding = "gbk"
            parsed = parser(symbol, response.text)
        except Exception as exc:  # noqa: BLE001
            health.record(label, False, str(exc))
            logger.debug("[a_share] 高速行情 {}({}) 失败：{}", label, symbol, exc)
            continue
        if parsed is not None:
            health.record(label, True)
            return parsed
        health.record(label, False, "返回空行情")
    return None


async def fetch_a_share_fast_snapshot(
    symbol: str,
    *,
    requester: Callable[[str, str], Awaitable[dict[str, Any] | None]] | None = None,
) -> dict[str, Any] | None:
    """A 股单标的高速异步快照（带 2s 单飞缓存，quote 与 orderbook 共享同一份响应）。"""
    code = sina_a_code(symbol)
    cache_key = f"a_share:{code}"
    cached = _FAST_SNAP_CACHE.get(cache_key)
    if cached and cached[0] > time.monotonic():
        return cached[1]

    async with _FAST_SNAP_GUARD:
        lock = _FAST_SNAP_LOCKS.setdefault(cache_key, asyncio.Lock())
    async with lock:
        cached = _FAST_SNAP_CACHE.get(cache_key)
        if cached and cached[0] > time.monotonic():
            return cached[1]

        call = requester or request_a_share_fast_http
        parsed = await call(symbol, code)
        if parsed is not None:
            _FAST_SNAP_CACHE[cache_key] = (time.monotonic() + FAST_SNAP_TTL, parsed)
        return parsed
