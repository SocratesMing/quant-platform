"""指数成分股：中证指数官方成分与权重 + 近 5 / 10 日涨跌幅。

科创50（000688）这类由中证指数有限公司编制的指数，成分与权重可以直接从
``index_stock_cons_weight_csindex`` 取到官方口径（含每只成分股的权重百分比）；
取不到权重时依次回落到 ``index_stock_cons_csindex``（只有成分）与东财
``index_stock_cons``（只有品种与纳入日期）。

成分股的行情分两段补齐：

* **最新价 / 今日涨跌幅 / 成交额**：新浪批量行情 ``hq.sinajs.cn``，一次 150 只；
* **近 5 日 / 近 10 日涨跌幅**：新浪轻量日线 ``getKLineData``（``datalen=11``）。

这两条链路都不经过东财 ``push2``（本机该集群会被直接断连），且 ``datalen=11``
只取 11 根日线，50 只成分股并发约 0.7 秒即可算完，
比 ``stock_zh_a_daily`` 拉全量历史（19 秒）快一个数量级。

需要说明的是：日线走的是**不复权**口径，若窗口内恰好除权除息，
区间涨跌幅会与复权口径略有差异——这也正是行情软件「阶段涨跌幅」的常规口径。
"""

from __future__ import annotations

import asyncio
import json
from datetime import datetime
from typing import Any

import pandas as pd

from app.core.cache import cache
from app.core.config import settings
from app.core.logging import logger
from app.services.market.ashare import (  # noqa: PLC2701 - 复用同包内的取数与解析工具
    SINA_QUOTE_HEADERS,
    _digits,
    _records,
    _safe,
    _sina_code,
    _sina_quote_map,
    _text,
    _with_retry,
)
from app.services.market.base import run_blocking, to_float

#: 成分与权重按季度调整，缓存可以放长
CONSTITUENTS_TTL = 3600.0
#: 行情部分（涨跌幅）是盘中数据
QUOTE_STALE_TTL = 1800.0

#: 新浪轻量日线：11 根才能同时算「今日 / 近 5 日 / 近 10 日」
SINA_KLINE_URL = (
    "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData"
)
SINA_KLINE_TIMEOUT = 12.0
SINA_KLINE_CONCURRENCY = 12
SINA_KLINE_BARS = 11

#: 逐只补区间涨跌幅的成本随成分股数量线性增长（沪深300 要 300 次请求），
#: 因此只对权重靠前的成分股补齐，其余个股仅给最新价与今日涨跌幅。
ENRICH_CAP = 100


def _weight_frame(code: str) -> pd.DataFrame:
    """中证指数官方成分权重表（含「权重」百分比列）。"""
    import akshare as ak  # noqa: PLC0415

    return ak.index_stock_cons_weight_csindex(symbol=code)


def _plain_frame(code: str) -> pd.DataFrame:
    """中证指数官方成分表（只有成分，没有权重）。"""
    import akshare as ak  # noqa: PLC0415

    return ak.index_stock_cons_csindex(symbol=code)


def _em_frame(code: str) -> pd.DataFrame:
    """东财口径成分表（品种代码 / 品种名称 / 纳入日期）。"""
    import akshare as ak  # noqa: PLC0415

    return ak.index_stock_cons(symbol=code)


async def _members(code: str) -> tuple[list[dict[str, Any]], str, str, str]:
    """成分股与权重，返回 (成分股, 数据源, 指数名, 权重基准日)。"""
    errors: list[str] = []
    for label, fetch, source, has_weight in (
        ("中证权重", _weight_frame, "csindex:index_stock_cons_weight_csindex", True),
        ("中证成分", _plain_frame, "csindex:index_stock_cons_csindex", False),
        ("东财成分", _em_frame, "eastmoney:index_stock_cons", False),
    ):
        try:
            frame = await _with_retry(lambda fn=fetch: run_blocking(fn, code))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {type(exc).__name__}: {exc}")
            continue
        rows = _records(frame if isinstance(frame, pd.DataFrame) else None)
        items: list[dict[str, Any]] = []
        index_name = ""
        trade_date = ""
        for row in rows:
            symbol = _digits(_text(row, "成分券代码", "品种代码", "代码"))
            if not symbol:
                continue
            index_name = index_name or _text(row, "指数名称", "指数中文全称")
            trade_date = trade_date or str(_text(row, "日期") or "")
            items.append(
                {
                    "symbol": symbol.zfill(6),
                    "name": _text(row, "成分券名称", "品种名称", "名称"),
                    "weight": round(to_float(row.get("权重")), 4) if has_weight else None,
                    "exchange": _text(row, "交易所"),
                    "included_on": _text(row, "纳入日期"),
                }
            )
        if items:
            return items, source, index_name, trade_date
        errors.append(f"{label}: 空数据")
    raise RuntimeError("；".join(errors) or "指数成分股不可用")


async def _stage_returns(
    client: Any, codes: list[str], semaphore: asyncio.Semaphore
) -> dict[str, dict[str, float | None]]:
    """并发取每只成分股的近 5 / 10 日涨跌幅（新浪轻量日线，不复权）。"""

    async def fetch(code: str) -> tuple[str, dict[str, float | None] | None]:
        async with semaphore:
            try:
                response = await client.get(
                    SINA_KLINE_URL,
                    params={
                        "symbol": _sina_code(code),
                        "scale": 240,
                        "ma": "no",
                        "datalen": SINA_KLINE_BARS,
                    },
                )
                response.raise_for_status()
                payload = json.loads(response.text or "[]")
            except Exception as exc:  # noqa: BLE001 - 单只失败不影响其它成分股
                logger.debug("[指数成分股] {} 日线取数失败：{}", code, exc)
                return code, None
            closes = [to_float(item.get("close")) for item in payload if item.get("close")]
            closes = [value for value in closes if value > 0]
            if len(closes) < 2:
                return code, None
            last = closes[-1]

            def window(back: int) -> float | None:
                if len(closes) < back:
                    return None
                base = closes[-back]
                return round((last / base - 1) * 100, 4) if base else None

            return code, {
                "close": last,
                "change_pct": window(2),
                "change_pct_5d": window(6),
                "change_pct_10d": window(11),
            }

    results = await asyncio.gather(*(fetch(code) for code in codes))
    return {code: payload for code, payload in results if payload}


