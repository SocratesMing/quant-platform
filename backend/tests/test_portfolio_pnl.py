"""手/持仓损益计算与消息文案的单元测试。"""

from __future__ import annotations

from pathlib import Path

from app.services.portfolio.holdings import Holding, load_holdings, save_holdings
from app.services.portfolio.pnl import compute_pnl, format_pnl_lines, normalize_symbol


def _holding(symbol: str, side: int = 1, quantity: float = 100, cost: float | None = None) -> Holding:
    return Holding(symbol=symbol, name=symbol, side=side, quantity=quantity, cost_price=cost)


def test_normalize_symbol_strips_exchange_suffix() -> None:
    assert normalize_symbol("600519.SH") == "600519"
    assert normalize_symbol("300054.sz") == "300054"
    assert normalize_symbol(" 000001 ") == "000001"


def test_compute_pnl_skips_flat_and_missing_cost() -> None:
    holdings = [
        _holding("300054", cost=None),
        _holding("301319", cost=57.0),
        _holding("300776", side=0, quantity=0),
    ]
    summary = compute_pnl({"300054": 12.0, "301319": 59.8, "300776": 74.8}, holdings=holdings)
    assert [row.symbol for row in summary.rows] == ["300054", "301319"]
    assert summary.rows[0].amount is None
    assert summary.rows[1].pct is not None and abs(summary.rows[1].pct - 0.0491228) < 1e-6
    assert summary.amount == (59.8 - 57.0) * 100
    assert summary.cost_basis == 57.0 * 100


def test_compute_pnl_short_direction_flips_sign() -> None:
    summary = compute_pnl({"600000": 9.0}, holdings=[_holding("600000", side=-1, cost=10.0)])
    assert summary.amount == (9.0 - 10.0) * 100 * -1
    assert summary.pct is not None and summary.pct > 0


def test_symbols_filter_ignores_suffix() -> None:
    summary = compute_pnl(
        {"600176.SH": 33.0},
        holdings=[_holding("600176", cost=31.14)],
        symbols=["600176.SH"],
    )
    assert len(summary.rows) == 1
    assert summary.rows[0].symbol == "600176"


def test_total_is_cost_weighted() -> None:
    holdings = [
        _holding("A", cost=10.0),   # +100
        _holding("B", cost=20.0, quantity=200),  # +400 = 4000 cost
    ]
    summary = compute_pnl({"A": 11.0, "B": 22.0}, holdings=holdings)
    assert summary.amount == 100.0 + 400.0
    assert summary.cost_basis == 1000.0 + 4000.0
    assert summary.pct is not None and abs(summary.pct - 500.0 / 5000.0) < 1e-9


def test_format_pnl_lines_shows_missing_cost_and_total() -> None:
    holdings = [_holding("300054", cost=None), _holding("301319", cost=57.0)]
    lines = format_pnl_lines({"300054": 12.0, "301319": 59.8}, holdings=holdings)
    assert lines[0] == "持仓损益："
    assert any("成本未填" in line and "300054" in line for line in lines)
    assert any(line.startswith("合计：1 只") for line in lines)


def test_format_pnl_lines_returns_empty_without_holdings() -> None:
    assert format_pnl_lines({"600519": 1500.0}, holdings=[_holding("000001", cost=10.0)]) == []


def test_load_and_save_holdings_roundtrip(tmp_path: Path) -> None:
    target = tmp_path / "holdings.json"
    save_holdings([_holding("300054", cost=None)], target)
    rows = load_holdings(target)
    assert len(rows) == 1
    assert rows[0].symbol == "300054"
    assert rows[0].cost_price is None
