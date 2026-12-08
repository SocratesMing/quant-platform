"""持仓级浮盈计算与消息文案。

口径
----
- 只统计 ``side != 0`` 且 ``quantity > 0`` 的标的；空仓记录不参与。
- 有成本价才算金额与百分比：``amount = (price - cost) * quantity * side``，
  ``pct = amount / (cost * quantity)``。
- 成本价缺失的标的只显示「成本未填」，不计入合计。
- 合计金额为各标的金额之和，合计百分比按成本市值加权。
- 代码匹配忽略交易所后缀（``300054`` 与 ``300054.SZ`` 视为同一只）。
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from app.services.portfolio.holdings import Holding, load_holdings

_SUFFIXES = (".SH", ".SZ", ".BJ", ".HK", ".US")


def normalize_symbol(value: str) -> str:
    text = str(value or "").strip().upper()
    for suffix in _SUFFIXES:
        if text.endswith(suffix):
            return text[: -len(suffix)]
    return text


@dataclass(slots=True)
class HoldingPnl:
    symbol: str
    name: str
    side: int
    quantity: float
    cost_price: float | None
    price: float
    amount: float | None = None
    pct: float | None = None

    @property
    def has_cost(self) -> bool:
        return self.cost_price is not None and self.cost_price > 0


@dataclass(slots=True)
class PnlSummary:
    rows: list[HoldingPnl] = field(default_factory=list)
    amount: float = 0.0
    cost_basis: float = 0.0
    pct: float | None = None

    @property
    def missing_cost(self) -> list[HoldingPnl]:
        return [row for row in self.rows if not row.has_cost]

    @property
    def computed(self) -> list[HoldingPnl]:
        return [row for row in self.rows if row.has_cost]


def compute_pnl(
    prices: Mapping[str, float],
    holdings: Iterable[Holding] | None = None,
    symbols: Iterable[str] | None = None,
) -> PnlSummary:
    """按现价计算持仓浮盈；``symbols`` 限定本次信号涉及的标的。"""
    wanted = {normalize_symbol(item) for item in symbols} if symbols is not None else None
    price_map: dict[str, float] = {}
    for key, value in prices.items():
        try:
            price_map[normalize_symbol(key)] = float(value)
        except (TypeError, ValueError):
            continue

    rows: list[HoldingPnl] = []
    for holding in holdings if holdings is not None else load_holdings():
        symbol = normalize_symbol(holding.symbol)
        if wanted is not None and symbol not in wanted:
            continue
        if holding.side == 0 or holding.quantity <= 0:
            continue
        price = price_map.get(symbol, 0.0)
        if price <= 0:
            continue
        cost = holding.cost_price if holding.cost_price and holding.cost_price > 0 else None
        row = HoldingPnl(
            symbol=symbol,
            name=holding.name,
            side=holding.side,
            quantity=holding.quantity,
            cost_price=cost,
            price=price,
        )
        if cost is not None:
            row.amount = (price - cost) * holding.quantity * holding.side
            row.pct = (price - cost) / cost * holding.side
        rows.append(row)

    summary = PnlSummary(rows=rows)
    for row in rows:
        if row.amount is not None and row.cost_price is not None:
            summary.amount += row.amount
            summary.cost_basis += row.cost_price * row.quantity
    if summary.cost_basis > 0:
        summary.pct = summary.amount / summary.cost_basis
    return summary


def _price(value: float) -> str:
    if abs(value) >= 1:
        return f"{value:,.2f}"
    return f"{value:,.4f}".rstrip("0").rstrip(".")


def _money(value: float) -> str:
    return f"{value:+,.2f}"


def format_pnl_lines(
    prices: Mapping[str, float],
    *,
    symbols: Iterable[str] | None = None,
    holdings: Iterable[Holding] | None = None,
    header: str = "持仓损益",
    indent: str = "",
) -> list[str]:
    """生成消息中的损益段落；没有命中任何持仓时返回空列表。"""
    summary = compute_pnl(prices, holdings=holdings, symbols=symbols)
    if not summary.rows:
        return []

    lines = [f"{indent}{header}："]
    for row in summary.rows:
        instrument = f"{row.symbol} {row.name}".strip()
        if not row.has_cost:
            lines.append(f"{indent}{instrument}｜成本未填｜现价 {_price(row.price)}")
            continue
        side_note = "" if row.side > 0 else "（空）"
        lines.append(
            f"{indent}{instrument}{side_note}｜成本 {_price(row.cost_price or 0)}"
            f"｜现价 {_price(row.price)}"
            f"｜{row.pct:+.2%}｜{_money(row.amount or 0)}"
        )
    computed = summary.computed
    if computed and summary.pct is not None:
        missing = len(summary.missing_cost)
        suffix = f"｜{missing} 只成本未填未计入" if missing else ""
        lines.append(
            f"{indent}合计：{len(computed)} 只｜{_money(summary.amount)}"
            f"（{summary.pct:+.2%}）{suffix}"
        )
    elif summary.rows:
        lines.append(f"{indent}合计：{len(summary.rows)} 只持仓成本未填，暂无法计算")
    return lines
