"""Unified Fuyao A-share auction snapshots for simulation."""

from __future__ import annotations

import asyncio
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.services.market.providers.fuyao_source import BASE_URL, to_thscode

SHANGHAI = ZoneInfo("Asia/Shanghai")
MAX_BATCH_SIZE = 100
CACHE_SECONDS = 8.0

# Fuyao 集合竞价快照只覆盖 A 股股票；ETF / LOF / 基金在接口侧返回
# code=3001 Target not found。这里按代码段区分，基金类改走行情价撮合。
_FUND_PREFIXES = ("15", "16", "18", "50", "51", "52", "53", "56", "58")
_A_SHARE_SUFFIXES = (".SH", ".SZ", ".BJ")


def supports_auction(symbol: str) -> bool:
    """该标的能否从 Fuyao 竞价快照取价（股票 True，ETF/基金 False）。"""
    code = str(symbol or "").strip().upper()
    for suffix in _A_SHARE_SUFFIXES:
        if code.endswith(suffix):
            code = code[: -len(suffix)]
            break
    return bool(code) and not code.startswith(_FUND_PREFIXES)



class AuctionSnapshotError(RuntimeError):
    """Fuyao auction data is unavailable or not ready."""


@dataclass(frozen=True, slots=True)
class AuctionSnapshot:
    symbol: str
    thscode: str
    name: str
    auction_price: float
    auction_pct: float
    auction_volume: float
    auction_amount: float
    auction_unmatched: float
    auction_turnover_pct: float
    auction_yesterday_ratio_pct: float
    auction_volume_ratio: float
    pre_close_price: float
    open_price: float
    last_price: float
    float_market_cap: float
    timestamp_ms: int

    @property
    def auction_gap(self) -> float:
        return (
            self.auction_price / self.pre_close_price - 1.0
            if self.pre_close_price > 0
            else self.auction_pct / 100.0
        )

    @property
    def signal_time(self) -> str:
        return datetime.fromtimestamp(self.timestamp_ms / 1000, tz=SHANGHAI).isoformat(
            timespec="seconds"
        )

    @property
    def trade_date(self) -> str:
        return datetime.fromtimestamp(self.timestamp_ms / 1000, tz=SHANGHAI).date().isoformat()

    def to_dict(self) -> dict[str, Any]:
        return {
            **asdict(self),
            "auction_gap": self.auction_gap,
            "signal_time": self.signal_time,
            "trade_date": self.trade_date,
        }


class FuyaoAuctionService:
    """Authenticated, batched and cached access to Fuyao auction snapshots."""

    def __init__(self) -> None:
        self._cache: dict[tuple[str, tuple[str, ...]], tuple[float, dict[str, AuctionSnapshot]]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _number(item: dict[str, Any], key: str) -> float:
        try:
            return float(item.get(key) or 0.0)
        except (TypeError, ValueError):
            return 0.0

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()

    def _provider(self, provider: Any | None = None) -> Any:
        if provider is not None:
            return provider
        if not settings.fuyao_api_key.strip():
            # Standalone research workers may import this service before the
            # FastAPI settings store has been applied.
            try:
                from app.services.appconfig.store import app_config  # noqa: PLC0415

                app_config.apply()
            except Exception:  # noqa: BLE001
                pass
        if not settings.fuyao_api_key.strip():
            raise AuctionSnapshotError(
                "Fuyao API Key 未配置，A 股仿真拒绝改用其它集合竞价来源"
            )
        try:
            from marketdb.providers import RestProvider  # noqa: PLC0415
        except ImportError as exc:  # pragma: no cover
            raise AuctionSnapshotError("Fuyao marketdb SDK 未安装") from exc
        return RestProvider(
            base_url=BASE_URL,
            api_key=settings.fuyao_api_key,
            timeout=settings.fuyao_timeout,
            max_retries=3,
            backoff_seconds=1.0,
            min_interval_seconds=0.2,
        )

    def fetch_sync(
        self,
        symbols: list[str],
        *,
        stage: str = "final",
        provider: Any | None = None,
    ) -> dict[str, AuctionSnapshot]:
        codes = list(dict.fromkeys(str(symbol).strip() for symbol in symbols if str(symbol).strip()))
        if not codes:
            return {}
        cache_key = (stage, tuple(sorted(codes)))
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached is not None and now - cached[0] <= CACHE_SECONDS:
                return dict(cached[1])

        client = self._provider(provider)
        output: dict[str, AuctionSnapshot] = {}
        for offset in range(0, len(codes), MAX_BATCH_SIZE):
            batch = codes[offset : offset + MAX_BATCH_SIZE]
            try:
                data = client._request(
                    "/api/a-share/auction/snapshot",
                    {
                        "thscodes": ",".join(to_thscode(symbol) for symbol in batch),
                        "stage": stage,
                    },
                )
            except Exception as exc:  # noqa: BLE001
                raise AuctionSnapshotError(
                    f"Fuyao 集合竞价快照请求失败：{type(exc).__name__}: {exc}"
                ) from exc
            status = str(data.get("data_status") or "")
            if status not in {"ready", "final"}:
                raise AuctionSnapshotError(
                    f"Fuyao 集合竞价快照尚未就绪：data_status={status or 'unknown'}"
                )
            timestamp_ms = int(data.get("timestamp") or 0)
            for item in data.get("item") or []:
                symbol = str(item.get("ticker") or "").zfill(6)
                if symbol not in batch:
                    continue
                auction_price = self._number(item, "auction_price")
                pre_close = self._number(item, "pre_close_price")
                if auction_price <= 0 or pre_close <= 0:
                    continue
                output[symbol] = AuctionSnapshot(
                    symbol=symbol,
                    thscode=str(item.get("thscode") or to_thscode(symbol)),
                    name=str(item.get("name") or symbol),
                    auction_price=auction_price,
                    auction_pct=self._number(item, "auction_pct"),
                    auction_volume=self._number(item, "auction_volume"),
                    auction_amount=self._number(item, "auction_amount"),
                    auction_unmatched=self._number(item, "auction_unmatched"),
                    auction_turnover_pct=self._number(item, "auction_turnover_pct"),
                    auction_yesterday_ratio_pct=self._number(
                        item, "auction_yesterday_ratio_pct"
                    ),
                    auction_volume_ratio=self._number(item, "auction_volume_ratio"),
                    pre_close_price=pre_close,
                    open_price=self._number(item, "open_price") or auction_price,
                    last_price=self._number(item, "last_price") or auction_price,
                    float_market_cap=self._number(item, "float_market_cap"),
                    timestamp_ms=timestamp_ms,
                )
        if not output:
            raise AuctionSnapshotError("Fuyao 集合竞价快照没有返回可用标的")
        with self._lock:
            self._cache[cache_key] = (now, dict(output))
        return output

    async def fetch(
        self,
        symbols: list[str],
        *,
        stage: str = "final",
        provider: Any | None = None,
    ) -> dict[str, AuctionSnapshot]:
        return await asyncio.to_thread(
            self.fetch_sync,
            symbols,
            stage=stage,
            provider=provider,
        )


auction_service = FuyaoAuctionService()
