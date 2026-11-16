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
        {MarketKey.FOREX, MarketKey.METALS, MarketKey.US_STOCK, MarketKey.FUTURES},
        ib_source.build,
        ib_source.availability,
    ),
}


def build_providers(market: MarketKey, info: MarketInfo) -> list[MarketAdapter]:
    adapters: list[MarketAdapter] = []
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
            adapters.append(adapter)
    return adapters


def provider_status() -> list[dict[str, object]]:
    """给前端 / 运维看的数据源清单：内置 akshare 通道 + 各第三方源。"""
    report: list[dict[str, object]] = []
    try:
        available, reason = akshare_availability()
    except Exception as exc:  # noqa: BLE001
        available, reason = False, str(exc)
    report.append(
        {
            "key": "akshare",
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
        report.append(
            {
                "key": key,
                "available": available,
                "reason": reason,
                "markets": sorted(item.value for item in markets),
                "builtin": False,
            }
        )
    return report


__all__ = ["PROVIDERS", "build_providers", "provider_status"]
