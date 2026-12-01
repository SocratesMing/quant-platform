"""个股详情：公司简况 / 财务信息 / 资金流入流出。

上游选择说明（本机东财 ``push2`` 集群会被直接断连，``stock_individual_info_em``、
``stock_individual_fund_flow`` 都走它，因此这里一律避开）：

* **公司简况**：巨潮资讯 ``stock_profile_cninfo``，主营补充同花顺 ``stock_zyjs_ths``；
* **财务信息**：同花顺财务摘要 ``stock_financial_abstract_ths``（按报告期）；
* **资金流入流出**：新浪成交分布 ``MoneyFlow.ssl_qsfx_lscjfb``。

资金流为什么不用同花顺：``stock_fund_flow_individual`` 一次返回**全市场**
5000+ 行、按页翻 50 多次、冷启动 20 秒以上，连续翻页还会被要求登录
（``page_info`` 节点消失直接抛 ``AttributeError``）；新浪成交分布是**按个股**
取数的，0.2 秒返回 30 天逐日明细，还自带超大单 / 大单 / 中单 / 小单四档拆解。

新浪四档口径经实测自洽：``netamount == r0_net + r1_net + r2_net + r3_net``，
其中 ``rX`` 是该档**成交额**、``rX_net`` 是该档**净额**，
因此 ``流入 =（成交额 + 净额）/ 2``、``流出 =（成交额 - 净额）/ 2``。
主力口径按行业惯例取「超大单 + 大单」。

三个区块各自取数、各自降级，单个上游异常不会让整页不可用，失败原因统一放进
``errors``（沿用 ``ashare.py`` 的区块级错误约定）。
"""

from __future__ import annotations

import asyncio
import json
import math
from datetime import datetime
from typing import Any

import pandas as pd

from app.core.cache import cache
from app.core.config import settings
from app.core.logging import logger
from app.services.market.ashare import (  # noqa: PLC2701 - 复用同包内的解析工具
    SINA_QUOTE_HEADERS,
    _cn_amount,
    _digits,
    _local_symbol_names,
    _records,
    _safe,
    _sina_code,
    _text,
    _with_retry,
)
from app.services.market.base import run_blocking, to_float

#: 公司简况 / 财务数据基本按季度才变，缓存可以放长一些
PROFILE_TTL = 3600.0
FINANCIAL_TTL = 3600.0

#: 财务表展示多少个报告期（最新在前）
FINANCIAL_PERIODS = 12

#: 新浪成交分布：一次取多少天（算近 20 日累计至少要 20 天）
SINA_MONEY_FLOW_URL = (
    "https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
    "MoneyFlow.ssl_qsfx_lscjfb"
)
SINA_MONEY_FLOW_TIMEOUT = 12.0
MONEY_FLOW_DAYS = 30
#: 逐日明细展示多少天
MONEY_FLOW_HISTORY = 20

#: 资金流窗口：展示标签 -> 回看天数
MONEY_FLOW_WINDOWS: tuple[tuple[str, int], ...] = (
    ("近 3 日", 3),
    ("近 5 日", 5),
    ("近 10 日", 10),
    ("近 20 日", 20),
)

#: 新浪成交分布的四档单量：字段前缀 -> (展示名, 说明)
MONEY_FLOW_LEVELS: tuple[tuple[str, str, str], ...] = (
    ("r0", "超大单", "单笔成交额 ≥ 100 万元"),
    ("r1", "大单", "单笔 20 万 ~ 100 万元"),
    ("r2", "中单", "单笔 4 万 ~ 20 万元"),
    ("r3", "小单", "单笔 < 4 万元"),
)

#: 主力口径包含的单量档位
MAIN_LEVELS = frozenset({"r0", "r1"})

