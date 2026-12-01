"""Domestic futures exchange/product metadata and catalog aggregation."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from app.schemas.market import (
    FuturesCatalog,
    FuturesCatalogCategory,
    FuturesCatalogProduct,
    FuturesExchangeCatalog,
    SymbolInfo,
)


@dataclass(frozen=True, slots=True)
class ExchangeMeta:
    code: str
    name: str
    order: int


@dataclass(frozen=True, slots=True)
class ProductMeta:
    exchange: str
    category: str


EXCHANGES: dict[str, ExchangeMeta] = {
    item.code: item
    for item in (
        ExchangeMeta("SHFE", "上期所", 10),
        ExchangeMeta("DCE", "大商所", 20),
        ExchangeMeta("CZCE", "郑商所", 30),
        ExchangeMeta("CFFEX", "中金所", 40),
        ExchangeMeta("INE", "上海国际能源交易中心", 50),
        ExchangeMeta("GFEX", "广期所", 60),
        ExchangeMeta("OTHER", "其他", 99),
    )
}


def _products(exchange: str, category: str, codes: str) -> dict[str, ProductMeta]:
    return {
        code: ProductMeta(exchange=exchange, category=category)
        for code in codes.split()
    }


PRODUCTS: dict[str, ProductMeta] = {
    **_products("SHFE", "贵金属", "AU AG"),
    **_products("SHFE", "有色", "CU AL ZN PB NI SN SS AO AD"),
    **_products("SHFE", "黑色", "RB HC WR"),
    **_products("SHFE", "能化", "FU BU BR RU"),
    **_products("SHFE", "轻工", "SP OP"),
    **_products("DCE", "农产品", "A B M Y P C CS JD LH RR"),
    **_products("DCE", "黑色", "I J JM"),
    **_products("DCE", "能化", "L PP V EG EB PG BZ"),
    **_products("DCE", "轻工", "BB FB LG"),
    **_products("CZCE", "农产品", "WH JR SR CF RI OI RS RM LR CY AP CJ PK SO"),
    **_products("CZCE", "能化", "TA MA FG UR SA PF SH PX PR PL"),
    **_products("CZCE", "黑色", "SF SM"),
    **_products("CFFEX", "股指", "IF IH IC IM"),
    **_products("CFFEX", "国债", "T TF TS TL"),
    **_products("INE", "能源", "SC LU"),
    **_products("INE", "能化", "NR"),
    **_products("INE", "有色", "BC"),
    **_products("INE", "航运", "EC"),
    **_products("GFEX", "新能源", "SI LC PS"),
    **_products("GFEX", "贵金属", "PT PD"),
}

CATEGORY_ORDER = {
    "股指": 10,
    "国债": 20,
    "黑色": 30,
    "有色": 40,
    "贵金属": 50,
    "能化": 60,
    "能源": 70,
    "农产品": 80,
    "新能源": 90,
    "航运": 100,
    "轻工": 110,
    "其他": 999,
}


def futures_product_code(symbol: str) -> str:
    text = str(symbol or "").strip().upper().split(".", 1)[0]
    match = re.match(r"[A-Z]+", text)
    return match.group(0) if match else ""


def product_meta(symbol: str) -> ProductMeta:
    return PRODUCTS.get(
        futures_product_code(symbol),
        ProductMeta(exchange="OTHER", category="其他"),
    )


def _product_name(name: str) -> str:
    text = str(name or "").strip()
    for suffix in ("指数期货连续", "期货连续", "主力连续", "主连", "连续"):
        if text.endswith(suffix):
            text = text[: -len(suffix)]
            break
    return text or "未命名品种"


def enrich_futures_symbol(item: SymbolInfo) -> SymbolInfo:
    meta = product_meta(item.symbol)
    exchange = EXCHANGES[meta.exchange]
    return item.model_copy(
        update={
            "exchange": exchange.code,
            "industry": meta.category,
            "extra": {
                **item.extra,
                "exchange_name": exchange.name,
                "product_code": futures_product_code(item.symbol),
                "product_name": _product_name(item.name),
                "category": meta.category,
            },
        }
    )


def enrich_futures_frame(frame: pd.DataFrame) -> pd.DataFrame:
    """Return a copy with searchable exchange / category columns for futures rows."""
    if frame.empty:
        return frame
    data = frame.copy()
    mask = data["market"].astype(str) == "futures"
    for index in data.index[mask]:
        meta = product_meta(str(data.at[index, "symbol"]))
        data.at[index, "exchange"] = meta.exchange
        data.at[index, "industry"] = meta.category
    return data


def build_futures_catalog(items: list[SymbolInfo]) -> FuturesCatalog:
    grouped: dict[str, dict[str, dict[str, list[SymbolInfo]]]] = defaultdict(
        lambda: defaultdict(lambda: defaultdict(list))
    )
    for raw in items:
        item = enrich_futures_symbol(raw)
        meta = product_meta(item.symbol)
        code = futures_product_code(item.symbol)
        grouped[meta.exchange][meta.category][code].append(item)

    exchanges: list[FuturesExchangeCatalog] = []
    for exchange_code, category_map in grouped.items():
        exchange = EXCHANGES.get(exchange_code, EXCHANGES["OTHER"])
        categories: list[FuturesCatalogCategory] = []
        for category, product_map in category_map.items():
            products = [
                FuturesCatalogProduct(
                    product_code=code,
                    product_name=_product_name(
                        sorted(
                            contracts,
                            key=lambda item: item.symbol,
                        )[0].name
                    ),
                    category=category,
                    contracts=sorted(contracts, key=lambda item: item.symbol),
                )
                for code, contracts in sorted(product_map.items())
            ]
            categories.append(
                FuturesCatalogCategory(category=category, products=products)
            )
        categories.sort(
            key=lambda item: (CATEGORY_ORDER.get(item.category, 998), item.category)
        )
        exchanges.append(
            FuturesExchangeCatalog(
                exchange=exchange.code,
                exchange_name=exchange.name,
                product_count=sum(len(item.products) for item in categories),
                contract_count=sum(
                    len(product.contracts)
                    for category in categories
                    for product in category.products
                ),
                categories=categories,
            )
        )

    exchanges.sort(
        key=lambda item: (
            EXCHANGES.get(item.exchange, EXCHANGES["OTHER"]).order,
            item.exchange,
        )
    )
    return FuturesCatalog(
        generated_at=datetime.now().isoformat(timespec="seconds"),
        total_products=sum(item.product_count for item in exchanges),
        total_contracts=sum(item.contract_count for item in exchanges),
        exchanges=exchanges,
    )
