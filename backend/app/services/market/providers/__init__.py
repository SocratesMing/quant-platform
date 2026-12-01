"""行情数据通道注册。

内置通道是 **akshare**（免费、无需 API Key，覆盖六大市场，见
https://akshare.akfamily.xyz/index.html ），它由 ``registry`` 直接组装进取数链路，
因此不在本表的 ``PROVIDERS`` 里重复注册，但会出现在 ``provider_status()`` 中。

``PROVIDERS`` 只登记「可选、需要密钥或本地网关」的第三方源：
未配置的自动跳过，不影响其它源。
"""

from __future__ import annotations

from collections.abc import Callable

from app.core.logging import logger
from app.schemas.market import MarketInfo, MarketKey
from app.services.market.akshare_source import availability as akshare_availability
from app.services.market.base import MarketAdapter
from app.services.market.providers import fuyao_source, ib_source, oanda_source, polygon_source

ProviderFactory = Callable[[MarketKey, MarketInfo], MarketAdapter | None]

PROVIDER_META: dict[str, dict[str, object]] = {
    "auto": {
        "label": "智能自动路由",
        "badge": "推荐",
        "description": "按市场自动选择最优可用通道（已配置增强源优先，内置 AkShare 兜底）。",
        "requires_key": False,
        "docs_url": "",
    },
    "akshare": {
        "label": "AkShare",
        "badge": "内置免费",
        "description": "开源免费行情通道，覆盖 A 股、国内期货、贵金属、外汇、美股与港股。",
        "requires_key": False,
        "docs_url": "https://akshare.akfamily.xyz/index.html",
    },
    "fuyao": {
        "label": "Fuyao · 同花顺",
        "badge": "A 股增强",
        "description": "同花顺官方 marketdb SDK，提供稳定 A 股日线与集合竞价行情。",
        "requires_key": True,
        "docs_url": "https://fuyao.aicubes.cn/admin/",
    },
    "oanda": {
        "label": "OANDA v20",
        "badge": "外汇/贵金属",
        "description": "OANDA 官方 REST 行情通道，适合外汇与现货黄金/白银实时与历史 K 线。",
        "requires_key": True,
        "docs_url": "https://developer.oanda.com/rest-live-v20/introduction/",
    },
    "polygon": {
        "label": "Polygon.io",
        "badge": "美股增强",
        "description": "美股聚合行情与历史数据通道，支持多周期 K 线。",
        "requires_key": True,
        "docs_url": "https://polygon.io/docs/stocks/getting-started",
    },
    "ib": {
        "label": "Interactive Brokers",
        "badge": "本地网关",
        "description": "通过本机 TWS / IB Gateway 接入美股、外汇与贵金属机构行情。",
        "requires_key": False,
        "docs_url": "https://www.interactivebrokers.com/en/trading/ib-api.php",
    },
}

# provider key -> (支持的市场, 工厂, 可用性检查)
PROVIDERS: dict[str, tuple[set[MarketKey], ProviderFactory, Callable[[], tuple[bool, str]]]] = {
    "fuyao": (
        {MarketKey.A_SHARE},
        fuyao_source.build,
        fuyao_source.availability,
    ),
    "oanda": (
        {MarketKey.FOREX, MarketKey.METALS},
        oanda_source.build,
        oanda_source.availability,
    ),
    "polygon": (
        {MarketKey.US_STOCK},
        polygon_source.build,
        polygon_source.availability,
    ),
    "ib": (
        {MarketKey.FOREX, MarketKey.METALS, MarketKey.US_STOCK},
        ib_source.build,
        ib_source.availability,
    ),
}


def provider_label(key: str) -> str:
    meta = PROVIDER_META.get(key)
    return str(meta["label"]) if meta else key


def provider_supports_market(key: str, market: MarketKey) -> bool:
    if key in ("auto", "akshare"):
        return True
    spec = PROVIDERS.get(key)
    return bool(spec and market in spec[0])


def build_named_providers(market: MarketKey, info: MarketInfo) -> list[tuple[str, MarketAdapter]]:
    adapters: list[tuple[str, MarketAdapter]] = []
    for key, (markets, factory, check) in PROVIDERS.items():
        if market not in markets:
            continue
        available, _reason = check()
        if not available:
            continue
        try:
            adapter = factory(market, info)
        except Exception as exc:  # noqa: BLE001 - 单个 provider 构建失败不影响其它源
            logger.warning("数据源 {} 初始化失败（{}）：{}", key, market.value, exc)
            adapter = None
        if adapter is not None:
            adapters.append((key, adapter))
    return adapters


def build_providers(market: MarketKey, info: MarketInfo) -> list[MarketAdapter]:
    return [adapter for _key, adapter in build_named_providers(market, info)]


def provider_status() -> list[dict[str, object]]:
    """给前端 / 运维看的数据源清单：内置 akshare 通道 + 各第三方源。"""
    report: list[dict[str, object]] = []
    try:
        available, reason = akshare_availability()
    except Exception as exc:  # noqa: BLE001
        available, reason = False, str(exc)
    ak_meta = PROVIDER_META["akshare"]
    report.append(
        {
            "key": "akshare",
            "label": ak_meta["label"],
            "badge": ak_meta["badge"],
            "description": ak_meta["description"],
            "requires_key": ak_meta["requires_key"],
            "docs_url": ak_meta["docs_url"],
            "available": available,
            "reason": reason,
            "markets": sorted(item.value for item in MarketKey),
            "builtin": True,
        }
    )

    for key, (markets, _factory, check) in PROVIDERS.items():
        try:
            available, reason = check()
        except Exception as exc:  # noqa: BLE001
            available, reason = False, str(exc)
        meta = PROVIDER_META.get(key, {})
        report.append(
            {
                "key": key,
                "label": meta.get("label", key),
                "badge": meta.get("badge", ""),
                "description": meta.get("description", ""),
                "requires_key": bool(meta.get("requires_key", False)),
                "docs_url": str(meta.get("docs_url", "")),
                "available": available,
                "reason": reason,
                "markets": sorted(item.value for item in markets),
                "builtin": False,
            }
        )
    return report


__all__ = [
    "PROVIDERS",
    "PROVIDER_META",
    "build_named_providers",
    "build_providers",
    "provider_label",
    "provider_status",
    "provider_supports_market",
]