#: 财务摘要字段：输出名 -> (同花顺列名, 取值类型)
#: 取值类型 amount=带中文单位的金额（亿/万），pct=百分比，num=普通数值
FINANCIAL_FIELDS: tuple[tuple[str, str, str], ...] = (
    ("revenue", "营业总收入", "amount"),
    ("revenue_yoy", "营业总收入同比增长率", "pct"),
    ("net_profit", "净利润", "amount"),
    ("net_profit_yoy", "净利润同比增长率", "pct"),
    ("deducted_net_profit", "扣非净利润", "amount"),
    ("deducted_net_profit_yoy", "扣非净利润同比增长率", "pct"),
    ("eps", "基本每股收益", "num"),
    ("bvps", "每股净资产", "num"),
    ("ocf_per_share", "每股经营现金流", "num"),
    ("roe", "净资产收益率", "pct"),
    ("gross_margin", "销售毛利率", "pct"),
    ("net_margin", "销售净利率", "pct"),
    ("debt_ratio", "资产负债率", "pct"),
    ("current_ratio", "流动比率", "num"),
    ("quick_ratio", "速动比率", "num"),
)

#: 巨潮公司简况里直接展示的文本字段：输出名 -> 原始列名
PROFILE_TEXT_FIELDS: tuple[tuple[str, str], ...] = (
    ("full_name", "公司名称"),
    ("english_name", "英文名称"),
    ("former_name", "曾用简称"),
    ("industry", "所属行业"),
    ("market", "所属市场"),
    ("legal_person", "法人代表"),
    ("found_date", "成立日期"),
    ("list_date", "上市日期"),
    ("website", "官方网站"),
    ("email", "电子邮箱"),
    ("phone", "联系电话"),
    ("fax", "传真"),
    ("address", "注册地址"),
    ("office_address", "办公地址"),
    ("postcode", "邮政编码"),
    ("main_business", "主营业务"),
    ("business_scope", "经营范围"),
    ("intro", "机构简介"),
    ("indices", "入选指数"),
)

#: 同花顺「按报告期」的季报 / 年报归属
_REPORT_LABELS: dict[str, str] = {
    "03-31": "一季报",
    "06-30": "中报",
    "09-30": "三季报",
    "12-31": "年报",
}


def _fin_value(raw: Any, kind: str) -> float | None:
    """财务字段取值：``1.47亿`` / ``46.84%`` / ``1.1700`` -> 数值，无数据返回 None。

    同花顺对缺失项会返回字符串 ``False``（而不是空值），这类一律当成「没有数据」，
    前端显示 ``--`` 而不是误导性的 0。
    """
    text = str(raw if raw is not None else "").strip().replace(",", "")
    if text in {"", "-", "--", "False", "None", "nan", "NaN", "null"}:
        return None
    scale = 1.0
    if text.endswith("亿"):
        scale, text = 1e8, text[:-1]
    elif text.endswith("万"):
        scale, text = 1e4, text[:-1]
    value = to_float(text, default=float("nan"))
    if math.isnan(value):
        return None
    if kind == "pct":
        return round(value, 4)
    return round(value * scale, 4)


def _report_label(period: str) -> str:
    return _REPORT_LABELS.get(str(period)[-5:], "")


# ------------------------------------------------------------------ 公司简况


async def _company_profile(symbol: str) -> dict[str, Any]:
    """公司简况：巨潮概况为主，同花顺主营介绍补「产品类型 / 产品名称」。"""
    import akshare as ak  # noqa: PLC0415

    frame = await _with_retry(lambda: run_blocking(ak.stock_profile_cninfo, symbol=symbol))
    rows = _records(frame if isinstance(frame, pd.DataFrame) else None)
    if not rows:
        raise RuntimeError("巨潮公司概况返回空数据")
    row = rows[0]

    profile: dict[str, Any] = {key: _text(row, source) for key, source in PROFILE_TEXT_FIELDS}
    # 巨潮的注册资金单位是万元，统一换算成元再返回
    profile["registered_capital"] = _cn_amount(row.get("注册资金")) * 1e4
    profile["a_code"] = _digits(row.get("A股代码")) or symbol
    profile["a_name"] = _text(row, "A股简称")
    profile["h_code"] = _text(row, "H股代码")
    profile["h_name"] = _text(row, "H股简称")
    profile["products"] = ""
    profile["product_types"] = ""

    try:
        extra = await _with_retry(lambda: run_blocking(ak.stock_zyjs_ths, symbol=symbol))
        extra_rows = _records(extra if isinstance(extra, pd.DataFrame) else None)
        if extra_rows:
            profile["products"] = _text(extra_rows[0], "产品名称")
            profile["product_types"] = _text(extra_rows[0], "产品类型")
            if not profile["main_business"]:
                profile["main_business"] = _text(extra_rows[0], "主营业务")
    except Exception as exc:  # noqa: BLE001 - 主营介绍只是补充，拿不到不影响主信息
        logger.warning("[个股详情] {} 主营介绍取数失败：{}", symbol, exc)

    return profile