async def _enrich(items: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """给成分股补最新价 / 今日涨跌幅 / 近 5 日 / 近 10 日涨跌幅，返回 (成分股, 提示)。"""
    import httpx  # noqa: PLC0415

    notes: list[str] = []
    codes = [str(item["symbol"]) for item in items]
    if not codes:
        return items, notes

    quotes, quote_error = await _safe("新浪批量行情", lambda: _sina_quote_map(codes))
    quotes = quotes or {}
    if quote_error:
        notes.append(f"成分股实时行情未取到（{quote_error}）")

    stage_targets = codes[:ENRICH_CAP]
    stages: dict[str, dict[str, float | None]] = {}
    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(SINA_KLINE_TIMEOUT, connect=4.0),
            headers=SINA_QUOTE_HEADERS,
            trust_env=False,
        ) as client:
            stages = await _stage_returns(
                client, stage_targets, asyncio.Semaphore(SINA_KLINE_CONCURRENCY)
            )
    except Exception as exc:  # noqa: BLE001
        notes.append(f"区间涨跌幅未取到：{type(exc).__name__}: {exc}")

    missing = 0
    for item in items:
        code = str(item["symbol"])
        quote = quotes.get(code) or {}
        stage = stages.get(code) or {}
        item["name"] = str(item.get("name") or quote.get("name") or "")
        item["price"] = to_float(quote.get("price")) or to_float(stage.get("close"))
        item["change"] = to_float(quote.get("change"))
        # 今日涨跌幅优先用实时行情，没有实时行情才退回最后一根日线
        item["change_pct"] = (
            to_float(quote.get("change_pct"))
            if quote.get("change_pct") is not None
            else stage.get("change_pct")
        )
        item["change_pct_5d"] = stage.get("change_pct_5d")
        item["change_pct_10d"] = stage.get("change_pct_10d")
        item["volume"] = to_float(quote.get("volume"))
        item["amount"] = to_float(quote.get("amount"))
        if item["change_pct_5d"] is None or item["change_pct_10d"] is None:
            missing += 1

    if len(codes) > len(stage_targets):
        notes.append(
            f"成分股共 {len(codes)} 只，仅对权重靠前的 {len(stage_targets)} 只补算了区间涨跌幅"
        )
    # 全部缺失时上面已经记了取数失败的原因，这里不再重复
    if missing and missing < len(codes):
        notes.append(f"{missing} 只成分股的区间涨跌幅本次未取到（停牌或上市不足 11 个交易日）")
    return items, notes


async def _index_constituents(code: str, limit: int) -> dict[str, Any]:
    digits = _digits(code) or str(code)
    # 成分与权重按季度才变，单独长缓存；行情部分每次按行情 TTL 重算
    members, source, index_name, trade_date = await _cached_members(digits)

    weighted = any(item.get("weight") for item in members)
    if weighted:
        members.sort(key=lambda item: to_float(item.get("weight")), reverse=True)
    if limit > 0:
        members = members[:limit]
    # 复制一份再补行情，避免污染缓存里的成分表
    members = [dict(item) for item in members]

    members, notes = await _enrich(members)

    for rank, item in enumerate(members, start=1):
        item["rank"] = rank

    changes = [
        to_float(item.get("change_pct"))
        for item in members
        if item.get("change_pct") is not None
    ]
    weight_sum = round(sum(to_float(item.get("weight")) for item in members), 4)
    errors: dict[str, str] = {}
    if not weighted:
        errors["weight"] = "该指数本次未取到官方权重，仅列出成分股"
    if notes:
        errors["constituents"] = "；".join(notes)

    return {
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "code": digits,
        "name": index_name or digits,
        "trade_date": trade_date,
        "total": len(members),
        "has_weight": weighted,
        "weight_sum": weight_sum if weighted else None,
        "up_count": sum(1 for value in changes if value > 0),
        "down_count": sum(1 for value in changes if value < 0),
        "flat_count": sum(1 for value in changes if value == 0),
        "change_cap": ENRICH_CAP,
        "members": members,
        "source": source,
        "errors": errors,
    }


async def _cached_members(code: str) -> tuple[list[dict[str, Any]], str, str, str]:
    return await cache.get_or_set(
        cache.make_key("ashare:index_cons_members", code=code),
        CONSTITUENTS_TTL,
        lambda: _members(code),
        stale_ttl=CONSTITUENTS_TTL,
    )


async def index_constituents(code: str, *, limit: int = 0) -> dict[str, Any]:
    """指数成分股：代码 / 名称 / 权重 / 最新价 / 今日 / 近 5 日 / 近 10 日涨跌幅。"""
    key = cache.make_key("ashare:index_cons", code=code, limit=limit)
    return await cache.get_or_set(
        key,
        settings.ashare_cache_ttl,
        lambda: _index_constituents(code, limit),
        stale_ttl=QUOTE_STALE_TTL,
    )
