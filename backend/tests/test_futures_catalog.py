from __future__ import annotations

import pandas as pd

from app.schemas.market import MarketKey, SymbolInfo
from app.services.market.futures_catalog import build_futures_catalog
from app.services.market.symbols import COLUMNS, SymbolCache


def _symbol(symbol: str, name: str) -> SymbolInfo:
    return SymbolInfo(
        symbol=symbol,
        name=name,
        market=MarketKey.FUTURES,
        exchange="CNF",
        currency="CNY",
    )


def test_futures_catalog_groups_products_by_exchange_and_category() -> None:
    catalog = build_futures_catalog(
        [
            _symbol("RB0", "螺纹钢连续"),
            _symbol("HC0", "热轧卷板连续"),
            _symbol("IF0", "沪深300指数期货连续"),
            _symbol("M0", "豆粕连续"),
            _symbol("SC0", "上海原油连续"),
        ]
    )

    groups = {item.exchange: item for item in catalog.exchanges}
    assert set(groups) == {"SHFE", "CFFEX", "DCE", "INE"}

    shfe = groups["SHFE"]
    assert shfe.exchange_name == "上期所"
    assert shfe.contract_count == 2
    assert shfe.product_count == 2
    categories = {item.category: item for item in shfe.categories}
    assert [item.product_code for item in categories["黑色"].products] == ["HC", "RB"]

    cffex = groups["CFFEX"]
    assert cffex.exchange_name == "中金所"
    assert cffex.categories[0].category == "股指"
    assert cffex.categories[0].products[0].contracts[0].symbol == "IF0"

    assert groups["DCE"].categories[0].category == "农产品"
    assert groups["INE"].categories[0].category == "能源"
    assert catalog.total_contracts == 5
    assert catalog.total_products == 5


def test_symbol_search_enriches_futures_exchange_and_category() -> None:
    cache = SymbolCache()
    cache._frame = pd.DataFrame(
        [
            {
                "market": "futures",
                "symbol": "AU0",
                "name": "黄金连续",
                "exchange": "CNF",
                "industry": "",
                "currency": "CNY",
                "source": "test",
                "updated_at": "2026-11-25T00:00:00",
            }
        ],
        columns=COLUMNS,
    )

    item = cache.search("", MarketKey.FUTURES, limit=10)[0]

    assert item.exchange == "SHFE"
    assert item.industry == "贵金属"
    assert item.extra["exchange_name"] == "上期所"
    assert item.extra["product_code"] == "AU"
    assert item.extra["product_name"] == "黄金"


def test_natural_rubber_is_classified_as_shfe_energy_chemical() -> None:
    catalog = build_futures_catalog([_symbol("RU0", "天然橡胶连续")])

    group = catalog.exchanges[0]
    assert group.exchange == "SHFE"
    assert group.categories[0].category == "能化"
    assert group.categories[0].products[0].product_name == "天然橡胶"
