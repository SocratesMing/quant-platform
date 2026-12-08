"""信号明细：平仓时补充标的名称、逐标的损益与持有时间。

口径
----
- 损益按「信号参考价」估算（推送/收盘信号在次日开盘前生成，实际成交价可能不同）；
  日线信号在成交后由引擎写入已实现损益，``source="realized"``。
- 期货按合约乘数折算；股票/ETF 乘数为 1。
- 持有时间从建仓时间（``SimulationPosition.opened_at``）算起，按自然日展示；
  不足一天按小时/分钟展示，避免短线账户显示 "0 天"。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime
from typing import Any


def _as_datetime(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        result = value
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            result = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    if result.tzinfo is not None:
        result = result.astimezone().replace(tzinfo=None)
    return result


def holding_span(opened_at: Any, as_of: Any = None) -> tuple[int | None, str]:
    """返回 (自然日天数, 可读文案)，如 ``(18, "18 天")``、``(0, "3 小时")``。"""
    opened = _as_datetime(opened_at)
    if opened is None:
        return None, ""
    now = _as_datetime(as_of) or datetime.now()
    seconds = (now - opened).total_seconds()
    if seconds < 0:
        seconds = 0.0
    days = int(seconds // 86_400)
    if days >= 1:
        return days, f"{days} 天"
    hours = int(seconds // 3_600)
    if hours >= 1:
        return 0, f"{hours} 小时"
    minutes = max(1, int(seconds // 60))
    return 0, f"{minutes} 分钟"


def build_detail(
    *,
    symbol: str,
    name: str = "",
    quantity: float,
    avg_price: float,
    price: float,
    multiplier: float = 1.0,
    opened_at: Any = None,
    action: str = "",
    as_of: Any = None,
    source: str = "estimate",
) -> dict[str, Any]:
    """构造单个标的的信号明细；无持仓成本时 pnl/pnl_pct 为 None。"""
    qty = abs(float(quantity or 0.0))
    direction = 1.0 if float(quantity or 0.0) >= 0 else -1.0
    cost = float(avg_price or 0.0)
    current = float(price or 0.0)
    mult = float(multiplier or 1.0)
    cost_value = cost * qty * mult
    pnl: float | None = None
    pnl_pct: float | None = None
    if qty > 0 and cost > 0 and current > 0:
        pnl = (current - cost) * qty * mult * direction
        if cost_value > 0:
            pnl_pct = pnl / cost_value
    days, holding_text = holding_span(opened_at, as_of)
    opened = _as_datetime(opened_at)
    return {
        "symbol": str(symbol),
        "name": str(name or "").strip() or str(symbol),
        "action": str(action or ""),
        "quantity": round(float(quantity or 0.0), 6),
        "avg_price": round(cost, 4),
        "price": round(current, 4),
        "multiplier": round(mult, 6),
        "pnl": round(pnl, 2) if pnl is not None else None,
        "pnl_pct": round(pnl_pct, 6) if pnl_pct is not None else None,
        "opened_at": opened.isoformat(timespec="seconds") if opened else "",
        "holding_days": days,
        "holding_text": holding_text,
        "source": source,
    }


def summarize_details(details: Mapping[str, Mapping[str, Any]] | None) -> dict[str, Any]:
    """汇总明细，供消息文案与前端表格使用。"""
    rows = [dict(row) for row in (details or {}).values() if row]
    if not rows:
        return {"count": 0, "pnl": None, "pnl_pct": None, "avg_holding_days": None, "holding_text": ""}
    pnl_values = [float(row["pnl"]) for row in rows if row.get("pnl") is not None]
    cost_values = [
        abs(float(row["quantity"]) * float(row["avg_price"]) * float(row.get("multiplier") or 1.0))
        for row in rows
        if row.get("pnl") is not None and row.get("quantity") and row.get("avg_price")
    ]
    holding_days = [int(row["holding_days"]) for row in rows if row.get("holding_days") is not None]
    total_pnl = sum(pnl_values) if pnl_values else None
    total_cost = sum(cost_values)
    return {
        "count": len(rows),
        "pnl": round(total_pnl, 2) if total_pnl is not None else None,
        "pnl_pct": round(total_pnl / total_cost, 6) if total_pnl is not None and total_cost > 0 else None,
        "avg_holding_days": round(sum(holding_days) / len(holding_days), 1) if holding_days else None,
        "holding_text": (
            f"{round(sum(holding_days) / len(holding_days), 1)} 天" if holding_days else ""
        ),
    }


def detail_symbols(details: Mapping[str, Mapping[str, Any]] | None) -> Iterable[str]:
    return (str(key) for key in (details or {}))