# ------------------------------------------------------------------ 财务信息


async def _financials(symbol: str) -> dict[str, Any]:
    """财务信息：同花顺按报告期的财务摘要，只保留最近若干期。"""
    import akshare as ak  # noqa: PLC0415

    frame = await _with_retry(
        lambda: run_blocking(ak.stock_financial_abstract_ths, symbol=symbol, indicator="按报告期")
    )
    rows = _records(frame if isinstance(frame, pd.DataFrame) else None)
    if not rows:
        raise RuntimeError("同花顺财务摘要返回空数据")

    periods: list[dict[str, Any]] = []
    for row in rows:
        period = _text(row, "报告期")
        if not period:
            continue
        item: dict[str, Any] = {"period": period, "report": _report_label(period)}
        for key, column, kind in FINANCIAL_FIELDS:
            item[key] = _fin_value(row.get(column), kind)
        periods.append(item)
    if not periods:
        raise RuntimeError("财务摘要没有可用的报告期")

    periods.sort(key=lambda item: str(item["period"]), reverse=True)
    return {
        "periods": periods[:FINANCIAL_PERIODS],
        "latest": periods[0],
        "total_periods": len(periods),
        "available_fields": [key for key, _, _ in FINANCIAL_FIELDS],
    }


# ------------------------------------------------------------------ 资金流入流出


def _money_flow_row(row: dict[str, Any]) -> dict[str, Any]:
    """一行成交分布 -> 四档单量的流入 / 流出 / 净额 + 主力汇总。"""
    levels: list[dict[str, Any]] = []
    main_net = main_inflow = main_outflow = 0.0
    for prefix, label, note in MONEY_FLOW_LEVELS:
        turnover = to_float(row.get(prefix))
        net = to_float(row.get(f"{prefix}_net"))
        inflow = (turnover + net) / 2
        outflow = (turnover - net) / 2
        levels.append(
            {
                "key": prefix,
                "label": label,
                "note": note,
                "turnover": round(turnover, 2),
                "net": round(net, 2),
                "inflow": round(inflow, 2),
                "outflow": round(outflow, 2),
            }
        )
        if prefix in MAIN_LEVELS:
            main_net += net
            main_inflow += inflow
            main_outflow += outflow

    return {
        "date": _text(row, "opendate"),
        "close": to_float(row.get("trade")),
        "change_pct": round(to_float(row.get("changeratio")) * 100, 4),
        "net_amount": round(to_float(row.get("netamount")), 2),
        "net_ratio": round(to_float(row.get("ratioamount")) * 100, 4),
        "main_net": round(main_net, 2),
        "main_inflow": round(main_inflow, 2),
        "main_outflow": round(main_outflow, 2),
        "levels": levels,
    }


async def _money_flow_history(symbol: str) -> list[dict[str, Any]]:
    """新浪成交分布：按个股取最近 ``MONEY_FLOW_DAYS`` 天逐日资金流。"""
    import httpx  # noqa: PLC0415

    async with httpx.AsyncClient(
        timeout=httpx.Timeout(SINA_MONEY_FLOW_TIMEOUT, connect=4.0),
        headers=SINA_QUOTE_HEADERS,
        trust_env=False,
    ) as client:
        response = await client.get(
            SINA_MONEY_FLOW_URL,
            params={
                "page": 1,
                "num": MONEY_FLOW_DAYS,
                "sort": "opendate",
                "asc": 0,
                "daima": _sina_code(_digits(symbol) or symbol),
            },
        )
        response.raise_for_status()
        payload = json.loads(response.text or "[]")

    if not isinstance(payload, list) or not payload:
        raise RuntimeError(f"新浪成交分布没有 {_digits(symbol)} 的资金流数据")
    rows = [_money_flow_row(row) for row in payload if isinstance(row, dict)]
    rows = [row for row in rows if row["date"]]
    if not rows:
        raise RuntimeError("新浪成交分布返回的数据没有可用日期")
    return rows


