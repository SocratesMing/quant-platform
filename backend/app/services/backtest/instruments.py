"""A 股 / 国内期货的合约交易规则。

这里只维护回测必需的静态交易参数。行情仍由行情中心提供，二者分离：
- A 股按板块推导手数、T+1 和涨跌停；
- 期货按品种代码推导合约乘数、最小变动价位和默认保证金率；
- API 可以显式覆盖任何参数，便于券商保证金、特殊合约或新品种接入。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.schemas.market import MarketKey


class InstrumentSpecError(ValueError):
    """无法确定合约规则，且调用方没有提供覆盖参数。"""


@dataclass(frozen=True, slots=True)
class InstrumentSpec:
    market: MarketKey
    symbol: str
    exchange: str
    contract_multiplier: float
    margin_rate: float
    lot_size: int
    tick_size: float
    t_plus_one: bool = False
    price_limit_pct: float | None = None
    commission_rate: float = 0.0003
    min_commission: float = 5.0
    commission_per_lot: float = 0.0
    stamp_duty: float = 0.0
    close_today_commission_rate: float = 0.0

    @property
    def is_futures(self) -> bool:
        return self.market is MarketKey.FUTURES


# 品种代码 -> (合约乘数, 最小变动价位, 默认保证金率)
# 保证金率是回测默认值，实际交易应通过 API 参数覆盖为期货公司标准。
_FUTURES: dict[str, tuple[float, float, float]] = {
    "IF": (300, 0.2, 0.12),
    "IH": (300, 0.2, 0.12),
    "IC": (200, 0.2, 0.14),
    "IM": (200, 0.2, 0.14),
    "TS": (20000, 0.005, 0.01),
    "TF": (10000, 0.005, 0.012),
    "T": (10000, 0.005, 0.015),
    "TL": (10000, 0.005, 0.02),
    "RB": (10, 1, 0.10),
    "HC": (10, 1, 0.10),
    "WR": (10, 1, 0.12),
    "SS": (5, 5, 0.12),
    "CU": (5, 10, 0.12),
    "AL": (5, 5, 0.10),
    "ZN": (5, 5, 0.10),
    "PB": (5, 5, 0.10),
    "NI": (1, 10, 0.12),
    "SN": (1, 10, 0.12),
    "AU": (1000, 0.02, 0.10),
    "AG": (15, 1, 0.12),
    "SC": (1000, 0.1, 0.12),
    "LU": (10, 1, 0.12),
    "NR": (10, 5, 0.12),
    "TA": (5, 2, 0.08),
    "MA": (10, 1, 0.10),
    "FG": (20, 1, 0.12),
    "SA": (20, 1, 0.12),
    "SR": (10, 1, 0.08),
    "CF": (5, 5, 0.10),
    "CY": (5, 5, 0.10),
    "AP": (10, 1, 0.10),
    "CJ": (5, 5, 0.12),
    "RM": (10, 1, 0.08),
    "OI": (10, 1, 0.08),
    "JM": (60, 0.5, 0.15),
    "J": (100, 0.5, 0.15),
    "I": (100, 0.5, 0.12),
    "SF": (5, 2, 0.12),
    "SM": (5, 2, 0.12),
    "M": (10, 1, 0.08),
    "Y": (10, 2, 0.09),
    "P": (10, 2, 0.10),
    "A": (10, 1, 0.09),
    "B": (10, 1, 0.09),
    "C": (10, 1, 0.08),
    "CS": (10, 1, 0.08),
    "JD": (10, 1, 0.10),
    "LH": (16, 5, 0.12),
    "PP": (5, 1, 0.10),
    "L": (5, 1, 0.10),
    "V": (5, 1, 0.10),
    "EG": (10, 1, 0.11),
    "EB": (5, 1, 0.11),
    "PG": (20, 1, 0.12),
    "UR": (20, 1, 0.10),
    "PF": (5, 2, 0.10),
    "PK": (5, 2, 0.10),
    "SH": (30, 1, 0.12),
    "PX": (5, 2, 0.10),
    "EC": (50, 0.1, 0.15),
}


def _product_code(symbol: str) -> str:
    match = re.match(r"([A-Za-z]+)", symbol.strip())
    return match.group(1).upper() if match else symbol.strip().upper()


def _a_share_spec(symbol: str, overrides: dict[str, float | int | bool | None]) -> InstrumentSpec:
    code = symbol.strip()
    # 场内 ETF/LOF：最小变动价位 0.001 元、T+0、免印花税。
    # 若按股票默认的 0.01 tick 处理，0.5 元附近的 ETF 会被四舍五入出 1% 以上的假滑点。
    is_fund = code.startswith(("15", "16", "50", "51", "56", "58"))
    if code.startswith(("688", "689")):
        exchange = "SSE"
        lot_size = 200
        price_limit = 0.20
    elif code.startswith(("300", "301")):
        exchange = "SZSE"
        lot_size = 100
        price_limit = 0.20
    elif code.startswith(("4", "8", "92")):
        exchange = "BSE"
        lot_size = 100
        price_limit = 0.30
    elif code.startswith(("6", "5", "9")):
        exchange = "SSE"
        lot_size = 100
        price_limit = 0.10
    else:
        exchange = "SZSE"
        lot_size = 100
        price_limit = 0.10

    return InstrumentSpec(
        market=MarketKey.A_SHARE,
        symbol=symbol,
        exchange=exchange,
        contract_multiplier=1.0,
        margin_rate=1.0,
        lot_size=(
            int(overrides["lot_size"])
            if overrides.get("lot_size") is not None
            else lot_size
        ),
        tick_size=(
            float(overrides["tick_size"])
            if overrides.get("tick_size") is not None
            else (0.001 if is_fund else 0.01)
        ),
        t_plus_one=(
            bool(overrides["t_plus_one"])
            if overrides.get("t_plus_one") is not None
            else (not is_fund)
        ),
        price_limit_pct=(
            float(overrides["price_limit_pct"])
            if overrides.get("price_limit_pct") is not None
            else price_limit
        ),
        commission_rate=(
            float(overrides["commission_rate"])
            if overrides.get("commission_rate") is not None
            else 0.0003
        ),
        min_commission=(
            float(overrides["min_commission"])
            if overrides.get("min_commission") is not None
            else 5.0
        ),
        commission_per_lot=(
            float(overrides["commission_per_lot"])
            if overrides.get("commission_per_lot") is not None
            else 0.0
        ),
        stamp_duty=(
            float(overrides["stamp_duty"])
            if overrides.get("stamp_duty") is not None
            else (0.0 if is_fund else 0.0005)
        ),
    )


def resolve_instrument(
    market: MarketKey | str,
    symbol: str,
    *,
    contract_multiplier: float | None = None,
    margin_rate: float | None = None,
    lot_size: int | None = None,
    tick_size: float | None = None,
    t_plus_one: bool | None = None,
    price_limit_pct: float | None = None,
    commission_rate: float | None = None,
    min_commission: float | None = None,
    commission_per_lot: float | None = None,
    stamp_duty: float | None = None,
    close_today_commission_rate: float | None = None,
) -> InstrumentSpec:
    """解析回测标的的静态规则；覆盖参数优先。"""
    key = MarketKey(market)
    overrides: dict[str, float | int | bool | None] = {
        "lot_size": lot_size,
        "tick_size": tick_size,
        "t_plus_one": t_plus_one,
        "price_limit_pct": price_limit_pct,
        "commission_rate": commission_rate,
        "min_commission": min_commission,
        "commission_per_lot": commission_per_lot,
        "stamp_duty": stamp_duty,
    }
    if key is MarketKey.A_SHARE:
        return _a_share_spec(symbol, overrides)
    if key is not MarketKey.FUTURES:
        raise InstrumentSpecError("国内规则引擎当前仅支持 A 股和期货")

    product = _product_code(symbol)
    defaults = _FUTURES.get(product)
    if defaults is None and (contract_multiplier is None or margin_rate is None or tick_size is None):
        raise InstrumentSpecError(
            f"未知期货品种 {product}，请提供 contract_multiplier、margin_rate 和 tick_size"
        )
    multiplier, tick, margin = defaults or (1.0, 1.0, 0.1)
    return InstrumentSpec(
        market=key,
        symbol=symbol,
        exchange="CFFEX" if product in {"IF", "IH", "IC", "IM", "TS", "TF", "T", "TL"} else "CN_FUTURES",
        contract_multiplier=float(contract_multiplier or multiplier),
        margin_rate=float(margin_rate or margin),
        lot_size=int(lot_size or 1),
        tick_size=float(tick_size or tick),
        t_plus_one=False,
        price_limit_pct=price_limit_pct,
        commission_rate=float(commission_rate if commission_rate is not None else 0.0001),
        min_commission=float(min_commission or 0.0),
        commission_per_lot=float(commission_per_lot or 0.0),
        stamp_duty=0.0,
        close_today_commission_rate=float(close_today_commission_rate or 0.0),
    )
