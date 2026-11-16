from __future__ import annotations

import pandas as pd
import pytest

from app.core.config import settings
from app.schemas.market import MarketKey
from app.services.market.symbols import COLUMNS, SymbolCache, _first_source


async def test_failed_symbol_refresh_keeps_previous_market_cache(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "symbols_cache_file", tmp_path / "symbols.parquet")
    existing = pd.DataFrame(
        [
            {
                "market": "a_share",
                "symbol": "600519",
                "name": "贵州茅台",
                "exchange": "SSE",
                "industry": "白酒",
                "currency": "CNY",
                "source": "akshare:a_share",
                "updated_at": "2026-10-24T10:00:00",
            },
            {
                "market": "a_share",
                "symbol": "000001",
                "name": "平安银行",
                "exchange": "SZSE",
                "industry": "银行",
                "currency": "CNY",
                "source": "akshare:a_share",
                "updated_at": "2026-10-24T10:00:00",
            },
        ],
        columns=COLUMNS,
    )
    cache = SymbolCache()
    cache._frame = existing
    cache._persist(existing)

    async def fail() -> pd.DataFrame:
        raise TimeoutError("upstream timeout")

    monkeypatch.setattr(cache, "_fetch_a_share", fail)
    result = await cache.refresh([MarketKey.A_SHARE])

    assert result["markets"]["a_share"] == 2
    assert set(cache.load(force=True)["symbol"]) == {"600519", "000001"}
    assert result["market_status"]["a_share"]["state"] == "failed"
    assert "upstream timeout" in result["market_status"]["a_share"]["error"]
    assert cache.stats()["stale"] is True
    assert "upstream timeout" in cache.stats()["last_error"]


async def test_first_source_uses_next_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fail() -> pd.DataFrame:
        raise TimeoutError("upstream timeout")

    async def stable() -> pd.DataFrame:
        return pd.DataFrame([{"symbol": "AAPL", "name": "Apple Inc."}])

    frame, source = await _first_source(
        [("broken", fail), ("stable", stable)],
        min_rows=1,
    )

    assert source == "stable"
    assert frame["symbol"].tolist() == ["AAPL"]


async def test_refresh_records_source_and_preserves_chinese_hk_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    monkeypatch.setattr(settings, "symbols_cache_file", tmp_path / "symbols.parquet")
    existing = pd.DataFrame(
        [
            {
                "market": "hk_stock",
                "symbol": "00700",
                "name": "腾讯控股",
                "exchange": "HKEX",
                "industry": "",
                "currency": "HKD",
                "source": "akshare:hk_stock",
                "updated_at": "2026-10-24T10:00:00",
            }
        ],
        columns=COLUMNS,
    )
    cache = SymbolCache()
    cache._frame = existing
    cache._persist(existing)

    async def stable() -> tuple[pd.DataFrame, str]:
        return (
            pd.DataFrame([{"symbol": "00700", "name": "TENCENT"}]),
            "hkex:list-of-securities",
        )

    monkeypatch.setattr(cache, "_fetch_hk_stock", stable)
    result = await cache.refresh([MarketKey.HK_STOCK])

    cached = cache.load(force=True)
    assert result["market_status"]["hk_stock"]["source"] == "hkex:list-of-securities"
    assert cached.loc[cached["symbol"] == "00700", "source"].item() == "hkex:list-of-securities"
    assert cached.loc[cached["symbol"] == "00700", "name"].item() == "腾讯控股"
