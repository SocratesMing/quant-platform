"""A 股市场全景：涨停板 / 资金详情 / 板块详情 / 沪深科创涨跌。

数据接口全部来自 akshare（https://akshare.akfamily.xyz/index.html）。
每个区块独立取数、独立降级，单个接口异常不会让整页不可用。
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from datetime import date, datetime, timedelta
from datetime import time as clock_time
from typing import Any

import pandas as pd

from app.core.cache import cache
from app.core.config import settings
from app.core.logging import logger
from app.schemas.market import MarketKey
from app.services.market import persist
from app.services.market.base import pick_column, run_blocking, to_float
from app.services.market.market_time import market_timezone
from app.services.market.trading_calendar import is_trading_day, latest_closed_session

# 沪深科创北 关键指数（代码 -> 展示名），akshare 返回代码带 sh/sz/bj 前缀
KEY_INDICES: dict[str, str] = {
    "000001": "上证指数",
    "399001": "深证成指",
    "399006": "创业板指",
    "000688": "科创50",
    "399005": "中小100",
    "899050": "北证50",
}


def _plain(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (pd.Timestamp, datetime)):
        return value.isoformat(sep=" ", timespec="seconds")
    if hasattr(value, "item"):
        try:
            return value.item()
        except (ValueError, AttributeError):
            return str(value)
    if isinstance(value, float) and pd.isna(value):
        return None
    return value


def _records(frame: pd.DataFrame | None) -> list[dict[str, Any]]:
    if frame is None or frame.empty:
        return []
    return [
        {str(key): _plain(value) for key, value in row.items()}
        for row in frame.to_dict(orient="records")
    ]


def _num(row: dict[str, Any], *names: Any) -> float:
    for name in names:
        if name and name in row and row[name] is not None:
            return to_float(row[name])
    return 0.0


def _text(row: dict[str, Any], *names: Any) -> str:
    for name in names:
        if not name:
            continue
        value = row.get(name)
        if value not in (None, ""):
            return str(value).strip()
    return ""


async def _safe(label: str, factory: Callable[[], Awaitable[Any]]) -> tuple[Any, str]:
    try:
        return await factory(), ""
    except Exception as exc:  # noqa: BLE001
        logger.warning("[A股市场全景] {} 取数失败：{}", label, exc)
        return None, f"{label}: {type(exc).__name__}: {exc}"


async def _with_retry(
    factory: Callable[[], Awaitable[Any]], *, attempts: int = 2, delay: float = 0.5
) -> Any:
    """上游（多为东财 push2）偶发 RemoteDisconnected，快速重试一次通常就能拿到数据。

    超时错误不再重试，避免把一次 20s 超时直接翻倍成 40s。
    """
    last: Exception | None = None
    for index in range(max(1, attempts)):
        try:
            return await factory()
        except Exception as exc:  # noqa: BLE001
            last = exc
            message = str(exc).lower()
            is_timeout = isinstance(exc, TimeoutError) or "超时" in message or "timed out" in message
            if is_timeout or index + 1 >= attempts:
                break
            await asyncio.sleep(delay * (index + 1))
    raise last if last is not None else RuntimeError("取数失败")


async def _index_frame() -> pd.DataFrame:
    import akshare as ak  # noqa: PLC0415

    errors: list[str] = []
    for label, call in (
        ("sina", ak.stock_zh_index_spot_sina),
        ("em-重要指数", lambda: ak.stock_zh_index_spot_em(symbol="沪深重要指数")),
        ("em", lambda: ak.stock_zh_index_spot_em(symbol="上证系列指数")),
    ):
        try:
            # 新浪偶尔返回 HTML、东财偶尔 RemoteDisconnected，快速重试一次通常就能过
            frame = await _with_retry(lambda call=call: run_blocking(call))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {exc}")
            continue
        if frame is not None and not frame.empty:
            return frame
        errors.append(f"{label}: 空数据")
    raise RuntimeError("；".join(errors) or "指数行情不可用")


def _normalize_indices(frame: pd.DataFrame) -> list[dict[str, Any]]:
    code_col = pick_column(frame, "代码", "code", "指数代码")
    name_col = pick_column(frame, "名称", "name", "指数名称")
    price_col = pick_column(frame, "最新价", "最新报价", "price", "收盘")
    change_col = pick_column(frame, "涨跌额", "change")
    pct_col = pick_column(frame, "涨跌幅", "change_pct")
    amount_col = pick_column(frame, "成交额", "amount")
    if code_col is None:
        return []

    out: list[dict[str, Any]] = []
    for row in _records(frame):
        code = _text(row, code_col).lower()
        digits = "".join(ch for ch in code if ch.isdigit())
        if digits not in KEY_INDICES:
            continue
        out.append(
            {
                "code": digits,
                "name": _text(row, name_col) or KEY_INDICES[digits],
                "price": _num(row, price_col),
                "change": _num(row, change_col),
                "change_pct": _num(row, pct_col),
                "amount": _num(row, amount_col),
            }
        )
    order = {code: index for index, code in enumerate(KEY_INDICES)}
    out.sort(key=lambda item: order.get(str(item["code"]), 99))
    return out


async def _zt_frame(interface: str, label: str) -> list[dict[str, Any]]:
    """涨停 / 跌停股池：从今天往前找最近一个有数据的交易日。"""
    import akshare as ak  # noqa: PLC0415

    func = getattr(ak, interface)
    today = datetime.now()
    last_error = ""
    for offset in range(0, 8):
        day = (today - timedelta(days=offset)).strftime("%Y%m%d")
        try:
            frame = await run_blocking(func, date=day)
        except Exception as exc:  # noqa: BLE001
            last_error = f"{label} {day}: {type(exc).__name__}: {exc}"
            continue
        if frame is not None and not frame.empty:
            return _normalize_zt(frame)
    raise RuntimeError(last_error or f"{label}: 近 7 日无数据")


def _normalize_zt(frame: pd.DataFrame) -> list[dict[str, Any]]:
    code_col = pick_column(frame, "代码", "code")
    name_col = pick_column(frame, "名称", "name")
    price_col = pick_column(frame, "最新价", "price")
    pct_col = pick_column(frame, "涨跌幅", "change_pct")
    amount_col = pick_column(frame, "成交额", "amount")
    turnover_col = pick_column(frame, "换手率", "turnover_rate")
    seal_col = pick_column(frame, "封板资金", "封单资金", "seal_amount")
    first_col = pick_column(frame, "首次封板时间", "first_time")
    last_col = pick_column(frame, "最后封板时间", "last_time")
    break_col = pick_column(frame, "炸板次数", "break_count")
    days_col = pick_column(frame, "连板数", "涨停统计", "limit_up_days")
    industry_col = pick_column(frame, "所属行业", "industry")

    items: list[dict[str, Any]] = []
    for row in _records(frame):
        items.append(
            {
                "symbol": _text(row, code_col),
                "name": _text(row, name_col),
                "price": _num(row, price_col),
                "change_pct": _num(row, pct_col),
                "amount": _num(row, amount_col),
                "turnover_rate": _num(row, turnover_col),
                "seal_amount": _num(row, seal_col),
                "first_seal_time": _text(row, first_col),
                "last_seal_time": _text(row, last_col),
                "break_count": int(_num(row, break_col)),
                "limit_up_days": _text(row, days_col),
                "industry": _text(row, industry_col),
            }
        )
    return items


async def _activity_legu() -> dict[str, Any]:
    import akshare as ak  # noqa: PLC0415

    # 注意：这里刻意不加重试。乐咕接口失效时是「先挂十几秒再报 No tables found」，
    # 重试只会让整份快照多等一倍；失败就交给前端标注该区块不可用。
    frame = await run_blocking(ak.stock_market_activity_legu)
    if frame is None or frame.empty:
        return {}
    item_col = pick_column(frame, "item", "指标", "项目")
    value_col = pick_column(frame, "value", "数值", "值")
    if item_col is None or value_col is None:
        return {}
    return {
        _text(row, item_col): _plain(row.get(value_col))
        for row in _records(frame)
        if _text(row, item_col)
    }


#: 沪深两市涨跌家数：用指数聚合字段求和，两个交易所都覆盖
EM_BREADTH_SECIDS = "1.000001,0.399001"
EM_BREADTH_FIELDS = "f12,f14,f104,f105,f106"


async def _em_ulist(secids: str, fields: str) -> list[dict[str, Any]]:
    """东财 ulist.np 聚合接口（按 secid 取上涨 / 下跌 / 平盘家数等字段）。"""
    import httpx  # noqa: PLC0415

    errors: list[str] = []
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(EM_PROBE_TIMEOUT, connect=3.0),
        headers={"User-Agent": EM_USER_AGENT},
        trust_env=False,
    ) as client:
        for host in EM_CLIST_HOSTS:
            try:
                response = await client.get(
                    f"https://{host}/api/qt/ulist.np/get",
                    params={"fltt": "2", "invt": "2", "secids": secids, "fields": fields},
                )
                response.raise_for_status()
                payload = response.json().get("data") or {}
                diff = [item for item in (payload.get("diff") or []) if isinstance(item, dict)]
                if diff:
                    return diff
                errors.append(f"{host}: 返回空数据")
            except Exception as exc:  # noqa: BLE001 - 换下一个主机继续试
                errors.append(f"{host}: {type(exc).__name__}: {exc}")
    raise RuntimeError("；".join(errors) or "东财行情聚合接口无数据")


async def _em_market_breadth() -> dict[str, Any]:
    """沪深两市涨跌家数（交易所统计 / 乐咕拿不到时的兜底）。

    沪市 + 深市各取一次「上涨 / 下跌 / 平盘」家数再求和，键名与乐咕口径保持一致，
    调用方（`_build_ashare`、涨跌分布详情页）不用区分来源。
    """
    rows = await _em_ulist(EM_BREADTH_SECIDS, EM_BREADTH_FIELDS)
    up = sum(int(to_float(row.get("f104"))) for row in rows)
    down = sum(int(to_float(row.get("f105"))) for row in rows)
    flat = sum(int(to_float(row.get("f106"))) for row in rows)
    if not (up or down or flat):
        raise RuntimeError("东财两市涨跌家数返回空")
    return {
        "上涨": up,
        "下跌": down,
        "平盘": flat,
        "统计来源": "东方财富-沪深两市涨跌家数",
    }


async def _activity() -> dict[str, Any]:
    """市场活跃度：乐咕口径优先，失败或为空时用东财两市涨跌家数兜底。

    乐咕（legulegu）接口常年不稳定，一旦拿不到，行情中心的
    「上涨 / 下跌 / 平盘家数、上涨占比」就会整片归零 —— 那比向上游说「没取到」更糟。
    """
    try:
        data = await _activity_legu()
        if data:
            return data
    except Exception as exc:  # noqa: BLE001 - 兜底数据源接住
        logger.warning("[A股市场全景] 乐咕市场活跃度取数失败：{}", exc)
    return await _em_market_breadth()


YI = 1e8  # 同花顺资金流字段单位为「亿元」


def _to_yuan(value: Any) -> float:
    """同花顺资金流以亿元为单位，统一换算成元，与东财口径对齐。"""
    return to_float(value) * YI


async def _ths_industry_flow() -> list[dict[str, Any]]:
    """同花顺-行业资金流（东财 push2 不可达时的兜底），结构对齐东财板块资金流。

    字段：行业 / 行业-涨跌幅 / 流入资金 / 流出资金 / 净额（亿元）/ 公司家数 / 领涨股。
    """
    import akshare as ak  # noqa: PLC0415

    frame = await _with_retry(lambda: run_blocking(ak.stock_fund_flow_industry, symbol="即时"))
    items: list[dict[str, Any]] = []
    for row in _records(frame):
        inflow = _to_yuan(_num(row, "流入资金"))
        outflow = _to_yuan(_num(row, "流出资金"))
        net = _to_yuan(_num(row, "净额"))
        total = inflow + outflow
        items.append(
            {
                "name": _text(row, "行业", "name"),
                "change_pct": _num(row, "行业-涨跌幅", "涨跌幅"),
                "main_net": net,
                "main_pct": (net / total * 100) if total else 0.0,
                "super_net": 0.0,
                "leader": _text(row, "领涨股"),
                "inflow": inflow,
                "outflow": outflow,
                "companies": int(_num(row, "公司家数")),
                "source": "同花顺-行业资金流",
            }
        )
    items.sort(key=lambda item: item["main_net"], reverse=True)
    return items


async def _fund_flow_em() -> dict[str, Any]:
    import akshare as ak  # noqa: PLC0415

    frame = await _with_retry(lambda: run_blocking(ak.stock_market_fund_flow))
    rows = _records(frame)
    if not rows:
        return {}
    return {
        **_fund_flow_row(rows[-1]),
        "history": [_fund_flow_row(row) for row in rows[-60:]],
        "source": "东方财富-大盘资金",
    }


def _fund_flow_row(row: dict[str, Any]) -> dict[str, Any]:
    """把东财大盘资金一行（含历史序列）归一成统一字段，便于前端直接渲染。"""
    return {
        "date": _text(row, "日期", "date"),
        "sh_close": _num(row, "上证-收盘价", "上证收盘价"),
        "sh_pct": _num(row, "上证-涨跌幅", "上证涨跌幅"),
        "sz_close": _num(row, "深证-收盘价", "深证收盘价"),
        "sz_pct": _num(row, "深证-涨跌幅", "深证涨跌幅"),
        "main_net": _num(row, "主力净流入-净额", "主力净流入净额"),
        "main_pct": _num(row, "主力净流入-净占比", "主力净流入净占比"),
        "super_net": _num(row, "超大单净流入-净额", "超大单净流入净额"),
        "super_pct": _num(row, "超大单净流入-净占比", "超大单净流入净占比"),
        "big_net": _num(row, "大单净流入-净额", "大单净流入净额"),
        "big_pct": _num(row, "大单净流入-净占比", "大单净流入净占比"),
        "medium_net": _num(row, "中单净流入-净额", "中单净流入净额"),
        "medium_pct": _num(row, "中单净流入-净占比", "中单净流入净占比"),
        "small_net": _num(row, "小单净流入-净额", "小单净流入净额"),
        "small_pct": _num(row, "小单净流入-净占比", "小单净流入净占比"),
    }


async def _fund_flow_fallback() -> dict[str, Any]:
    """东财大盘资金不可达时：用同花顺行业资金净额汇总 + 新浪指数收盘兜底。"""
    items = await _ths_industry_flow()
    if not items:
        raise RuntimeError("同花顺行业资金流为空")

    main_net = sum(float(item["main_net"]) for item in items)
    inflow = sum(float(item.get("inflow") or 0.0) for item in items)
    outflow = sum(float(item.get("outflow") or 0.0) for item in items)
    total = inflow + outflow

    sh_close = sh_pct = sz_close = sz_pct = None
    try:
        by_code = {item["code"]: item for item in _normalize_indices(await _index_frame())}
        if (sh := by_code.get("000001")) is not None:
            sh_close, sh_pct = sh["price"], sh["change_pct"]
        if (sz := by_code.get("399001")) is not None:
            sz_close, sz_pct = sz["price"], sz["change_pct"]
    except Exception:  # noqa: BLE001 指数只是锦上添花，拿不到不影响资金汇总
        pass

    return {
        "date": datetime.now().strftime("%Y-%m-%d"),
        "sh_close": sh_close,
        "sh_pct": sh_pct,
        "sz_close": sz_close,
        "sz_pct": sz_pct,
        "main_net": main_net,
        "main_pct": (main_net / total * 100) if total else 0.0,
        "history": [],
        "source": "同花顺-行业资金汇总",
        "note": "东财大盘资金接口在当前网络不可达，主力净流入为同花顺行业资金净额汇总；超大/大/中/小单明细暂不可用",
    }


async def _fund_flow() -> dict[str, Any]:
    """大盘资金：东方财富优先（含一次重试），失败回落同花顺行业资金汇总。"""
    errors: list[str] = []
    try:
        data = await _fund_flow_em()
        if data:
            return data
        errors.append("em: 空数据")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"em: {type(exc).__name__}: {exc}")
    try:
        return await _fund_flow_fallback()
    except Exception as exc:  # noqa: BLE001
        errors.append(f"ths: {type(exc).__name__}: {exc}")
    raise RuntimeError("；".join(errors))


def _normalize_sector_flow_em(frame: pd.DataFrame) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in _records(frame):
        items.append(
            {
                "name": _text(row, "名称", "name"),
                "change_pct": _num(row, "今日涨跌幅", "涨跌幅"),
                "main_net": _num(row, "今日主力净流入-净额", "主力净流入-净额"),
                "main_pct": _num(row, "今日主力净流入-净占比", "主力净流入-净占比"),
                "super_net": _num(row, "今日超大单净流入-净额", "超大单净流入-净额"),
                "leader": _text(row, "今日主力净流入最大股", "主力净流入最大股"),
                "source": "东方财富-板块资金流",
            }
        )
    items.sort(key=lambda item: item["main_net"], reverse=True)
    return items


async def _sector_flow() -> list[dict[str, Any]]:
    """板块资金流：东方财富优先（含一次重试），再走 clist 镜像，最后回落同花顺行业资金流。"""
    import akshare as ak  # noqa: PLC0415

    errors: list[str] = []
    try:
        frame = await _with_retry(
            lambda: run_blocking(
                ak.stock_sector_fund_flow_rank, indicator="今日", sector_type="行业资金流"
            )
        )
        items = _normalize_sector_flow_em(frame)
        if items:
            return items
        errors.append("em: 空数据")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"em: {type(exc).__name__}: {exc}")

    try:
        items = await _em_sector_flow_mirror()
        if items:
            return items
        errors.append("em-mirror: 空数据")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"em-mirror: {type(exc).__name__}: {exc}")

    try:
        items = await _ths_industry_flow()
        if items:
            return items
        errors.append("ths: 空数据")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"ths: {type(exc).__name__}: {exc}")
    raise RuntimeError("；".join(errors))


async def _em_sector_flow_mirror() -> list[dict[str, Any]]:
    """东财行业板块资金流（clist 直连，push2 被限流时自动换 push2delay 镜像）。

    push2 集群不可达时 akshare 的封装一定失败，而这里换一个同参数的主机就能拿到
    同一份主力净流入数据，比退回同花顺再自己拼结构更省事也更准。
    """
    rows, host = await _em_clist("m:90 t:2 f:!50", EM_FLOW_FIELDS)
    items = [
        {
            "name": str(item.get("f14") or ""),
            "change_pct": to_float(item.get("f3")),
            "main_net": to_float(item.get("f62")),
            "main_pct": to_float(item.get("f184")),
            "super_net": to_float(item.get("f66")),
            "companies": int(to_float(item.get("f104")) + to_float(item.get("f105"))),
            "amount": to_float(item.get("f6")),
            "leader": str(item.get("f207") or ""),
            "source": f"东方财富-板块资金流（{host}）",
        }
        for item in rows
        if item.get("f14")
    ]
    items.sort(key=lambda item: item["main_net"], reverse=True)
    return items


def _normalize_board_em(frame: pd.DataFrame) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for row in _records(frame):
        items.append(
            {
                "name": _text(row, "板块名称", "名称", "name"),
                "code": _text(row, "板块代码", "code"),
                "change_pct": _num(row, "涨跌幅", "change_pct"),
                "amount": _num(row, "总市值", "成交额"),
                "turnover": _num(row, "换手率", "turnover_rate"),
                "up_count": int(_num(row, "上涨家数")),
                "down_count": int(_num(row, "下跌家数")),
                "leader": _text(row, "领涨股票", "领涨股", "leader"),
                "leader_pct": _num(row, "领涨股票-涨跌幅", "领涨股涨跌幅"),
            }
        )
    items.sort(key=lambda item: item["change_pct"], reverse=True)
    return items


def _normalize_board_sina(frame: pd.DataFrame) -> list[dict[str, Any]]:
    """新浪板块兜底：东财 push2 域名不可用时使用。"""
    items: list[dict[str, Any]] = []
    for row in _records(frame):
        total = int(_num(row, "公司家数"))
        leader_pct = _num(row, "个股-涨跌幅")
        items.append(
            {
                "name": _text(row, "板块", "名称"),
                # 新浪板块代码（hangye_ / gn_ 前缀），板块详情页据此拉成分股
                "code": _text(row, "label", "板块代码"),
                "change_pct": _num(row, "涨跌幅"),
                "amount": _num(row, "总成交额", "总成交量"),
                "turnover": 0.0,
                "up_count": 0,
                "down_count": 0,
                "total_count": total,
                "leader": _text(row, "股票名称", "个股-名称", "领涨股"),
                "leader_symbol": "".join(ch for ch in _text(row, "股票代码") if ch.isdigit()),
                "leader_pct": leader_pct,
            }
        )
    items.sort(key=lambda item: item["change_pct"], reverse=True)
    return items


async def _boards(interface: str, fallback_indicator: str) -> list[dict[str, Any]]:
    """板块行情：新浪板块优先（东财 push2 在部分网络不可达），失败再回落东财。"""
    import akshare as ak  # noqa: PLC0415

    errors: list[str] = []
    try:
        frame = await run_blocking(ak.stock_sector_spot, indicator=fallback_indicator)
        items = _normalize_board_sina(frame) if frame is not None else []
        if items:
            return items
        errors.append(f"stock_sector_spot({fallback_indicator}): 空数据")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"stock_sector_spot: {type(exc).__name__}: {exc}")

    try:
        frame = await run_blocking(getattr(ak, interface))
        items = _normalize_board_em(frame) if frame is not None else []
        if items:
            return items
        errors.append(f"{interface}: 空数据")
    except Exception as exc:  # noqa: BLE001
        errors.append(f"{interface}: {type(exc).__name__}: {exc}")
    raise RuntimeError("；".join(errors))


#: A 股全景的缓存键不含分页参数：行情中心（80/40）与情绪面板（20/40）原本各算一份，
#: 等于同样十几秒的取数跑两遍；这里统一成一份再按需切片。
_SNAPSHOT_KEY = "ashare:snapshot"
#: 缓存里保留的榜单项数上限，覆盖所有调用方（api 侧 limit_up_limit <= 300）。
_SNAPSHOT_MAX_ITEMS = 300


def _slice_snapshot(
    payload: dict[str, Any], limit_up_limit: int, sector_limit: int
) -> dict[str, Any]:
    """把整份快照裁成调用方要的条数，count 仍返回真实总数。"""
    limit_up = payload.get("limit_up") or {}
    limit_down = payload.get("limit_down") or {}
    sectors = payload.get("sectors") or {}
    sliced = dict(payload)
    sliced["limit_up"] = {
        "count": limit_up.get("count", 0),
        "items": list(limit_up.get("items") or [])[:limit_up_limit],
    }
    sliced["limit_down"] = {
        "count": limit_down.get("count", 0),
        "items": list(limit_down.get("items") or [])[:limit_up_limit],
    }
    sliced["sectors"] = {
        "flow": list(sectors.get("flow") or [])[:sector_limit],
        "industry": list(sectors.get("industry") or [])[:sector_limit],
        "concept": list(sectors.get("concept") or [])[:sector_limit],
    }
    return sliced


async def snapshot(*, limit_up_limit: int = 60, sector_limit: int = 40) -> dict[str, Any]:
    """并行拉取各区块，返回结构化快照（TTL 缓存 + 过期先返回旧值）。"""

    async def factory() -> dict[str, Any]:
        results = await asyncio.gather(
            _safe("指数行情", _index_frame),
            _safe("涨停板", lambda: _zt_frame("stock_zt_pool_em", "涨停板")),
            _safe("跌停板", lambda: _zt_frame("stock_zt_pool_dtgc_em", "跌停板")),
            _safe("市场活跃度", _activity),
            _safe("大盘资金", _fund_flow),
            _safe("板块资金", _sector_flow),
            _safe("行业板块", lambda: _boards("stock_board_industry_name_em", "行业")),
            _safe("概念板块", lambda: _boards("stock_board_concept_name_em", "概念")),
        )
        (
            (index_frame, index_error),
            (limit_up_items, limit_up_error),
            (limit_down_items, limit_down_error),
            (activity, activity_error),
            (fund_flow, fund_flow_error),
            (industry_flow, industry_flow_error),
            (industry_boards, industry_board_error),
            (concept_boards, concept_board_error),
        ) = results

        indices = _normalize_indices(index_frame) if isinstance(index_frame, pd.DataFrame) else []
        limit_up_items = limit_up_items or []
        limit_down_items = limit_down_items or []

        return {
            "as_of": datetime.now().isoformat(timespec="seconds"),
            "indices": indices,
            "limit_up": {
                "count": len(limit_up_items),
                "items": limit_up_items[:_SNAPSHOT_MAX_ITEMS],
            },
            "limit_down": {
                "count": len(limit_down_items),
                "items": limit_down_items[:_SNAPSHOT_MAX_ITEMS],
            },
            "activity": activity or {},
            "fund_flow": fund_flow or {},
            "sectors": {
                "flow": (industry_flow or [])[:_SNAPSHOT_MAX_ITEMS],
                "industry": (industry_boards or [])[:_SNAPSHOT_MAX_ITEMS],
                "concept": (concept_boards or [])[:_SNAPSHOT_MAX_ITEMS],
            },
            "errors": {
                key: value
                for key, value in {
                    "indices": index_error,
                    "limit_up": limit_up_error,
                    "limit_down": limit_down_error,
                    "activity": activity_error,
                    "fund_flow": fund_flow_error,
                    "sector_flow": industry_flow_error,
                    "industry": industry_board_error,
                    "concept": concept_board_error,
                }.items()
                if value
            },
        }

    async def compute_and_persist() -> dict[str, Any]:
        # 算完顺手落盘：服务重启后首个请求先拿上一份数据，不用等这几秒取数
        payload = await factory()
        persist.save_overview(payload)
        return payload

    payload = await cache.get_or_set(
        _SNAPSHOT_KEY,
        settings.ashare_cache_ttl,
        compute_and_persist,
        stale_ttl=settings.ashare_stale_ttl,
    )
    return _slice_snapshot(payload, limit_up_limit, sector_limit)


# ------------------------------------------------------------------ 详情页数据


def _digits(value: Any) -> str:
    return "".join(ch for ch in str(value or "") if ch.isdigit())


def index_sina_code(code: str) -> str:
    """裸指数代码补齐交易所前缀：000001 -> sh000001 / 399006 -> sz399006 / 899050 -> bj899050。"""
    text = str(code or "").strip().lower()
    if text[:2] in {"sh", "sz", "bj"}:
        return text
    digits = _digits(text)
    if not digits:
        return text
    if digits.startswith(("399", "159", "980")):
        return f"sz{digits}"
    if digits.startswith(("899", "43", "83", "87")):
        return f"bj{digits}"
    return f"sh{digits}"


def _bar_time(value: Any) -> str:
    """K 线时间统一成前端约定的 ``YYYY-MM-DDTHH:MM``。"""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, (int, float)):
        stamp = float(value)
        if stamp > 1e11:  # 毫秒时间戳（腾讯指数接口）
            stamp /= 1000
        if stamp > 1e8:
            return datetime.fromtimestamp(stamp).isoformat(timespec="minutes")
    if isinstance(value, (datetime, pd.Timestamp)):
        return value.isoformat(timespec="minutes")
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d", "%Y%m%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text, fmt).isoformat(timespec="minutes")
        except ValueError:
            continue
    return text


def _normalize_index_bars(frame: pd.DataFrame, limit: int) -> list[dict[str, Any]]:
    time_col = pick_column(frame, "date", "日期", "时间")
    open_col = pick_column(frame, "open", "开盘")
    high_col = pick_column(frame, "high", "最高")
    low_col = pick_column(frame, "low", "最低")
    close_col = pick_column(frame, "close", "收盘")
    volume_col = pick_column(frame, "volume", "成交量")
    amount_col = pick_column(frame, "amount", "成交额")
    if time_col is None or open_col is None or close_col is None:
        return []

    bars: list[dict[str, Any]] = []
    for row in _records(frame):
        close = _num(row, close_col)
        if close <= 0:
            continue
        bars.append(
            {
                "time": _bar_time(row.get(time_col)),
                "open": _num(row, open_col),
                "high": _num(row, high_col) or close,
                "low": _num(row, low_col) or close,
                "close": close,
                "volume": _num(row, volume_col),
                "amount": _num(row, amount_col),
                "open_interest": 0.0,
            }
        )
    bars.sort(key=lambda item: item["time"])
    return bars[-limit:]


def _required_index_bar_date(now: datetime | None = None) -> date:
    moment = now or datetime.now(market_timezone(MarketKey.A_SHARE))
    if moment.tzinfo is not None:
        moment = moment.astimezone(market_timezone(MarketKey.A_SHARE))
    today = moment.date()
    if (
        is_trading_day(MarketKey.A_SHARE, now=moment, day=today)
        and moment.time() >= clock_time(9, 30)
    ):
        return today
    return latest_closed_session(MarketKey.A_SHARE, now=moment) or today


async def _index_quote(code: str) -> dict[str, Any]:
    """指数实时快照：复用全景页的指数行情接口，按代码精确匹配。"""
    frame = await _index_frame()
    target = _digits(code)
    for row in _records(frame):
        raw = _text(row, "代码", "code", "指数代码")
        if _digits(raw) != target:
            continue
        return {
            "code": target,
            "symbol": raw.lower(),
            "name": _text(row, "名称", "name") or KEY_INDICES.get(target, target),
            "price": _num(row, "最新价", "最新报价", "price"),
            "change": _num(row, "涨跌额", "change"),
            "change_pct": _num(row, "涨跌幅", "change_pct"),
            "prev_close": _num(row, "昨收", "昨收价"),
            "open": _num(row, "今开", "开盘"),
            "high": _num(row, "最高", "high"),
            "low": _num(row, "最低", "low"),
            "volume": _num(row, "成交量", "volume"),
            "amount": _num(row, "成交额", "amount"),
        }
    raise RuntimeError(f"指数 {code} 不在实时行情列表中")


async def _index_bars(code: str, limit: int) -> tuple[list[dict[str, Any]], str]:
    """指数日线：新浪优先，失败回落腾讯（腾讯只有 OHLC + 成交额，没有成交量）。"""
    import akshare as ak  # noqa: PLC0415

    errors: list[str] = []
    now = datetime.now(market_timezone(MarketKey.A_SHARE))
    required_date = _required_index_bar_date(now).isoformat()
    start_date = (now - timedelta(days=max(365, limit * 2 + 30))).strftime("%Y%m%d")
    end_date = now.strftime("%Y%m%d")
    best: tuple[list[dict[str, Any]], str] | None = None
    for label, call, source in (
        ("sina", lambda: run_blocking(ak.stock_zh_index_daily, symbol=code), "sina"),
        (
            "tx",
            lambda: run_blocking(
                ak.stock_zh_index_daily_tx,
                symbol=code,
                start_date=start_date,
                end_date=end_date,
            ),
            "tx",
        ),
    ):
        try:
            frame = await _with_retry(call)
            bars = _normalize_index_bars(frame, limit) if isinstance(frame, pd.DataFrame) else []
            if bars:
                source_label = f"akshare:{source}:stock_zh_index_daily"
                if best is None or bars[-1]["time"] > best[0][-1]["time"]:
                    best = (bars, source_label)
                if bars[-1]["time"][:10] >= required_date:
                    return bars, source_label
                errors.append(
                    f"{label}: 最新 {bars[-1]['time'][:10]}，早于 {required_date}"
                )
                continue
            errors.append(f"{label}: 空数据")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {type(exc).__name__}: {exc}")
    if best is not None:
        return best
    raise RuntimeError("；".join(errors) or "指数历史行情不可用")


async def index_detail(code: str, *, limit: int = 500) -> dict[str, Any]:
    """指数详情：实时快照 + 日线历史。"""
    key = cache.make_key("ashare:index", code=index_sina_code(code), limit=limit)
    return await cache.get_or_set(
        key,
        settings.ashare_cache_ttl,
        lambda: _index_detail(code, limit),
        stale_ttl=settings.ashare_stale_ttl,
    )


async def _index_detail(code: str, limit: int) -> dict[str, Any]:
    symbol = index_sina_code(code)
    (quote, quote_error), (bar_payload, bar_error) = await asyncio.gather(
        _safe("指数快照", lambda: _index_quote(code)),
        _safe("指数历史", lambda: _index_bars(symbol, limit)),
    )
    # _index_bars 返回 (bars, source) 二元组，取数失败时为 None
    bars: list[dict[str, Any]] = []
    source = "akshare:sina:stock_zh_index_spot_sina"
    if isinstance(bar_payload, tuple) and bar_payload:
        bars = [item for item in bar_payload[0] if isinstance(item, dict)]
        source = str(bar_payload[1]) or source
    digits = _digits(code)
    quote = quote if isinstance(quote, dict) else None
    return {
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "code": digits,
        "symbol": symbol,
        "name": (quote or {}).get("name") or KEY_INDICES.get(digits, digits),
        "quote": quote,
        "bars": bars,
        "source": source,
        "errors": {
            key: value
            for key, value in {"quote": quote_error, "history": bar_error}.items()
            if value
        },
    }


SECTOR_INDICATORS: dict[str, str] = {
    "hangye": "行业",
    "gn": "概念",
    "gainian": "概念",
    "diyu": "地域",
}

#: 东财板块：指标 -> (板块名称表, 板块成分股接口)；新浪没有同名板块时用它兜底
EM_BOARD_INTERFACES: dict[str, tuple[str, str]] = {
    "行业": ("stock_board_industry_name_em", "stock_board_industry_cons_em"),
    "概念": ("stock_board_concept_name_em", "stock_board_concept_cons_em"),
}

#: 同花顺板块：指标 -> (板块名称表, 板块概况表)；东财 push2 被限流时的主力兜底
THS_BOARD_INTERFACES: dict[str, tuple[str, str | None]] = {
    "行业": ("stock_board_industry_name_ths", "stock_board_industry_summary_ths"),
    "概念": ("stock_board_concept_name_ths", None),
}

#: 同花顺的金额单位是亿元，统一换算成元后再返回
THS_AMOUNT_SCALE = 1e8
#: 东财 push2 被限流时单次请求会挂很久，探测超时就换下一个数据源
EM_PROBE_TIMEOUT = 6.0

#: 东财 clist（板块列表 / 板块成分股）主机：push2 常被限流甚至直接断连，
#: push2delay 是同一套接口、同一份字段的延时镜像，作为首选可显著提高成功率。
EM_CLIST_HOSTS: tuple[str, ...] = ("push2delay.eastmoney.com", "push2.eastmoney.com")
EM_CLIST_UT = "bd1d9ddb04089700cf9c27f6f7426281"
EM_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) quant-platform/0.2"
#: 板块名称表：涨跌幅 / 成交额 / 上涨下跌家数 / 领涨股
EM_BOARD_FIELDS = "f2,f3,f4,f6,f8,f12,f14,f20,f104,f105,f128,f136,f140"
#: 板块成分股：代码 / 名称 / 最新价 / 涨跌额 / 涨跌幅 / 成交量 / 成交额 / 换手率 / 总市值
EM_MEMBER_FIELDS = "f2,f3,f4,f5,f6,f8,f12,f14,f20,f21"
#: 板块资金流：主力净额 / 主力净占比 / 超大单净额 / 领涨股
EM_FLOW_FIELDS = "f3,f6,f12,f14,f62,f66,f69,f104,f105,f184,f207"
EM_CLIST_PAGE_SIZE = 100
EM_CLIST_MAX_PAGES = 8
#: 东财板块列表的 fs 参数（行业 / 概念）
EM_BOARD_FS: dict[str, str] = {
    "行业": "m:90 t:2 f:!50",
    "概念": "m:90 t:3 f:!50",
}

#: 浏览器 UA：同花顺 / 新浪 / 东财数据中心的网页接口都认这个
WEB_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

#: 东财数据中心（datacenter-web）：与被断连的 push2 集群不同域，
#: 板块成分表 RPT_BOARD_CONSTITUENT 在这里可以稳定取到（按板块名或 BK 代码过滤）。
EM_DATACENTER_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
EM_BOARD_MEMBER_REPORT = "RPT_BOARD_CONSTITUENT"
EM_MEMBER_COLUMNS = "BOARD_CODE_BK,BOARD_NAME,BOARD_TYPE_NEW,SECURITY_CODE"
EM_DATACENTER_PAGE_SIZE = 500
EM_DATACENTER_MAX_PAGES = 3
EM_DATACENTER_TIMEOUT = 12.0
#: 成分表只有代码、没有行情：多取一些代码再用新浪行情补价，才能按涨跌幅排前 N
EM_DATACENTER_MEMBER_CAP = 800

#: 同花顺板块成分股：行业走 thshy、概念走 gn；匿名口径最多 5 页（每页 20 条）
THS_MEMBER_ROOT = "http://q.10jqka.com.cn"
THS_MEMBER_PATHS: dict[str, str] = {"行业": "thshy", "概念": "gn"}
THS_MEMBER_PAGE_SIZE = 20
THS_MEMBER_MAX_PAGES = 5
THS_MEMBER_TIMEOUT = 12.0
#: 同花顺对连续翻页会限流（返回登录页），页间留一点间隔 + 空页退避重试
THS_MEMBER_PAGE_DELAY = 0.3
THS_MEMBER_PAGE_RETRY = 3
#: 同花顺 `v` 校验 cookie（由官网 ths.js 现算）的有效期
THS_COOKIE_TTL = 1800.0

#: 新浪批量行情：成分股的现价 / 涨跌幅 / 成交额（东财 push2 不可达时的报价源）
SINA_QUOTE_URL = "https://hq.sinajs.cn/list="
SINA_QUOTE_BATCH = 150
SINA_QUOTE_TIMEOUT = 10.0
SINA_QUOTE_HEADERS = {"User-Agent": WEB_USER_AGENT, "Referer": "https://finance.sina.com.cn/"}


def _sector_indicator(label: str) -> str:
    prefix = str(label or "").split("_")[0].lower()
    return SECTOR_INDICATORS.get(prefix, "行业")


async def _sector_lookup(
    code: str, name: str
) -> tuple[str, str, str, dict[str, Any], str]:
    """定位板块：新浪板块优先，找不到再按名称 / BK 代码查东财。

    返回 (板块代码, 板块名称, 行业或概念, 板块概况行, 数据源 sina|em)。
    行情中心「板块资金流」用的是东财板块名（如「半导体」），新浪行业/概念里没有
    同名板块，必须能落到东财，否则点进去只有一句报错。
    """
    import akshare as ak  # noqa: PLC0415

    label = str(code or "").strip()
    if label.startswith(("hangye_", "gn_", "gainian_", "diyu_")):
        indicator = _sector_indicator(label)
        wanted = str(name or "").strip()
        if wanted:
            return label, wanted, indicator, {}, "sina"
        # 只给了板块代码（直接打开详情链接）：补一个中文名和板块概况
        try:
            frame = await run_blocking(ak.stock_sector_spot, indicator=indicator)
            for row in _records(frame):
                if _text(row, "label", "板块代码") == label:
                    return label, _text(row, "板块", "名称") or label, indicator, row, "sina"
        except Exception as exc:  # noqa: BLE001 - 名称只是锦上添花
            logger.warning("[A股板块] 板块名称回查失败：{}", exc)
        return label, label, indicator, {}, "sina"

    wanted = str(name or "").strip() or label
    errors: list[str] = []
    partial: tuple[str, str, str, dict[str, Any], str] | None = None

    # 1) 东财板块代码（BK####）：与名称表对一次，顺便拿到板块概况
    if label.upper().startswith("BK"):
        for indicator in ("行业", "概念"):
            row = await _em_board_row(indicator, code=label)
            if row:
                return label, _text(row, "板块名称", "名称") or label, indicator, row, "em"

    # 1b) 同花顺板块代码（如 881121）
    if label.isdigit() and wanted == label:
        for indicator in ("行业", "概念"):
            row = await _ths_board_row(indicator, code=label)
            if row:
                return _text(row, "板块代码") or label, _text(row, "板块名称") or label, indicator, row, "ths"

    # 2) 新浪板块名：行情中心的行业 / 概念页签走这条
    for indicator in ("行业", "概念"):
        try:
            frame = await run_blocking(ak.stock_sector_spot, indicator=indicator)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"新浪{indicator}板块列表: {type(exc).__name__}: {exc}")
            continue
        for row in _records(frame):
            board = _text(row, "板块", "名称")
            row_label = _text(row, "label", "板块代码")
            if not row_label:
                continue
            if wanted and board == wanted:
                return row_label, board, indicator, row, "sina"
            if not wanted and row_label == label:
                return row_label, board, indicator, row, "sina"
            # 行业口径不同（新浪用国标行业名，同花顺用俗称），补一次包含匹配兜底
            if wanted and partial is None and (wanted in board or board in wanted):
                partial = (row_label, board, indicator, row, "sina")

    # 3) 同花顺板块名：行情中心「板块资金流」（同花顺口径）点进来的就是这类名字。
    #    放在东财前面：东财 push2 被限流时单次请求要挂十几秒。
    if wanted:
        for indicator in ("行业", "概念"):
            row = await _ths_board_row(indicator, name=wanted)
            if row:
                board = _text(row, "板块名称") or wanted
                return _text(row, "板块代码") or label, board, indicator, row, "ths"

    # 4) 东财板块名：兜住同花顺也没有、但东财有的板块
    if wanted:
        for indicator in ("行业", "概念"):
            row = await _em_board_row(indicator, name=wanted)
            if row:
                board = _text(row, "板块名称", "名称") or wanted
                return _text(row, "板块代码") or label, board, indicator, row, "em"

    # 5) 东财数据中心：push2 被断连时上面的东财名称表全军覆没，
    #    但成分表本身还能按板块名查到 BK 代码（顺带给出行业 / 概念口径）。
    if wanted:
        try:
            bk_code, hinted = await _em_datacenter_board_lookup(wanted)
        except Exception as exc:  # noqa: BLE001
            bk_code, hinted = "", ""
            errors.append(f"东财数据中心板块查询: {type(exc).__name__}: {exc}")
        if bk_code:
            return bk_code, wanted, hinted or "概念", {}, "em"

    if partial is not None:
        return partial
    if errors:
        raise RuntimeError("；".join(errors))
    raise RuntimeError(f"未找到板块「{wanted}」（新浪、东财、同花顺的行业/概念里都没有同名板块）")


async def _em_board_row(indicator: str, *, code: str = "", name: str = "") -> dict[str, Any]:
    """在东财行业 / 概念板块名称表里按板块代码或名称定位一行（顺带当板块概况）。"""
    import akshare as ak  # noqa: PLC0415

    interface = EM_BOARD_INTERFACES.get(indicator)
    if not interface:
        return {}
    # 先走 clist 镜像：结果带进程内缓存，命中后是纯内存查表；
    # akshare 封装把主机写死在 push2 集群上，被限流时要挂满 EM_PROBE_TIMEOUT 才失败。
    frame: pd.DataFrame | None = None
    try:
        frame = await _em_board_frame(indicator)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[A股板块] 东财{}板块列表（镜像）获取失败：{}", indicator, exc)
    if frame is None or frame.empty:
        try:
            frame = await asyncio.wait_for(run_blocking(getattr(ak, interface[0])), EM_PROBE_TIMEOUT)
        except Exception as exc:  # noqa: BLE001 - 东财不可达时交给上层决定降级
            logger.warning("[A股板块] 东财{}板块列表获取失败：{}", indicator, exc)
        if frame is None or frame.empty:
            return {}
    for row in _records(frame):
        board = _text(row, "板块名称", "名称")
        board_code = _text(row, "板块代码")
        if code and board_code.upper() == code.upper():
            return row
        if name and board and board == name:
            return row
    return {}


async def _ths_board_row(indicator: str, *, code: str = "", name: str = "") -> dict[str, Any]:
    """同花顺板块：名称表定位 + 行业概况 + 资金流净额（东财 push2 被限流时的主要数据源）。

    返回的表头与新浪 / 东财板块行保持同一套中文列名，方便 `_sector_detail` 统一取值。
    """
    import akshare as ak  # noqa: PLC0415

    interface = THS_BOARD_INTERFACES.get(indicator)
    if not interface:
        return {}
    try:
        frame = await run_blocking(getattr(ak, interface[0]))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[A股板块] 同花顺{}板块列表获取失败：{}", indicator, exc)
        return {}

    board = ""
    board_code = ""
    for row in _records(frame):
        row_name = _text(row, "name", "名称", "板块名称")
        row_code = _text(row, "code", "代码", "板块代码")
        if (code and row_code == code) or (name and row_name == name):
            board, board_code = row_name, row_code
            break
    if not board:
        return {}

    item: dict[str, Any] = {"板块名称": board, "板块代码": board_code}
    if interface[1]:
        try:
            summary = await run_blocking(getattr(ak, interface[1]))
            for row in _records(summary):
                if _text(row, "板块", "名称") != board:
                    continue
                item.update(
                    {
                        "涨跌幅": _num(row, "涨跌幅"),
                        # 同花顺行业概况的成交额单位是亿元
                        "总成交额": _num(row, "总成交额") * THS_AMOUNT_SCALE,
                        "总成交量": _num(row, "总成交量"),
                        "上涨家数": _num(row, "上涨家数"),
                        "下跌家数": _num(row, "下跌家数"),
                        # 与新浪 / 东财板块行的列名对齐，便于 _sector_detail 统一取值
                        "领涨股": _text(row, "领涨股", "领涨股票"),
                        "领涨股票": _text(row, "领涨股", "领涨股票"),
                        "个股-涨跌幅": _num(row, "领涨股-涨跌幅"),
                        "领涨股票-涨跌幅": _num(row, "领涨股-涨跌幅"),
                        "公司家数": _num(row, "上涨家数") + _num(row, "下跌家数"),
                    }
                )
                break
        except Exception as exc:  # noqa: BLE001 - 概况只是锦上添花
            logger.warning("[A股板块] 同花顺板块概况获取失败：{}", exc)
    if indicator == "行业":
        try:
            flow = await run_blocking(ak.stock_fund_flow_industry, symbol="即时")
            for row in _records(flow):
                if _text(row, "行业", "名称") != board:
                    continue
                item["主力净额"] = _num(row, "净额") * THS_AMOUNT_SCALE
                break
        except Exception as exc:  # noqa: BLE001
            logger.warning("[A股板块] 同花顺行业资金流获取失败：{}", exc)
    return item


async def _em_clist(fs: str, fields: str) -> tuple[list[dict[str, Any]], str]:
    """东财 clist 接口（板块列表 / 板块成分股），返回 ``(原始行, 实际命中主机)``。

    直接走 HTTP 而不是 akshare 封装：akshare 把主机写死在``*.push2.eastmoney.com``，
    而本机 / 部分机房访问该集群会被直接断连（RemoteDisconnected），换成同参数的
    ``push2delay`` 镜像就能正常返回。逐主机重试，谁先成功用谁。
    """
    import httpx  # noqa: PLC0415

    errors: list[str] = []
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(EM_PROBE_TIMEOUT, connect=3.0),
        headers={"User-Agent": EM_USER_AGENT},
        trust_env=False,
    ) as client:
        for host in EM_CLIST_HOSTS:
            rows: list[dict[str, Any]] = []
            try:
                for page in range(1, EM_CLIST_MAX_PAGES + 1):
                    response = await client.get(
                        f"https://{host}/api/qt/clist/get",
                        params={
                            "pn": str(page),
                            "pz": str(EM_CLIST_PAGE_SIZE),
                            "po": "1",
                            "np": "1",
                            "ut": EM_CLIST_UT,
                            "fltt": "2",
                            "invt": "2",
                            "fid": "f3",
                            "fs": fs,
                            "fields": fields,
                        },
                    )
                    response.raise_for_status()
                    payload = response.json().get("data") or {}
                    diff = [item for item in (payload.get("diff") or []) if isinstance(item, dict)]
                    rows.extend(diff)
                    if not diff or len(rows) >= to_float(payload.get("total")):
                        break
            except Exception as exc:  # noqa: BLE001 - 换下一个主机继续试
                errors.append(f"{host}: {type(exc).__name__}: {exc}")
                continue
            if rows:
                return rows, host
            errors.append(f"{host}: 返回空数据")
    raise RuntimeError("；".join(errors) or "东财板块接口无数据")


def _em_board_rows_to_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """把 clist 板块行整理成 akshare 名称表的中文列名，复用同一套取值逻辑。"""
    return pd.DataFrame(
        [
            {
                "板块代码": str(item.get("f12") or ""),
                "板块名称": str(item.get("f14") or ""),
                "最新价": item.get("f2"),
                "涨跌幅": item.get("f3"),
                "涨跌额": item.get("f4"),
                "总成交额": item.get("f6"),
                "换手率": item.get("f8"),
                "总市值": item.get("f20"),
                "上涨家数": item.get("f104"),
                "下跌家数": item.get("f105"),
                "公司家数": to_float(item.get("f104")) + to_float(item.get("f105")),
                # 与新浪 / 同花顺板块行的列名对齐，便于 _sector_detail 统一取值
                "领涨股": item.get("f128"),
                "领涨股票": item.get("f128"),
                "股票代码": item.get("f140"),
                "个股-涨跌幅": item.get("f136"),
                "领涨股票-涨跌幅": item.get("f136"),
            }
            for item in rows
        ]
    )


async def _em_board_frame(indicator: str) -> pd.DataFrame:
    """东财行业 / 概念板块名称表（走 clist 镜像 + 进程内缓存）。"""
    fs = EM_BOARD_FS.get(indicator)
    if not fs:
        return pd.DataFrame()

    async def factory() -> pd.DataFrame:
        rows, host = await _em_clist(fs, EM_BOARD_FIELDS)
        logger.info("[A股板块] 东财{}板块列表命中 {}（{} 个板块）", indicator, host, len(rows))
        return _em_board_rows_to_frame(rows)

    return await cache.get_or_set(
        cache.make_key("ashare:em:boards", indicator=indicator),
        settings.ashare_cache_ttl,
        factory,
        stale_ttl=settings.ashare_stale_ttl,
    )


async def _em_board_code(indicator: str, board: str) -> str:
    """板块名称 → 东财 BK 代码（先按给定口径，再兜一遍行业 / 概念）。"""
    if not board:
        return ""
    seen: set[str] = set()
    for candidate in (indicator, "行业", "概念"):
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        row = await _em_board_row(candidate, name=board)
        code = _text(row, "板块代码").upper()
        if code.startswith("BK"):
            return code
    return ""


def _em_member_rows_to_frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """把 clist 成分股行整理成东财板块成分接口的中文列名。"""
    return pd.DataFrame(
        [
            {
                "代码": str(item.get("f12") or ""),
                "名称": str(item.get("f14") or ""),
                "最新价": item.get("f2"),
                "涨跌幅": item.get("f3"),
                "涨跌额": item.get("f4"),
                "成交量": item.get("f5"),
                "成交额": item.get("f6"),
                "换手率": item.get("f8"),
                "总市值": item.get("f20"),
                "流通市值": item.get("f21"),
            }
            for item in rows
        ]
    )


def _normalize_sector_members(frame: pd.DataFrame, limit: int) -> list[dict[str, Any]]:
    """新浪板块成分股：symbol / trade / changepercent / volume / amount / turnoverratio。"""
    symbol_col = pick_column(frame, "symbol", "code", "代码")
    name_col = pick_column(frame, "name", "名称", "股票名称")
    price_col = pick_column(frame, "trade", "最新价", "当前价")
    change_col = pick_column(frame, "pricechange", "涨跌额")
    pct_col = pick_column(frame, "changepercent", "涨跌幅")
    volume_col = pick_column(frame, "volume", "成交量")
    amount_col = pick_column(frame, "amount", "成交额")
    turnover_col = pick_column(frame, "turnoverratio", "换手率")
    cap_col = pick_column(frame, "mktcap", "总市值")

    items: list[dict[str, Any]] = []
    for row in _records(frame):
        symbol = _digits(_text(row, symbol_col))
        if not symbol:
            continue
        items.append(
            {
                "symbol": symbol,
                "name": _text(row, name_col),
                "price": _num(row, price_col),
                "change": _num(row, change_col),
                "change_pct": _num(row, pct_col),
                "volume": _num(row, volume_col),
                "amount": _num(row, amount_col),
                "turnover_rate": _num(row, turnover_col),
                "market_cap": _num(row, cap_col) * 1e4 if cap_col else 0.0,
            }
        )
    items.sort(key=lambda item: item["change_pct"], reverse=True)
    return items[:limit]


def _normalize_em_sector_members(frame: pd.DataFrame, limit: int) -> list[dict[str, Any]]:
    """东财板块成分股：代码 / 名称 / 最新价 / 涨跌幅 / 成交额 / 换手率。"""
    symbol_col = pick_column(frame, "代码", "symbol", "code")
    name_col = pick_column(frame, "名称", "name", "股票名称")
    price_col = pick_column(frame, "最新价", "trade", "当前价")
    change_col = pick_column(frame, "涨跌额", "pricechange")
    pct_col = pick_column(frame, "涨跌幅", "changepercent")
    volume_col = pick_column(frame, "成交量", "volume")
    amount_col = pick_column(frame, "成交额", "amount")
    turnover_col = pick_column(frame, "换手率", "turnoverratio")
    cap_col = pick_column(frame, "总市值", "mktcap")

    items: list[dict[str, Any]] = []
    for row in _records(frame):
        symbol = _digits(_text(row, symbol_col))
        if not symbol:
            continue
        items.append(
            {
                "symbol": symbol,
                "name": _text(row, name_col),
                "price": _num(row, price_col),
                "change": _num(row, change_col),
                "change_pct": _num(row, pct_col),
                "volume": _num(row, volume_col),
                "amount": _num(row, amount_col),
                "turnover_rate": _num(row, turnover_col),
                "market_cap": _num(row, cap_col),
            }
        )
    items.sort(key=lambda item: item["change_pct"], reverse=True)
    return items[:limit]


def _cn_amount(text: Any) -> float:
    """把「4.16亿」「1200万」这类带中文单位的金额还原成元。"""
    value = str(text or "").strip().replace(",", "").replace("&nbsp;", "")
    if not value:
        return 0.0
    scale = 1.0
    if value.endswith("亿"):
        scale, value = YI, value[:-1]
    elif value.endswith("万"):
        scale, value = 1e4, value[:-1]
    return to_float(value) * scale


_THS_ROW_RE = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_THS_CELL_RE = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_THS_TAG_RE = re.compile(r"<[^>]+>")
_THS_PAGE_RE = re.compile(r'page_info"[^>]*>\s*\d+\s*/\s*(\d+)')
#: 同花顺成分股表格列序：序号 / 代码 / 名称 / 现价 / 涨跌幅 / 涨跌 / 涨速 / 换手 / 量比 / 振幅 / 成交额
_THS_COL = {"symbol": 1, "name": 2, "price": 3, "change_pct": 4, "change": 5, "turnover": 7, "amount": 10, "cap": 12}

_SINA_LINE_RE = re.compile(r'var hq_str_([a-z]{2}\d{6})="([^"]*)"')

#: 同花顺 `v` cookie 的进程内缓存（现算一次能用一阵子，避免每次取数都跑一次 JS）
_ths_cookie_state: dict[str, Any] = {"value": "", "stamp": 0.0}


def _ths_rows(html: str) -> list[dict[str, Any]]:
    """解析同花顺板块成分股表格（页面结构与 ajax 分页片段一致）。"""
    items: list[dict[str, Any]] = []
    for raw in _THS_ROW_RE.findall(html or ""):
        if "<th" in raw:
            continue
        cells = [
            _THS_TAG_RE.sub("", cell).replace("&nbsp;", "").strip()
            for cell in _THS_CELL_RE.findall(raw)
        ]
        if len(cells) <= _THS_COL["amount"]:
            continue
        symbol = _digits(cells[_THS_COL["symbol"]])
        if not symbol:
            continue
        items.append(
            {
                "symbol": symbol,
                "name": cells[_THS_COL["name"]],
                "price": to_float(cells[_THS_COL["price"]]),
                "change": to_float(cells[_THS_COL["change"]]),
                "change_pct": to_float(cells[_THS_COL["change_pct"]]),
                "volume": 0.0,
                "amount": _cn_amount(cells[_THS_COL["amount"]]),
                "turnover_rate": to_float(cells[_THS_COL["turnover"]]),
                "market_cap": _cn_amount(cells[_THS_COL["cap"]]),
            }
        )
    return items


def _ths_cookie_sync() -> str:
    """同花顺网页接口要 `v` 校验 cookie，用官网 ths.js 现算（akshare 也是这么做的）。"""
    import py_mini_racer  # noqa: PLC0415
    from akshare.stock_feature.stock_board_industry_ths import (  # noqa: PLC0415
        _get_file_content_ths,
    )

    engine = py_mini_racer.MiniRacer()
    engine.eval(_get_file_content_ths("ths.js"))
    return str(engine.call("v"))


async def _ths_cookie() -> str:
    value = str(_ths_cookie_state.get("value") or "")
    if value and time.time() - float(_ths_cookie_state.get("stamp") or 0.0) < THS_COOKIE_TTL:
        return value
    value = await run_blocking(_ths_cookie_sync)
    _ths_cookie_state.update({"value": value, "stamp": time.time()})
    return value


async def _ths_board_members(
    code: str, indicator: str, *, limit: int
) -> tuple[list[dict[str, Any]], bool]:
    """同花顺行业 / 概念成分股（详情页 + ajax 分页），自带现价与涨跌幅。

    匿名口径最多只能翻到第 5 页（100 条），更深的页会跳登录，所以拿满即止。
    返回 ``(成分股, 是否被匿名上限截断)``，被截断时调用方再用东财成分表补齐。
    """
    import httpx  # noqa: PLC0415

    path = THS_MEMBER_PATHS.get(indicator, "thshy")
    headers = {"User-Agent": WEB_USER_AGENT, "Cookie": f"v={await _ths_cookie()}"}
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(THS_MEMBER_TIMEOUT, connect=4.0), headers=headers, trust_env=False
    ) as client:
        response = await client.get(f"{THS_MEMBER_ROOT}/{path}/detail/code/{code}/")
        response.raise_for_status()
        items = _ths_rows(response.text)
        matched = _THS_PAGE_RE.search(response.text)
        total_pages = int(matched.group(1)) if matched else 1
        last = min(total_pages, THS_MEMBER_MAX_PAGES)
        fetched = 1
        # 顺序翻页：同花顺对并发请求会直接跳登录页，并行反而只能拿到前一两页
        if items and last > 1 and len(items) < limit:
            for page in range(2, last + 1):
                page_rows: list[dict[str, Any]] = []
                for attempt in range(THS_MEMBER_PAGE_RETRY):
                    page_response = await client.get(
                        f"{THS_MEMBER_ROOT}/{path}/detail/code/{code}"
                        f"/order/desc/page/{page}/ajax/1/"
                    )
                    page_rows = _ths_rows(page_response.text)
                    if page_rows:
                        break
                    await asyncio.sleep(THS_MEMBER_PAGE_DELAY * 2 * (attempt + 1))
                if not page_rows:
                    break
                items.extend(page_rows)
                fetched = page
                if len(items) >= limit:
                    break
                await asyncio.sleep(THS_MEMBER_PAGE_DELAY)

    unique: dict[str, dict[str, Any]] = {}
    for item in items:
        unique.setdefault(item["symbol"], item)
    ordered = sorted(unique.values(), key=lambda item: item["change_pct"], reverse=True)
    # 还有没翻到的页 = 被匿名上限挡住，调用方据此决定要不要用东财成分表补
    return ordered[:limit], total_pages > fetched


async def _em_datacenter_rows(
    *,
    filter_expr: str,
    limit: int,
    columns: str = EM_MEMBER_COLUMNS,
    page_size: int = EM_DATACENTER_PAGE_SIZE,
) -> list[dict[str, Any]]:
    """东财数据中心通用取数：与被断连的 push2 集群不同域，板块成分表走这里。"""
    import httpx  # noqa: PLC0415

    rows: list[dict[str, Any]] = []
    headers = {"User-Agent": WEB_USER_AGENT, "Referer": "https://data.eastmoney.com/"}
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(EM_DATACENTER_TIMEOUT, connect=4.0), headers=headers, trust_env=False
    ) as client:
        for page in range(1, EM_DATACENTER_MAX_PAGES + 1):
            response = await client.get(
                EM_DATACENTER_URL,
                params={
                    "reportName": EM_BOARD_MEMBER_REPORT,
                    "columns": columns,
                    "filter": filter_expr,
                    "pageNumber": str(page),
                    "pageSize": str(page_size),
                    "sortColumns": "SECURITY_CODE",
                    "sortTypes": "1",
                    "source": "WEB",
                    "client": "WEB",
                },
            )
            response.raise_for_status()
            payload = response.json()
            if not payload.get("success"):
                message = str(payload.get("message") or "")
                if "为空" in message:  # 条件没命中：当空结果而不是故障
                    break
                raise RuntimeError(message or "东财数据中心取数失败")
            result = payload.get("result") or {}
            batch = [row for row in (result.get("data") or []) if isinstance(row, dict)]
            rows.extend(batch)
            if len(batch) < page_size or len(rows) >= to_float(result.get("count")):
                break
    return rows[:limit]


def _em_board_indicator(board_type: Any) -> str:
    """东财板块类型：2 = 行业，3 = 概念，4 = 其他特色板块（「昨日涨停」这类）。"""
    return "行业" if str(board_type or "").strip() == "2" else "概念"


async def _em_datacenter_board_lookup(board: str) -> tuple[str, str]:
    """按板块名在数据中心成分表里回查 BK 代码与口径。

    push2 集群不可达时，「昨日涨停」这类只在东财有的板块就靠它定位，
    概况留空、由成分股现算。
    """
    rows = await _em_datacenter_rows(
        filter_expr=f'(BOARD_NAME="{board}")',
        limit=1,
        columns="BOARD_CODE_BK,BOARD_NAME,BOARD_TYPE_NEW",
        page_size=1,
    )
    for row in rows:
        bk_code = str(row.get("BOARD_CODE_BK") or "").strip()
        if bk_code:
            return bk_code, _em_board_indicator(row.get("BOARD_TYPE_NEW"))
    return "", ""


async def _em_board_member_codes(
    *, bk_code: str = "", board: str = "", limit: int
) -> tuple[str, list[str]]:
    """东财板块成分表：返回 (BK 代码, 成分股代码列表)，按板块名或 BK 代码过滤。"""
    if bk_code:
        filter_expr = f'(BOARD_CODE_BK="{bk_code}")'
    elif board:
        filter_expr = f'(BOARD_NAME="{board}")'
    else:
        return "", []
    rows = await _em_datacenter_rows(filter_expr=filter_expr, limit=limit)
    codes: list[str] = []
    seen: set[str] = set()
    found_bk = bk_code
    for row in rows:
        found_bk = found_bk or str(row.get("BOARD_CODE_BK") or "")
        symbol = _digits(row.get("SECURITY_CODE"))
        if symbol and symbol not in seen:
            seen.add(symbol)
            codes.append(symbol)
    return found_bk, codes


def _sina_code(symbol: str) -> str:
    """A 股代码 -> 新浪行情代码（sh / sz / bj 前缀）。"""
    code = str(symbol).strip()
    if code.startswith(("6", "9")):
        return f"sh{code}"
    if code.startswith(("4", "8")):
        return f"bj{code}"
    return f"sz{code}"


async def _sina_quote_map(symbols: Sequence[str]) -> dict[str, dict[str, float | str]]:
    """新浪批量行情：现价 / 涨跌额 / 涨跌幅 / 成交量 / 成交额（一次 150 只）。"""
    import httpx  # noqa: PLC0415

    wanted = [str(item).strip() for item in symbols if str(item).strip()]
    quotes: dict[str, dict[str, float | str]] = {}
    if not wanted:
        return quotes
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(SINA_QUOTE_TIMEOUT, connect=4.0),
        headers=SINA_QUOTE_HEADERS,
        trust_env=False,
    ) as client:
        for start in range(0, len(wanted), SINA_QUOTE_BATCH):
            batch = wanted[start : start + SINA_QUOTE_BATCH]
            response = await client.get(SINA_QUOTE_URL + ",".join(_sina_code(item) for item in batch))
            response.raise_for_status()
            response.encoding = "gbk"
            for line in (response.text or "").splitlines():
                matched = _SINA_LINE_RE.search(line)
                if not matched or not matched.group(2):
                    continue
                fields = matched.group(2).split(",")
                if len(fields) < 10:
                    continue
                price = to_float(fields[3])
                prev = to_float(fields[2])
                change = price - prev if prev else 0.0
                quotes[_digits(matched.group(1))] = {
                    "name": fields[0].strip(),
                    "price": price,
                    "change": round(change, 4),
                    "change_pct": round(change / prev * 100, 4) if prev else 0.0,
                    "volume": to_float(fields[8]),
                    "amount": to_float(fields[9]),
                }
    return quotes


def _local_symbol_names(symbols: Sequence[str]) -> dict[str, str]:
    """成分表只有代码没有名称：先从本地标的缓存补名字。"""
    try:
        from app.services.market.symbols import symbol_cache  # noqa: PLC0415

        frame = symbol_cache.load()
    except Exception as exc:  # noqa: BLE001 - 名称只是锦上添花
        logger.warning("[A股板块] 本地标的名读取失败：{}", exc)
        return {}
    if frame is None or frame.empty:
        return {}
    wanted = {str(item).strip() for item in symbols}
    subset = frame[(frame["market"] == "a_share") & (frame["symbol"].isin(wanted))]
    return {str(row["symbol"]): str(row["name"]) for _, row in subset.iterrows()}


async def _em_datacenter_members(
    *, limit: int, board: str = "", bk_code: str = "", skip: set[str] | None = None
) -> tuple[list[dict[str, Any]], str]:
    """东财板块成分表（按板块名或 BK 代码）+ 新浪行情，返回 (成分股, BK 代码)。

    成分表本身只有代码，现价 / 涨跌幅 / 成交额要用新浪批量行情补，
    因此这里按 ``EM_DATACENTER_MEMBER_CAP`` 多取一批代码再排序取前 limit。
    """
    if limit <= 0 or (not board and not bk_code):
        return [], ""
    fetch_cap = min(EM_DATACENTER_MEMBER_CAP, max(limit * 2, 200))
    found_bk, codes = await _em_board_member_codes(bk_code=bk_code, board=board, limit=fetch_cap)
    already = skip or set()
    wanted = [code for code in codes if code not in already][:fetch_cap]
    if not wanted:
        return [], found_bk
    quote_map, _quote_error = await _safe("新浪批量行情", lambda: _sina_quote_map(wanted))
    quote_map = quote_map or {}
    local_names = _local_symbol_names(wanted)
    items: list[dict[str, Any]] = []
    for code in wanted:
        quote = quote_map.get(code) or {}
        items.append(
            {
                "symbol": code,
                "name": str(quote.get("name") or local_names.get(code) or ""),
                "price": to_float(quote.get("price")),
                "change": to_float(quote.get("change")),
                "change_pct": to_float(quote.get("change_pct")),
                "volume": to_float(quote.get("volume")),
                "amount": to_float(quote.get("amount")),
                "turnover_rate": 0.0,
                "market_cap": 0.0,
            }
        )
    items.sort(key=lambda item: item["change_pct"], reverse=True)
    return items[:limit], found_bk


async def _sector_members(
    kind: str, label: str, board: str, indicator: str, limit: int
) -> tuple[list[dict[str, Any]], str, str]:
    """按板块来源取成分股，逐级降级，最后把「试过什么、为什么没拿到」原样带回去。

    顺序：新浪口径板块查新浪 → 同花顺板块页（自带行情，匿名最多 100 条）→
    东财数据中心成分表 + 新浪行情补齐 → 东财 clist 镜像（push2 / push2delay，
    本机常被直接断连）→ akshare 东财封装 → 说明性文案。
    """
    import akshare as ak  # noqa: PLC0415

    notes: list[str] = []

    # 0) 新浪口径（hangye_ / gn_ 等）：新浪自己的成分股接口最快、口径也一致
    if str(label).startswith(("hangye_", "gn_", "gainian_", "diyu_")):
        try:
            frame = await _with_retry(lambda: run_blocking(ak.stock_sector_detail, sector=label))
            items = _normalize_sector_members(frame, limit) if isinstance(frame, pd.DataFrame) else []
            if items:
                return items, "akshare:sina:stock_sector_detail", ""
            notes.append(f"新浪板块 {label} 成分股为空")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"新浪板块成分股失败：{type(exc).__name__}: {exc}")

    # 1) 同花顺口径：行情中心「板块资金流」点进来的行业 / 概念板块
    items: list[dict[str, Any]] = []
    sources: list[str] = []
    if kind == "ths" and str(label).isdigit():
        capped = False
        try:
            items, capped = await _ths_board_members(str(label), indicator, limit=limit)
            if items:
                sources.append(f"ths:{label}")
            else:
                notes.append(f"同花顺板块 {label} 成分股页为空")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"同花顺板块成分股失败：{type(exc).__name__}: {exc}")
        # 同花顺板块自身的口径是最一致的，只有被匿名上限截断（或整页没取到）时
        # 才用东财成分表补，避免两个口径的成分股混在同一份列表里对不上家数。
        if (capped and len(items) < limit) or not items:
            try:
                extra, _bk = await _em_datacenter_members(
                    board=board or str(label),
                    limit=limit - len(items),
                    skip={item["symbol"] for item in items},
                )
                if extra:
                    items.extend(extra)
                    sources.append("eastmoney:datacenter")
            except Exception as exc:  # noqa: BLE001
                notes.append(f"东财数据中心成分股失败：{type(exc).__name__}: {exc}")
        if items:
            items.sort(key=lambda item: item["change_pct"], reverse=True)
            if capped and len(items) < limit and len(sources) == 1:
                notes.append(
                    f"同花顺板块成分股本次只取到 {len(items)} 只"
                    f"（匿名口径每页 {THS_MEMBER_PAGE_SIZE} 条、上限 {THS_MEMBER_MAX_PAGES} 页，"
                    "翻页过多会被要求登录），且东财成分表里没有同名板块，列表可能不完整"
                )
            return items[:limit], "＋".join(sources), "；".join(notes)

    # 2) 东财口径板块（BK####）：数据中心成分表最稳，clist 镜像作为兜底
    em_code = str(label).upper() if str(label).upper().startswith("BK") else ""
    if em_code and not items:
        try:
            items, found_bk = await _em_datacenter_members(bk_code=em_code, limit=limit)
            if items:
                return items, f"eastmoney:datacenter:{found_bk or em_code}", ""
            notes.append(f"东财数据中心板块 {em_code} 成分股为空")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"东财数据中心成分股失败：{type(exc).__name__}: {exc}")
    if not em_code and board and not items:
        try:
            em_code = await _em_board_code(indicator, board)
        except Exception as exc:  # noqa: BLE001
            notes.append(f"东财板块代码回查失败：{type(exc).__name__}: {exc}")

    # 3) 东财 clist 镜像
    if em_code:
        try:
            rows, host = await _em_clist(f"b:{em_code} f:!50", EM_MEMBER_FIELDS)
            items = _normalize_em_sector_members(_em_member_rows_to_frame(rows), limit)
            if items:
                return items, f"eastmoney:{host}:{em_code}", ""
            notes.append(f"东财板块 {em_code} 成分股为空")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"东财板块成分股失败：{type(exc).__name__}: {exc}")

    # 4) akshare 的东财封装（主机健康时的常规路径）
    interface = EM_BOARD_INTERFACES.get(indicator)
    if interface:
        try:
            frame = await _with_retry(
                lambda: run_blocking(getattr(ak, interface[1]), symbol=board or label)
            )
            items = (
                _normalize_em_sector_members(frame, limit) if isinstance(frame, pd.DataFrame) else []
            )
            if items:
                return items, f"akshare:em:{interface[1]}", ""
            notes.append(f"{interface[1]} 返回空数据")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"{interface[1]} 失败：{type(exc).__name__}: {exc}")

    # 5) 全链路都没拿到：把原因写清楚，前端据此提示而不是只留一句「未获取到」
    ths_interface = THS_BOARD_INTERFACES.get(indicator) if kind == "ths" else None
    source = f"akshare:ths:{ths_interface[0]}" if ths_interface else f"akshare:{kind}"
    return [], source, "；".join(notes) or "成分股接口返回空数据"


async def sector_detail(code: str = "", name: str = "", *, limit: int = 200) -> dict[str, Any]:
    """板块详情：板块概况 + 成分股（按涨跌幅排序，可直接下钻到个股）。"""
    key = cache.make_key("ashare:sector", code=code, name=name, limit=limit)
    return await cache.get_or_set(
        key,
        settings.ashare_cache_ttl,
        lambda: _sector_detail(code, name, limit),
        stale_ttl=settings.ashare_stale_ttl,
    )


async def _sector_detail(code: str, name: str, limit: int) -> dict[str, Any]:
    errors: dict[str, str] = {}
    label = str(code or "").strip()
    board = str(name or "").strip() or label
    indicator = _sector_indicator(label) if label else "行业"
    summary: dict[str, Any] = {}
    kind = "sina"
    try:
        label, board, indicator, summary, kind = await _sector_lookup(code, name)
    except Exception as exc:  # noqa: BLE001
        errors["board"] = f"{type(exc).__name__}: {exc}"

    members: list[dict[str, Any]] = []
    source = "akshare:sina:stock_sector_spot"
    if label:
        try:
            members, source, note = await _sector_members(kind, label, board, indicator, limit)
            if note:
                errors["members"] = note
            elif not members:
                errors["members"] = "成分股接口返回空数据"
        except Exception as exc:  # noqa: BLE001
            errors["members"] = f"{type(exc).__name__}: {exc}"

    # 板块概况里的涨跌家数 / 成交额是整块板块的口径；成分股列表可能被 limit 截断，
    # 所以能用概况就用概况，只有概况缺失时才退回按成分股现算。
    up_count = int(_num(summary, "上涨家数"))
    down_count = int(_num(summary, "下跌家数"))
    if not up_count and not down_count:
        up_count = sum(1 for item in members if item["change_pct"] > 0)
        down_count = sum(1 for item in members if item["change_pct"] < 0)
    amount = _num(summary, "总成交额") or sum(float(item["amount"]) for item in members)
    if not amount:
        amount = _num(summary, "总成交量")
    change_pct = _num(summary, "涨跌幅")
    if not change_pct and members:
        change_pct = round(sum(float(item["change_pct"]) for item in members) / len(members), 4)
    # 家数取「板块概况家数」和「成分股列表长度」的较大者：两个口径混用时
    # （同花顺概况 + 东财成分表补齐）也不能出现列表比家数还长的怪现象。
    total_count = max(int(_num(summary, "公司家数")), len(members))

    return {
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "code": label,
        "name": board or label,
        "indicator": indicator,
        "change_pct": change_pct,
        "change": _num(summary, "涨跌额"),
        "amount": amount,
        "leader": (members[0]["name"] if members else _text(summary, "股票名称", "领涨股")),
        "leader_symbol": (members[0]["symbol"] if members else _digits(_text(summary, "股票代码"))),
        "leader_pct": (members[0]["change_pct"] if members else _num(summary, "个股-涨跌幅")),
        "total_count": total_count,
        "up_count": up_count,
        "down_count": down_count,
        "members": members,
        "source": source,
        "errors": errors,
    }


async def breadth(*, limit: int = 200) -> dict[str, Any]:
    """涨跌分布详情：市场活跃度 + 涨停 / 跌停股池（比全景页给得更全）。"""
    (activity, activity_error), (limit_up, up_error), (limit_down, down_error) = await asyncio.gather(
        _safe("市场活跃度", _activity),
        _safe("涨停板", lambda: _zt_frame("stock_zt_pool_em", "涨停板")),
        _safe("跌停板", lambda: _zt_frame("stock_zt_pool_dtgc_em", "跌停板")),
    )
    up_items = list(limit_up or [])
    down_items = list(limit_down or [])
    return {
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "activity": activity or {},
        "limit_up": {"count": len(up_items), "items": up_items[:limit]},
        "limit_down": {"count": len(down_items), "items": down_items[:limit]},
        "errors": {
            key: value
            for key, value in {
                "activity": activity_error,
                "limit_up": up_error,
                "limit_down": down_error,
            }.items()
            if value
        },
    }


async def fund_flow_detail(*, days: int = 30) -> dict[str, Any]:
    """资金流详情：最新主力资金明细 + 近期历史序列（东财不可达时返回同花顺汇总）。"""
    errors: dict[str, str] = {}
    latest: dict[str, Any] = {}
    try:
        data = await _fund_flow()
        latest = dict(data)
    except Exception as exc:  # noqa: BLE001
        errors["fund_flow"] = f"{type(exc).__name__}: {exc}"

    history = latest.pop("history", []) if isinstance(latest, dict) else []
    return {
        "as_of": datetime.now().isoformat(timespec="seconds"),
        "latest": latest,
        "history": list(history)[-days:] if isinstance(history, list) else [],
        "errors": errors,
    }