def _money_flow_windows(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按窗口累计净额与区间涨跌幅（数据不足的窗口直接跳过）。"""
    windows: list[dict[str, Any]] = []
    for label, days in MONEY_FLOW_WINDOWS:
        window = history[:days]
        if len(window) < days:
            continue
        start, end = window[-1], window[0]
        base = to_float(start.get("close"))
        windows.append(
            {
                "label": label,
                "days": days,
                "start": start["date"],
                "end": end["date"],
                "net_amount": round(sum(item["net_amount"] for item in window), 2),
                "main_net": round(sum(item["main_net"] for item in window), 2),
                "change_pct": round((to_float(end.get("close")) / base - 1) * 100, 4) if base else None,
            }
        )
    return windows


async def _fund_flow(symbol: str) -> dict[str, Any]:
    """资金流入流出：今日四档拆解 + 多窗口累计 + 逐日明细。"""
    history = await _money_flow_history(symbol)
    return {
        "today": history[0],
        "windows": _money_flow_windows(history),
        "history": history[:MONEY_FLOW_HISTORY],
        "days": len(history),
        "main_note": "主力 = 超大单 + 大单",
        "source": "sina:MoneyFlow.ssl_qsfx_lscjfb",
    }


# ------------------------------------------------------------------ 组装


async def _cached_profile(symbol: str) -> dict[str, Any]:
    return await cache.get_or_set(
        cache.make_key("ashare:stock_profile", symbol=symbol),
        PROFILE_TTL,
        lambda: _company_profile(symbol),
        stale_ttl=settings.ashare_stale_ttl,
    )


async def _cached_financial(symbol: str) -> dict[str, Any]:
    return await cache.get_or_set(
        cache.make_key("ashare:stock_financial", symbol=symbol),
        FINANCIAL_TTL,
        lambda: _financials(symbol),
        stale_ttl=settings.ashare_stale_ttl,
    )


async def _stock_detail(symbol: str) -> dict[str, Any]:
    code = _digits(symbol) or str(symbol)
    (profile, profile_error), (financial, financial_error), (fund_flow, fund_error) = (
        await asyncio.gather(
            _safe("公司简况", lambda: _cached_profile(code)),
            _safe("财务信息", lambda: _cached_financial(code)),
            _safe("资金流入流出", lambda: _fund_flow(code)),
        )
    )

    errors: dict[str, str] = {}
    if profile_error:
        errors["profile"] = profile_error
    if financial_error:
        errors["financial"] = financial_error
    if fund_error:
        errors["fund_flow"] = fund_error

    name = ""
    if isinstance(profile, dict):
        name = str(profile.get("a_name") or profile.get("full_name") or "")
    if not name:
        name = _local_symbol_names([code]).get(code, "")

    return {
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "symbol": code,
        "name": name or code,
        "market": "a_share",
        "profile": profile if isinstance(profile, dict) else None,
        "financial": financial if isinstance(financial, dict) else None,
        "fund_flow": fund_flow if isinstance(fund_flow, dict) else None,
        "errors": errors,
    }


async def stock_detail(symbol: str) -> dict[str, Any]:
    """个股详情：公司简况 + 财务信息 + 资金流入流出（区块级降级）。"""
    key = cache.make_key("ashare:stock_detail", symbol=_digits(symbol) or symbol)
    return await cache.get_or_set(
        key,
        settings.ashare_cache_ttl,
        lambda: _stock_detail(symbol),
        stale_ttl=settings.ashare_stale_ttl,
    )
