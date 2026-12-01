"""市场情绪与资金概览。

行情中心不再展示单个标的的行情 / 历史数据，而是把「一个市场」作为观察对象：
涨跌家数、涨跌分布、平均涨跌幅、成交额、主力资金、领涨 / 领跌榜与板块资金榜。

口径说明（响应里的 ``scope`` 字段如实标注）：

- ``market``   A 股复用 ``ashare.snapshot()``（交易所全市场涨跌统计 + 东财 / 同花顺资金），
               美股 / 港股用 akshare 全市场快照，都是真正的全市场口径；
- ``sample``   期货 / 贵金属 / 外汇没有稳定的全市场快照接口，用本地标的字典采样若干
               主力品种的最近两根日线合成，只代表样本；
- ``unavailable`` 该市场本次一行数据都没取到。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pandas as pd

from app.core.cache import cache
from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import MarketKey
from app.services.market import ashare, persist
from app.services.market.base import pick_column, to_float
from app.services.market.catalog import MARKET_INFO
from app.services.market.registry import get_adapter
from app.services.market.symbols import symbol_cache

#: 「涨停 / 跌停」判定阈值（涨跌幅 %），不同市场波动幅度差异很大
LIMIT_THRESHOLD: dict[MarketKey, float] = {
    MarketKey.A_SHARE: 9.8,
    MarketKey.US_STOCK: 9.5,
    MarketKey.HK_STOCK: 9.5,
    MarketKey.FUTURES: 5.0,
    MarketKey.METALS: 3.0,
    MarketKey.FOREX: 1.0,
}

#: 没有全市场快照的市场，情绪统计最多采样多少个品种
SAMPLE_LIMIT: dict[MarketKey, int] = {
    MarketKey.A_SHARE: 20,
    MarketKey.FUTURES: 15,
    MarketKey.METALS: 8,
    MarketKey.FOREX: 8,
    MarketKey.US_STOCK: 12,
    MarketKey.HK_STOCK: 12,
}

#: 单个榜单 / 板块榜最多返回多少行（请求 limit 更大时也不会失控）
RANKING_CAP = 30
#: 缓存里按这个条数计算榜单，再按调用方 limit 切片，避免同一市场重复取数
_CANONICAL_LIMIT = 30


def _clean_symbol(market: MarketKey, raw: Any) -> str:
    """把上游快照代码统一成本地字典口径（sh600000 -> 600000、105.AAPL -> AAPL）。"""
    text = str(raw or "").strip()
    if not text:
        return ""
    if market in (MarketKey.A_SHARE, MarketKey.HK_STOCK):
        digits = "".join(ch for ch in text if ch.isdigit())
        if digits:
            return digits.zfill(5) if market is MarketKey.HK_STOCK else digits
    if market is MarketKey.US_STOCK and "." in text:
        return text.split(".")[-1].upper()
    return text


def _sample_symbols(market: MarketKey, size: int) -> list[str]:
    """默认品种 + 本地字典采样，保持顺序去重。"""
    merged: list[str] = []
    candidates = [
        *MARKET_INFO[market].default_symbols,
        *(item.symbol for item in symbol_cache.search("", market, size)),
    ]
    for symbol in candidates:
        cleaned = _clean_symbol(market, symbol)
        if cleaned and cleaned not in merged:
            merged.append(cleaned)
    return merged[: max(size, len(MARKET_INFO[market].default_symbols))]


def _rows(market: MarketKey, frame: pd.DataFrame) -> list[dict[str, Any]]:
    symbol_col = pick_column(frame, "symbol", "代码")
    name_col = pick_column(frame, "name", "名称")
    price_col = pick_column(frame, "price", "最新价", "现价")
    prev_close_col = pick_column(frame, "prev_close", "昨收", "昨收价")
    open_col = pick_column(frame, "open", "今开", "开盘", "开盘价")
    high_col = pick_column(frame, "high", "最高", "最高价")
    low_col = pick_column(frame, "low", "最低", "最低价")
    pct_col = pick_column(frame, "change_pct", "涨跌幅")
    amount_col = pick_column(frame, "amount", "成交额")
    volume_col = pick_column(frame, "volume", "成交量")

    items: list[dict[str, Any]] = []
    for record in frame.to_dict(orient="records"):
        symbol = _clean_symbol(market, record.get(symbol_col) if symbol_col else "")
        if not symbol:
            continue
        name = str(record.get(name_col, "") or "") if name_col else ""
        items.append(
            {
                "symbol": symbol,
                "name": name or symbol,
                "price": to_float(record.get(price_col) if price_col else 0),
                "prev_close": to_float(
                    record.get(prev_close_col) if prev_close_col else 0
                ),
                "open": to_float(record.get(open_col) if open_col else 0),
                "high": to_float(record.get(high_col) if high_col else 0),
                "low": to_float(record.get(low_col) if low_col else 0),
                "change_pct": to_float(record.get(pct_col) if pct_col else 0),
                "amount": to_float(record.get(amount_col) if amount_col else 0),
                "volume": to_float(record.get(volume_col) if volume_col else 0),
            }
        )
    return items


def _unavailable(market: MarketKey, source: str, error: str) -> dict[str, Any]:
    """整块取数失败时的空壳，字段结构与正常响应一致，前端无需分支。"""
    info = MARKET_INFO[market]
    threshold = LIMIT_THRESHOLD.get(market, 5.0)
    return {
        "market": market.value,
        "name": info.name,
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "scope": "unavailable",
        "scope_note": "本次未取到数据",
        "sample_size": 0,
        "threshold": threshold,
        "breadth": {
            "total": 0,
            "up": 0,
            "down": 0,
            "flat": 0,
            "up_ratio": 0.0,
            "avg_change_pct": None,
            "limit_up": 0,
            "limit_down": 0,
            "activity_ratio": None,
            "real_change_pct": None,
        },
        "capital": {
            "amount": 0.0,
            "volume": 0.0,
            "net_inflow": None,
            "net_inflow_pct": None,
            "net_inflow_source": "",
            "net_inflow_note": "",
            "amount_top": [],
        },
        "top_gainers": [],
        "top_losers": [],
        "sectors": [],
        "note": "该市场本次未取到数据，可稍后刷新重试",
        "errors": {"sentiment": error},
    }


def sentiment_cache_key(market: MarketKey | str) -> str:
    """市场情绪的内存缓存键（与落盘文件名解耦）。"""
    name = market.value if isinstance(market, MarketKey) else str(market)
    return cache.make_key("market:sentiment", market=name)


async def market_sentiment(market: MarketKey, *, limit: int = 10) -> dict[str, Any]:
    """市场情绪 + 资金概览（TTL 缓存 + 过期先返回旧值）。

    缓存按 `_CANONICAL_LIMIT` 计算、按调用方 limit 切片：同一个市场不会因为
    榜单条数不同而被重复计算一遍（A 股口径一次要十几秒）。
    """
    key = sentiment_cache_key(market)

    async def factory() -> dict[str, Any]:
        payload = await _build(market, _CANONICAL_LIMIT)
        persist.save_sentiment(market.value, payload)
        return payload

    payload = await cache.get_or_set(
        key,
        settings.ashare_cache_ttl,
        factory,
        stale_ttl=settings.ashare_stale_ttl,
    )
    return _slice_ranking(payload, limit)


def _slice_ranking(payload: dict[str, Any], limit: int) -> dict[str, Any]:
    """按调用方要的条数裁剪榜单，其余字段原样返回。"""
    cap = max(1, min(limit, RANKING_CAP))
    capital = dict(payload.get("capital") or {})
    capital["amount_top"] = list(capital.get("amount_top") or [])[:cap]
    return {
        **payload,
        "capital": capital,
        "top_gainers": list(payload.get("top_gainers") or [])[:cap],
        "top_losers": list(payload.get("top_losers") or [])[:cap],
        "sectors": list(payload.get("sectors") or [])[:cap],
    }


async def _build(market: MarketKey, limit: int) -> dict[str, Any]:
    if market is MarketKey.A_SHARE:
        return await _build_ashare(limit)
    return await _build_sampled(market, limit)


# ------------------------------------------------------------------ A 股：全市场口径


def _activity_num(activity: dict[str, Any], *keys: str) -> float:
    """市场活跃度指标里的数值（可能带 % 或千分位）。"""
    for key in keys:
        for candidate in (key, f"{key}:"):
            if candidate in activity:
                return to_float(str(activity[candidate]))
    return 0.0


async def _build_ashare(limit: int) -> dict[str, Any]:
    market = MarketKey.A_SHARE
    info = MARKET_INFO[market]
    threshold = LIMIT_THRESHOLD[market]
    source = "akshare:A股全景(交易所统计/东财/同花顺)"
    try:
        snap = await ashare.snapshot(limit_up_limit=max(limit, 20), sector_limit=40)
    except Exception as exc:  # noqa: BLE001 - 情绪接口尽量不整体失败
        logger.warning("[{}] 市场情绪取数失败：{}", market.value, exc)
        return _unavailable(market, source, f"{type(exc).__name__}: {exc}")

    activity = snap.get("activity") or {}
    up = _activity_num(activity, "上涨")
    down = _activity_num(activity, "下跌")
    flat = _activity_num(activity, "平盘")
    total = up + down + flat
    limit_up_pool = int(snap.get("limit_up", {}).get("count") or 0)
    limit_down_pool = int(snap.get("limit_down", {}).get("count") or 0)
    limit_up = float(limit_up_pool or _activity_num(activity, "涨停"))
    limit_down = float(limit_down_pool or _activity_num(activity, "跌停"))

    indices = snap.get("indices") or []
    by_code = {str(item.get("code")): item for item in indices}
    amount = to_float(by_code.get("000001", {}).get("amount")) + to_float(
        by_code.get("399001", {}).get("amount")
    )
    if not amount:
        # 指数成交额拿不到时用板块资金流（流入 + 流出）近似两市成交额
        amount = sum(
            to_float(item.get("inflow")) + to_float(item.get("outflow"))
            for item in (snap.get("sectors", {}).get("flow") or [])
        )

    flow = snap.get("fund_flow") or {}
    net_inflow = flow.get("main_net")
    net_inflow = None if net_inflow is None else to_float(net_inflow)

    gainers = [_limit_item(item) for item in (snap.get("limit_up", {}).get("items") or [])]
    losers = [_limit_item(item) for item in (snap.get("limit_down", {}).get("items") or [])]
    sectors = [_sector_item(item) for item in (snap.get("sectors", {}).get("flow") or [])]

    cap = max(1, min(limit, RANKING_CAP))
    real_pct = activity.get("真实涨跌幅")
    return {
        "market": market.value,
        "name": info.name,
        "as_of": snap.get("as_of") or datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "scope": "market",
        "scope_note": "交易所全市场统计口径（全市场涨跌家数 / 成交额 / 主力资金）",
        "sample_size": int(total),
        "threshold": threshold,
        "breadth": {
            "total": int(total),
            "up": int(up),
            "down": int(down),
            "flat": int(flat),
            "up_ratio": round(up / total * 100, 2) if total else 0.0,
            "avg_change_pct": None,
            "limit_up": int(limit_up),
            "limit_down": int(limit_down),
            "activity_ratio": to_float(activity.get("活跃度")) or None,
            "real_change_pct": to_float(real_pct) if real_pct is not None else None,
        },
        "capital": {
            "amount": amount,
            "volume": 0.0,
            "net_inflow": net_inflow,
            "net_inflow_pct": to_float(flow.get("main_pct")) if net_inflow is not None else None,
            "net_inflow_source": str(flow.get("source") or ""),
            "net_inflow_note": str(flow.get("note") or ""),
            "amount_top": sorted(sectors, key=lambda item: item["amount"], reverse=True)[:cap],
        },
        "top_gainers": gainers[:cap],
        "top_losers": losers[:cap],
        "sectors": sorted(sectors, key=lambda item: item["main_net"], reverse=True)[:cap],
        "note": "全市场口径：涨跌家数与两市成交额来自交易所统计，主力资金与板块资金来自东财 / 同花顺",
        "errors": dict(snap.get("errors") or {}),
    }


def _limit_item(item: dict[str, Any]) -> dict[str, Any]:
    """涨停 / 跌停股池一行 -> 榜单条目。"""
    return {
        "symbol": str(item.get("symbol") or ""),
        "name": str(item.get("name") or ""),
        "price": to_float(item.get("price")),
        "change_pct": to_float(item.get("change_pct")),
        "amount": to_float(item.get("amount")),
        "volume": 0.0,
        "industry": str(item.get("industry") or ""),
        "tag": str(item.get("limit_up_days") or ""),
        "market": MarketKey.A_SHARE.value,
    }


def _sector_item(item: dict[str, Any]) -> dict[str, Any]:
    """行业资金流一行 -> 板块资金榜条目。"""
    inflow = to_float(item.get("inflow"))
    outflow = to_float(item.get("outflow"))
    return {
        "name": str(item.get("name") or ""),
        "change_pct": to_float(item.get("change_pct")),
        "main_net": to_float(item.get("main_net")),
        "main_pct": to_float(item.get("main_pct")),
        "inflow": inflow,
        "outflow": outflow,
        # 东财口径只给净额，成交额由上游直接给出；同花顺口径才是流入 + 流出
        "amount": to_float(item.get("amount")) or inflow + outflow,
        "leader": str(item.get("leader") or ""),
        "companies": int(to_float(item.get("companies"))),
        "source": str(item.get("source") or ""),
    }


# ------------------------------------------------------------------ 其他市场：采样口径

#: 有几个市场 akshare 提供全市场快照接口（东财），先试全市场再退回采样
FULL_MARKET_CANDIDATES: frozenset[MarketKey] = frozenset(
    {MarketKey.US_STOCK, MarketKey.HK_STOCK}
)


async def _build_sampled(market: MarketKey, limit: int) -> dict[str, Any]:
    info = MARKET_INFO[market]
    adapter = get_adapter(market)
    threshold = LIMIT_THRESHOLD.get(market, 5.0)
    sample = _sample_symbols(market, SAMPLE_LIMIT.get(market, 12))

    frame: pd.DataFrame | None = None
    source = adapter.name
    if market in FULL_MARKET_CANDIDATES:
        # 有全市场快照接口时优先用全市场口径；拿到的是日线合成说明没取到，跳过
        try:
            candidate, candidate_source = await adapter.spot_frame(None)
            if candidate is not None and not candidate.empty and candidate_source != "kline:snapshot":
                frame, source = candidate, candidate_source
        except Exception as exc:  # noqa: BLE001 - 全市场快照只是更优解，失败不算错
            logger.debug("[{}] 全市场快照不可用：{}", market.value, exc)

    if frame is None:
        try:
            frame, source = await adapter.spot_frame(sample)
        except Exception as exc:  # noqa: BLE001 - 情绪接口尽量不整体失败
            logger.warning("[{}] 市场情绪取数失败：{}", market.value, exc)
            return _unavailable(market, adapter.name, f"{type(exc).__name__}: {exc}")

    items = _rows(market, frame)
    total = len(items)
    up = sum(1 for item in items if item["change_pct"] > 0)
    down = sum(1 for item in items if item["change_pct"] < 0)
    flat = total - up - down
    avg_change = sum(float(item["change_pct"]) for item in items) / total if total else 0.0
    ranked = sorted(items, key=lambda item: item["change_pct"], reverse=True)
    by_amount = sorted(items, key=lambda item: item["amount"], reverse=True)
    cap = max(1, min(limit, RANKING_CAP))
    # 领涨 / 领跌榜只收真的涨 / 真跌的样本，样本全为同向时另一边就是空榜
    gainers = [item for item in ranked if item["change_pct"] > 0][:cap]
    losers = [item for item in reversed(ranked) if item["change_pct"] < 0][:cap]

    return {
        "market": market.value,
        "name": info.name,
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "scope": "market" if source != "kline:snapshot" else "sample",
        "scope_note": (
            f"全市场快照口径（{total} 个标的）"
            if source != "kline:snapshot"
            else f"采样口径：本地字典中的 {total} 个主力品种，不代表全市场"
        ),
        "sample_size": total,
        "threshold": threshold,
        "breadth": {
            "total": total,
            "up": up,
            "down": down,
            "flat": flat,
            "up_ratio": round(up / total * 100, 2) if total else 0.0,
            "avg_change_pct": round(avg_change, 4),
            "limit_up": sum(1 for item in items if item["change_pct"] >= threshold),
            "limit_down": sum(1 for item in items if item["change_pct"] <= -threshold),
            "activity_ratio": None,
            "real_change_pct": None,
        },
        "capital": {
            "amount": sum(float(item["amount"]) for item in items),
            "volume": sum(float(item["volume"]) for item in items),
            # 非 A 股市场没有公开的主力资金口径，前端会明确标注「暂无」
            "net_inflow": None,
            "net_inflow_pct": None,
            "net_inflow_source": "",
            "net_inflow_note": "该市场暂无公开的主力资金口径",
            "amount_top": by_amount[:cap],
        },
        "top_gainers": gainers,
        "top_losers": losers,
        "sectors": [],
        "note": (
            "该市场缺少稳定的全市场实时快照接口，统计的是本地字典中主力品种的样本，"
            "仅用于观察情绪方向"
            if source == "kline:snapshot"
            else ""
        ),
        "errors": {},
    }
