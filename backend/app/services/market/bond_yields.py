"""China and U.S. Treasury yield curves for the market center."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from io import StringIO
from zoneinfo import ZoneInfo

import pandas as pd
import requests

from app.core.cache import cache
from app.core.logging import logger
from app.schemas.market import (
    BondYieldBar,
    BondYieldCurve,
    BondYieldHistory,
    BondYieldOverview,
    BondYieldPoint,
)
from app.services.market.base import run_blocking

TENORS: tuple[float, ...] = (1.0, 2.0, 3.0, 5.0, 7.0, 10.0, 20.0, 30.0)
SHANGHAI = ZoneInfo("Asia/Shanghai")
US_TREASURY_CSV_URL = (
    "https://home.treasury.gov/resource-center/data-chart-center/"
    "interest-rates/daily-treasury-rates.csv/{year}/all"
    "?type=daily_treasury_yield_curve&field_tdr_date_value={year}"
    "&page&_format=csv"
)


class BondYieldError(RuntimeError):
    """Bond yield data is unavailable or malformed."""


REGION_NAMES = {"cn": "中国", "us": "美国"}


@dataclass(slots=True)
class CurveSnapshot:
    as_of: date
    previous_as_of: date | None
    current: dict[float, float]
    previous: dict[float, float]


def tenor_label(tenor: float) -> str:
    return f"{int(tenor)}Y" if float(tenor).is_integer() else f"{tenor:g}Y"


def sina_yield_symbol(region: str, tenor: int) -> str:
    if region not in REGION_NAMES:
        raise BondYieldError(f"不支持的国债市场：{region}")
    if float(tenor) not in TENORS:
        raise BondYieldError(f"不支持的国债期限：{tenor}Y")
    return f"{REGION_NAMES[region]}{tenor}年期国债"


def curve_points(
    current: dict[float, float],
    previous: dict[float, float],
) -> tuple[list[BondYieldPoint], float | None]:
    points: list[BondYieldPoint] = []
    for tenor in TENORS:
        value = current.get(tenor)
        prior = previous.get(tenor)
        change = (
            round((float(value) - float(prior)) * 100, 2)
            if value is not None and prior is not None
            else None
        )
        points.append(
            BondYieldPoint(
                tenor_years=tenor,
                label=tenor_label(tenor),
                yield_pct=round(float(value), 4) if value is not None else None,
                previous_yield_pct=round(float(prior), 4) if prior is not None else None,
                change_bps=change,
            )
        )
    spread = (
        round((float(current[10.0]) - float(current[2.0])) * 100, 2)
        if current.get(10.0) is not None and current.get(2.0) is not None
        else None
    )
    return points, spread


def _numeric_map(row: pd.Series, columns: dict[float, str]) -> dict[float, float]:
    result: dict[float, float] = {}
    for tenor, column in columns.items():
        try:
            value = float(row[column])
        except (KeyError, TypeError, ValueError):
            continue
        if pd.notna(value):
            result[tenor] = value
    return result


def parse_us_treasury_csv(text: str) -> CurveSnapshot:
    try:
        frame = pd.read_csv(StringIO(text))
    except Exception as exc:  # noqa: BLE001
        raise BondYieldError(f"美国国债收益率 CSV 解析失败：{exc}") from exc
    if "Date" not in frame.columns:
        raise BondYieldError("美国国债收益率 CSV 缺少 Date 字段")
    frame["Date"] = pd.to_datetime(frame["Date"], errors="coerce", format="%m/%d/%Y")
    frame = frame.dropna(subset=["Date"]).sort_values("Date").reset_index(drop=True)
    if len(frame) < 2:
        raise BondYieldError("美国国债收益率不足两个交易日")
    columns = {tenor: f"{int(tenor)} Yr" for tenor in TENORS}
    latest = frame.iloc[-1]
    previous = frame.iloc[-2]
    current = _numeric_map(latest, columns)
    prior = _numeric_map(previous, columns)
    if not current:
        raise BondYieldError("美国国债收益率没有目标期限")
    return CurveSnapshot(
        as_of=latest["Date"].date(),
        previous_as_of=previous["Date"].date(),
        current=current,
        previous=prior,
    )


def parse_china_curve_frame(frame: pd.DataFrame) -> CurveSnapshot:
    required = {"日期", "期限", "到期收益率"}
    if frame.empty or not required.issubset(frame.columns):
        raise BondYieldError("中国国债收益率缺少日期、期限或到期收益率字段")
    data = frame.copy()
    data["日期"] = pd.to_datetime(data["日期"], errors="coerce").dt.date
    data["期限"] = pd.to_numeric(data["期限"], errors="coerce")
    data["到期收益率"] = pd.to_numeric(data["到期收益率"], errors="coerce")
    data = data.dropna(subset=["日期", "期限", "到期收益率"])
    if data.empty:
        raise BondYieldError("中国国债收益率为空")
    dates = sorted(data["日期"].unique(), reverse=True)
    latest = data[data["日期"] == dates[0]]
    previous = data[data["日期"] == dates[1]] if len(dates) > 1 else data.iloc[0:0]

    def mapped(rows: pd.DataFrame) -> dict[float, float]:
        by_tenor = {
            round(float(row["期限"]), 6): float(row["到期收益率"])
            for _, row in rows.iterrows()
        }
        return {tenor: by_tenor[tenor] for tenor in TENORS if tenor in by_tenor}

    current = mapped(latest)
    if not current:
        raise BondYieldError("中国国债收益率没有目标期限")
    return CurveSnapshot(
        as_of=dates[0],
        previous_as_of=dates[1] if len(dates) > 1 else None,
        current=current,
        previous=mapped(previous),
    )


def parse_bond_history_frame(
    frame: pd.DataFrame,
    *,
    region: str,
    tenor: int,
    limit: int,
) -> BondYieldHistory:
    required = {"date", "open", "high", "low", "close"}
    if frame.empty or not required.issubset(frame.columns):
        raise BondYieldError("国债收益率日K数据为空或字段不完整")
    data = frame.copy()
    data["date"] = pd.to_datetime(data["date"], errors="coerce")
    for column in ("open", "high", "low", "close", "volume"):
        if column not in data:
            data[column] = 0.0
        data[column] = pd.to_numeric(data[column], errors="coerce")
    data = (
        data.dropna(subset=["date", "open", "high", "low", "close"])
        .sort_values("date")
        .tail(max(1, limit))
    )
    if data.empty:
        raise BondYieldError("国债收益率日K没有有效数据")
    bars = [
        BondYieldBar(
            time=row["date"].date().isoformat(),
            open=round(float(row["open"]), 6),
            high=round(float(row["high"]), 6),
            low=round(float(row["low"]), 6),
            close=round(float(row["close"]), 6),
            volume=round(float(row.get("volume") or 0.0), 6),
        )
        for _, row in data.iterrows()
    ]
    region_name = REGION_NAMES.get(region)
    if region_name is None:
        raise BondYieldError(f"不支持的国债市场：{region}")
    return BondYieldHistory(
        region=region,
        region_name=region_name,
        name=sina_yield_symbol(region, tenor),
        tenor_years=int(tenor),
        source="新浪财经 · 国债收益率日K",
        as_of=bars[-1].time,
        bars=bars,
    )


def _fetch_china_snapshot() -> CurveSnapshot:
    import akshare as ak  # noqa: PLC0415

    today = datetime.now(SHANGHAI).date()
    frames: list[pd.DataFrame] = []
    errors: list[str] = []
    for offset in range(21):
        current = today - timedelta(days=offset)
        if current.weekday() >= 5:
            continue
        stamp = current.strftime("%Y%m%d")
        try:
            frame = ak.bond_china_close_return(
                symbol="国债",
                period="1",
                start_date=stamp,
                end_date=stamp,
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{current.isoformat()}: {type(exc).__name__}: {exc}")
            continue
        if frame is not None and not frame.empty:
            frames.append(frame)
            if len(frames) == 2:
                break
    if not frames:
        detail = errors[-1] if errors else "最近 21 天无数据"
        raise BondYieldError(f"中国国债收益率获取失败：{detail}")
    combined = pd.concat(frames, ignore_index=True)
    return parse_china_curve_frame(combined)


def _fetch_us_snapshot() -> CurveSnapshot:
    year = datetime.now(SHANGHAI).year
    errors: list[str] = []
    for target_year in (year, year - 1):
        try:
            response = requests.get(
                US_TREASURY_CSV_URL.format(year=target_year),
                headers={
                    "User-Agent": (
                        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                        "quant-platform/0.2"
                    )
                },
                timeout=20,
            )
            response.raise_for_status()
            return parse_us_treasury_csv(response.text)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{target_year}: {type(exc).__name__}: {exc}")
    raise BondYieldError("美国国债收益率获取失败：" + "；".join(errors))


def _fetch_bond_history(region: str, tenor: int, limit: int) -> BondYieldHistory:
    import akshare as ak  # noqa: PLC0415

    symbol = sina_yield_symbol(region, tenor)
    function = ak.bond_gb_zh_sina if region == "cn" else ak.bond_gb_us_sina
    try:
        frame = function(symbol=symbol)
    except Exception as exc:  # noqa: BLE001
        raise BondYieldError(f"国债收益率日K获取失败：{type(exc).__name__}: {exc}") from exc
    return parse_bond_history_frame(
        frame,
        region=region,
        tenor=tenor,
        limit=limit,
    )


async def load_china_snapshot() -> CurveSnapshot:
    return await run_blocking(_fetch_china_snapshot, timeout=60)


async def load_us_snapshot() -> CurveSnapshot:
    return await run_blocking(_fetch_us_snapshot, timeout=30)


def _curve(
    *,
    region: str,
    name: str,
    currency: str,
    source: str,
    snapshot: CurveSnapshot,
) -> BondYieldCurve:
    points, spread = curve_points(snapshot.current, snapshot.previous)
    return BondYieldCurve(
        region=region,
        name=name,
        currency=currency,
        as_of=snapshot.as_of.isoformat(),
        previous_as_of=(
            snapshot.previous_as_of.isoformat()
            if snapshot.previous_as_of is not None
            else ""
        ),
        source=source,
        status="ready",
        points=points,
        spread_2s10s_bps=spread,
    )


class BondYieldService:
    def __init__(
        self,
        china_loader: Callable[[], Awaitable[CurveSnapshot]] = load_china_snapshot,
        us_loader: Callable[[], Awaitable[CurveSnapshot]] = load_us_snapshot,
    ) -> None:
        self.china_loader = china_loader
        self.us_loader = us_loader

    async def _build(self) -> BondYieldOverview:
        outcomes = await asyncio.gather(
            self.china_loader(),
            self.us_loader(),
            return_exceptions=True,
        )
        definitions = (
            (
                outcomes[0],
                "cn",
                "中国国债",
                "CNY",
                "中国货币网 · 中债国债收益率曲线",
                "中国",
            ),
            (
                outcomes[1],
                "us",
                "美国国债",
                "USD",
                "U.S. Department of the Treasury",
                "美国",
            ),
        )
        curves: list[BondYieldCurve] = []
        warnings: list[str] = []
        for outcome, region, name, currency, source, label in definitions:
            if isinstance(outcome, BaseException):
                message = str(outcome)
                logger.warning("{}国债收益率获取失败：{}", label, message)
                curves.append(
                    BondYieldCurve(
                        region=region,
                        name=name,
                        currency=currency,
                        as_of="",
                        source=source,
                        status="unavailable",
                        error=message,
                    )
                )
                warnings.append(f"{label}国债收益率获取失败：{message}")
                continue
            curves.append(
                _curve(
                    region=region,
                    name=name,
                    currency=currency,
                    source=source,
                    snapshot=outcome,
                )
            )
        return BondYieldOverview(
            generated_at=datetime.now(SHANGHAI).isoformat(timespec="seconds"),
            tenors=list(TENORS),
            curves=curves,
            warnings=warnings,
        )

    async def overview(self) -> BondYieldOverview:
        key = cache.make_key("market:bond-yields")
        return await cache.get_or_set(
            key,
            ttl=300,
            factory=self._build,
            stale_ttl=1800,
            tags={"market:bond-yields"},
        )

    async def history(
        self,
        region: str,
        tenor: int,
        limit: int = 1000,
    ) -> BondYieldHistory:
        sina_yield_symbol(region, tenor)
        effective_limit = max(30, min(int(limit), 1000))
        key = cache.make_key(
            "market:bond-history",
            region=region,
            tenor=tenor,
            limit=effective_limit,
        )

        async def factory() -> BondYieldHistory:
            return await run_blocking(
                _fetch_bond_history,
                region,
                tenor,
                effective_limit,
                timeout=30,
            )

        return await cache.get_or_set(
            key,
            ttl=300,
            factory=factory,
            stale_ttl=1800,
            tags={f"market:bond-history:{region}:{tenor}"},
        )


bond_yield_service = BondYieldService()
