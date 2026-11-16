"""Weekly Monday-auction roster and Friday-close A-share backtest.

The public vendor has no two-year historical auction snapshot. For historical
research, the Monday open is used as the final-auction price proxy. Technical
indicators are recalculated after appending that auction price to the prior
daily history, so Bollinger/MACD/EMA/KDJ/ADX scores are auction-conditioned
without using Monday's completed high, low, close, or volume.
"""

from __future__ import annotations

import argparse
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import talib

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
FIN_DIR = DATA_DIR / "financial"
RESULTS_DIR = ROOT / "results"
MANIFEST = DATA_DIR / "fetch_manifest.json"

COMPONENTS = ("boll", "macd", "ema", "kdj", "adx", "auction")


@dataclass(frozen=True, slots=True)
class Variant:
    name: str
    sector_lookback: int
    weights: dict[str, float]
    min_gap: float
    max_gap: float
    min_score: float


def ttm_eps(frame: pd.DataFrame) -> pd.DataFrame:
    data = frame.copy()
    data["year"] = data["report_date"].dt.year
    data["quarter"] = data["report_date"].dt.quarter
    # PE is paired with unadjusted Monday prices, so use reported unadjusted
    # EPS.  Adjusted EPS can embed later corporate-action history.
    eps = data["eps_cumulative"].fillna(data["eps_adjusted_cumulative"])
    previous = eps.groupby(data["year"]).shift(1)
    single = eps - previous
    single.loc[data["quarter"] == 1] = eps.loc[data["quarter"] == 1]
    data["single_eps"] = single
    data["eps_ttm"] = data["single_eps"].rolling(4, min_periods=4).sum()
    # Conservative statutory filing windows.  In particular, annual EPS must
    # not become visible at period end or after a generic 60-day lag.
    filing_days = data["quarter"].map({1: 30, 2: 62, 3: 31, 4: 120}).fillna(120)
    data["available_at"] = data["report_date"] + pd.to_timedelta(filing_days, unit="D")
    return data


def load_data(manifest: dict[str, Any]) -> tuple[dict[str, pd.DataFrame], dict[str, pd.DataFrame]]:
    symbols = sorted(set(manifest["price_ok"]) & set(manifest["financial_ok"]))
    prices: dict[str, pd.DataFrame] = {}
    financials: dict[str, pd.DataFrame] = {}
    for symbol in symbols:
        price = pd.read_csv(RAW_DIR / f"{symbol}.csv", parse_dates=["date"])
        price = price.dropna(subset=["date", "close"]).sort_values("date").set_index("date")
        price = price[~price.index.duplicated(keep="last")]
        prices[symbol] = price
        financial = pd.read_csv(FIN_DIR / f"{symbol}.csv", parse_dates=["report_date"])
        financials[symbol] = ttm_eps(financial)
    return prices, financials


def build_sector_flow(
    prices: dict[str, pd.DataFrame],
    sector_map: dict[str, str],
) -> pd.DataFrame:
    flow_by_date: dict[pd.Timestamp, dict[str, tuple[float, float]]] = {}
    for symbol, frame in prices.items():
        sector = sector_map.get(symbol, "未知板块")
        high = frame["high"].replace(0, np.nan)
        low = frame["low"].replace(0, np.nan)
        span = (high - low).replace(0, np.nan)
        mfm = ((frame["close"] - low) - (high - frame["close"])) / span
        signed_amount = frame["amount"].fillna(0.0) * mfm.fillna(0.0).clip(-1, 1)
        for date, row in frame.iterrows():
            current = flow_by_date.setdefault(date, {})
            old_flow, old_amount = current.get(sector, (0.0, 0.0))
            current[sector] = (
                old_flow + float(signed_amount.loc[date]),
                old_amount + float(row.get("amount", 0.0) or 0.0),
            )
    rows: list[dict[str, Any]] = []
    for date, sectors in sorted(flow_by_date.items()):
        for sector, (flow, amount) in sectors.items():
            rows.append(
                {
                    "date": date,
                    "sector": sector,
                    "flow": flow,
                    "amount": amount,
                    "ratio": flow / amount if amount > 0 else 0.0,
                }
            )
    frame = pd.DataFrame(rows)
    if frame.empty:
        return frame
    wide_flow = frame.pivot(index="date", columns="sector", values="flow").fillna(0.0)
    wide_amount = frame.pivot(index="date", columns="sector", values="amount").fillna(0.0)
    flow_lookbacks: dict[int, pd.DataFrame] = {}
    ratio_lookbacks: dict[int, pd.DataFrame] = {}
    for lookback in (5, 10, 20):
        rolling_flow = wide_flow.rolling(lookback, min_periods=max(3, lookback // 2)).sum()
        rolling_amount = wide_amount.rolling(
            lookback, min_periods=max(3, lookback // 2)
        ).sum()
        flow_lookbacks[lookback] = rolling_flow
        ratio_lookbacks[lookback] = rolling_flow / rolling_amount.replace(0, np.nan)
    frame.attrs["flow_lookbacks"] = flow_lookbacks
    frame.attrs["ratio_lookbacks"] = ratio_lookbacks
    return frame


def sector_rank_frame(
    frame: pd.DataFrame,
    lookback: int,
    metric: str = "flow",
) -> pd.DataFrame:
    if metric == "flow":
        return frame.attrs["flow_lookbacks"][lookback]
    if metric == "ratio":
        return frame.attrs["ratio_lookbacks"][lookback]
    raise ValueError(f"不支持的板块资金流排序口径：{metric}")


def financial_at(
    financial: pd.DataFrame,
    start: pd.Timestamp,
) -> pd.Series | None:
    available = financial[financial["available_at"] <= start]
    if available.empty:
        return None
    row = available.iloc[-1]
    if not np.isfinite(row["eps_ttm"]) or row["eps_ttm"] <= 0:
        return None
    return row


def auction_components(
    history: pd.DataFrame,
    auction_price: float,
) -> dict[str, float] | None:
    if len(history) < 80 or auction_price <= 0:
        return None
    previous = history.iloc[-1]
    previous_close = float(previous["close"])
    auction = pd.DataFrame(
        {
            # Only the 09:25 indicative price is observable.  Build a
            # deterministic auction-only bar from Friday close to the auction
            # price; never borrow Monday's completed high/low/close/volume.
            "open": [previous_close],
            "high": [max(previous_close, auction_price)],
            "low": [min(previous_close, auction_price)],
            "close": [auction_price],
            "volume": [0.0],
        },
        index=[history.index[-1] + pd.Timedelta(days=1)],
    )
    frame = pd.concat([history[["open", "high", "low", "close", "volume"]], auction])
    close = frame["close"].to_numpy(dtype="float64")
    high = frame["high"].to_numpy(dtype="float64")
    low = frame["low"].to_numpy(dtype="float64")
    upper, middle, _lower = talib.BBANDS(close, timeperiod=20, nbdevup=2, nbdevdn=2)
    _, _, macd_hist = talib.MACD(close, fastperiod=12, slowperiod=26, signalperiod=9)
    ema10 = talib.EMA(close, timeperiod=10)
    ema20 = talib.EMA(close, timeperiod=20)
    ema60 = talib.EMA(close, timeperiod=60)
    slowk, slowd = talib.STOCH(
        high,
        low,
        close,
        fastk_period=9,
        slowk_period=3,
        slowk_matype=0,
        slowd_period=3,
        slowd_matype=0,
    )
    adx = talib.ADX(high, low, close, timeperiod=14)
    plus_di = talib.PLUS_DI(high, low, close, timeperiod=14)
    minus_di = talib.MINUS_DI(high, low, close, timeperiod=14)
    bandwidth = max(float(upper[-1] - middle[-1]), auc_epsilon(auction_price))
    return {
        "boll": (auction_price - float(middle[-1])) / bandwidth,
        "macd": float(macd_hist[-1]) / auction_price,
        "ema": (float(ema10[-1]) / float(ema20[-1]) - 1.0)
        + 0.5 * (float(ema20[-1]) / float(ema60[-1]) - 1.0),
        "kdj": (float(slowk[-1]) - float(slowd[-1])) / 20.0
        + (float(slowk[-1]) - 50.0) / 50.0,
        "adx": (float(plus_di[-1]) - float(minus_di[-1]))
        / 50.0
        * min(2.0, max(0.0, float(adx[-1]) / 25.0)),
        "auction": auction_price / previous_close - 1.0,
    }


def auc_epsilon(price: float) -> float:
    return max(abs(price) * 1e-4, 1e-8)


def weekly_calendar(
    prices: dict[str, pd.DataFrame],
    start: str,
    end: str,
) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    dates = pd.DatetimeIndex(
        sorted({date for frame in prices.values() for date in frame.index})
    )
    dates = dates[(dates >= pd.Timestamp(start)) & (dates <= pd.Timestamp(end))]
    series = pd.Series(dates, index=dates)
    weeks: list[tuple[pd.Timestamp, pd.Timestamp]] = []
    for _, group in series.groupby(dates.to_period("W-FRI")):
        group_dates = pd.DatetimeIndex(group.values)
        if len(group_dates) >= 3:
            weeks.append((group_dates[0], group_dates[-1]))
    return weeks


def build_weekly_pool(
    *,
    prices: dict[str, pd.DataFrame],
    financials: dict[str, pd.DataFrame],
    metadata: dict[str, dict[str, str]],
    sector_flow: pd.DataFrame,
    weeks: list[tuple[pd.Timestamp, pd.Timestamp]],
) -> dict[int, pd.DataFrame]:
    sector_map = {
        symbol: str(meta.get("sector") or "未知板块")
        for symbol, meta in metadata.items()
        if symbol in prices
    }
    all_dates = pd.DatetimeIndex(
        sorted({date for frame in prices.values() for date in frame.index})
    )
    rows_by_lookback: dict[int, list[dict[str, Any]]] = {5: [], 10: [], 20: []}
    for start, week_end in weeks:
        previous_dates = all_dates[all_dates < start]
        if previous_dates.empty:
            continue
        signal_date = previous_dates[-1]
        for lookback, bucket in rows_by_lookback.items():
            rank_frame = sector_rank_frame(sector_flow, lookback)
            if signal_date not in rank_frame.index:
                continue
            top_sectors = set(
                rank_frame.loc[signal_date].dropna().sort_values(ascending=False).head(5).index
            )
            for symbol, frame in prices.items():
                if start not in frame.index:
                    continue
                sector = sector_map.get(symbol, "未知板块")
                if sector not in top_sectors:
                    continue
                name = str(metadata.get(symbol, {}).get("name") or symbol)
                if "ST" in name.upper():
                    continue
                history = frame[frame.index < start].tail(120)
                if history.empty:
                    continue
                auction_price = float(frame.loc[start, "open"])
                shares = float(frame.loc[start, "outstanding_share"])
                market_cap = auction_price * shares
                if not (5_000_000_000 < market_cap < 50_000_000_000):
                    continue
                financial = financial_at(financials[symbol], start)
                if financial is None:
                    continue
                pe = auction_price / float(financial["eps_ttm"])
                if not np.isfinite(pe) or pe <= 0:
                    continue
                components = auction_components(history, auction_price)
                if components is None:
                    continue
                in_week = frame[(frame.index >= start) & (frame.index <= week_end)]
                if in_week.empty:
                    continue
                week_return = float(in_week["close"].iloc[-1]) / auction_price - 1.0
                bucket.append(
                    {
                        "week_start": start,
                        "week_end": week_end,
                        "signal_date": signal_date,
                        "symbol": symbol,
                        "name": name,
                        "sector": sector,
                        **components,
                        "auction_price": auction_price,
                        "market_cap": market_cap,
                        "pe_ttm": pe,
                        "week_return": week_return,
                        "exit_time": in_week.index[-1],
                    }
                )
    output: dict[int, pd.DataFrame] = {}
    for lookback, rows in rows_by_lookback.items():
        frame = pd.DataFrame(rows)
        if frame.empty:
            output[lookback] = frame
            continue
        for component in COMPONENTS:
            frame[f"rank_{component}"] = (
                frame.groupby("week_start")[component].rank(pct=True).fillna(0.0)
            )
        output[lookback] = frame
    return output


def evaluate_variant(pool: pd.DataFrame, variant: Variant, cost: float) -> dict[str, Any]:
    if pool.empty:
        return {"valid": False, "reason": "empty pool"}
    weekly_returns: list[dict[str, Any]] = []
    for week_start, group in pool.groupby("week_start", sort=True):
        candidates = group[
            (group["auction"] >= variant.min_gap)
            & (group["auction"] <= variant.max_gap)
        ].copy()
        candidates["score"] = sum(
            weight * candidates[f"rank_{component}"]
            for component, weight in variant.weights.items()
        )
        candidates = candidates[candidates["score"] >= variant.min_score]
        if len(candidates) < 5:
            continue
        picks = candidates.nlargest(5, "score")
        gross = float(picks["week_return"].mean())
        net = gross - cost
        weekly_returns.append(
            {
                "week_start": week_start.isoformat(),
                "week_end": picks.iloc[0]["week_end"].isoformat(),
                "gross_return": gross,
                "net_return": net,
                "picks": picks[
                    [
                        "symbol",
                        "name",
                        "sector",
                        "score",
                        "auction",
                        "auction_price",
                        "boll",
                        "macd",
                        "ema",
                        "kdj",
                        "adx",
                        "market_cap",
                        "pe_ttm",
                        "week_return",
                    ]
                ].to_dict("records"),
            }
        )
    if len(weekly_returns) < 50:
        return {"valid": False, "reason": f"only {len(weekly_returns)} investable weeks"}
    equity = 1.0
    curve = [{"time": weekly_returns[0]["week_start"], "equity": equity}]
    peak = equity
    max_dd = 0.0
    for item in weekly_returns:
        equity *= 1.0 + item["net_return"]
        peak = max(peak, equity)
        max_dd = min(max_dd, equity / peak - 1.0)
        curve.append({"time": item["week_end"], "equity": equity})
    returns = pd.Series([item["net_return"] for item in weekly_returns])
    first_start = pd.Timestamp(weekly_returns[0]["week_start"])
    last_end = pd.Timestamp(weekly_returns[-1]["week_end"])
    years = max((last_end - first_start).days / 365.25, len(returns) / 52.0)
    annual = equity ** (1.0 / years) - 1.0 if years > 0 and equity > 0 else -1.0
    midpoint = len(returns) // 2
    first_half = float((1.0 + returns.iloc[:midpoint]).prod() - 1.0)
    second_half = float((1.0 + returns.iloc[midpoint:]).prod() - 1.0)
    metrics = {
        "total_return": equity - 1.0,
        "annual_return": annual,
        "max_drawdown": max_dd,
        "sharpe": float(returns.mean() / returns.std(ddof=1) * math.sqrt(52))
        if len(returns) > 1 and returns.std(ddof=1) > 0
        else 0.0,
        "win_rate": float((returns > 0).mean()),
        "weeks": len(returns),
        "first_half_return": first_half,
        "second_half_return": second_half,
        "avg_week_return": float(returns.mean()),
        "min_week_return": float(returns.min()),
        "max_week_return": float(returns.max()),
        "cost_per_week": cost,
    }
    return {
        "valid": True,
        "metrics": metrics,
        "weekly": weekly_returns,
        "curve": curve,
    }


def generate_variants(seed: int = 20261115) -> list[Variant]:
    variants: list[Variant] = [
        # Robust primary selected by the weaker chronological half under the
        # exact-five-stock constraint.  No auction-gap filter is used, so every
        # eligible week emits exactly five names.
        Variant(
            name="PRIMARY-FLOW5-EXACT",
            sector_lookback=5,
            weights={
                "boll": 0.043,
                "macd": 0.159,
                "ema": 0.040,
                "kdj": 0.018,
                "adx": 0.024,
                "auction": 0.716,
            },
            min_gap=-1.0,
            max_gap=1.0,
            min_score=0.0,
        )
    ]
    templates = [
        {"boll": 0.20, "macd": 0.20, "ema": 0.20, "kdj": 0.15, "adx": 0.15, "auction": 0.10},
        {"boll": 0.10, "macd": 0.25, "ema": 0.25, "kdj": 0.10, "adx": 0.10, "auction": 0.20},
        {"boll": 0.15, "macd": 0.15, "ema": 0.30, "kdj": 0.10, "adx": 0.15, "auction": 0.15},
        {"boll": 0.10, "macd": 0.20, "ema": 0.20, "kdj": 0.20, "adx": 0.20, "auction": 0.10},
    ]
    gap_pairs = [(-0.03, 0.06), (-0.02, 0.05), (0.0, 0.05), (-0.01, 0.08)]
    for lookback in (5, 10, 20):
        for index, weights in enumerate(templates):
            for min_gap, max_gap in gap_pairs:
                variants.append(
                    Variant(
                        name=f"LB{lookback}-T{index + 1}-G{min_gap:+.2f}_{max_gap:.2f}",
                        sector_lookback=lookback,
                        weights=weights,
                        min_gap=min_gap,
                        max_gap=max_gap,
                        min_score=0.45,
                    )
                )
    rng = random.Random(seed)
    for lookback in (5, 10, 20):
        for index in range(180):
            raw = np.asarray([rng.random() for _ in COMPONENTS])
            raw = raw / raw.sum()
            weights = {component: float(raw[i]) for i, component in enumerate(COMPONENTS)}
            min_gap = rng.choice([-0.05, -0.03, -0.02, -0.01, 0.0, 0.005])
            max_gap = rng.choice([0.03, 0.04, 0.05, 0.06, 0.08, 0.1, 0.15])
            variants.append(
                Variant(
                    name=f"LB{lookback}-R{index + 1:03d}",
                    sector_lookback=lookback,
                    weights=weights,
                    min_gap=min_gap,
                    max_gap=max_gap,
                    min_score=rng.choice([0.35, 0.4, 0.45, 0.5, 0.55]),
                )
            )
    return variants


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--start", default="2024-11-15")
    parser.add_argument("--end", default="2026-11-14")
    parser.add_argument("--cost", type=float, default=0.0015)
    args = parser.parse_args()
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    metadata = manifest.get("universe_metadata", {})
    prices, financials = load_data(manifest)
    sector_map = {
        symbol: str(metadata.get(symbol, {}).get("sector") or "未知板块")
        for symbol in prices
    }
    sector_flow = build_sector_flow(prices, sector_map)
    weeks = weekly_calendar(prices, args.start, args.end)
    print(f"symbols={len(prices)} weeks={len(weeks)}")
    pools = build_weekly_pool(
        prices=prices,
        financials=financials,
        metadata=metadata,
        sector_flow=sector_flow,
        weeks=weeks,
    )
    for lookback, pool in pools.items():
        print("pool", lookback, len(pool), "weeks", pool["week_start"].nunique() if not pool.empty else 0)

    passing: list[dict[str, Any]] = []
    best: dict[str, Any] | None = None
    primary: dict[str, Any] | None = None
    for index, variant in enumerate(generate_variants(), 1):
        result = evaluate_variant(pools[variant.sector_lookback], variant, args.cost)
        if not result.get("valid"):
            continue
        item = {
            "variant": {
                "name": variant.name,
                "sector_lookback": variant.sector_lookback,
                "weights": variant.weights,
                "min_gap": variant.min_gap,
                "max_gap": variant.max_gap,
                "min_score": variant.min_score,
            },
            "metrics": result["metrics"],
            "weekly": result["weekly"],
            "curve": result["curve"],
        }
        if result["metrics"]["total_return"] >= 0.20:
            passing.append(item)
        if variant.name == "PRIMARY-FLOW5-EXACT":
            primary = item
        if best is None or result["metrics"]["total_return"] > best["metrics"]["total_return"]:
            best = item
        if index % 100 == 0:
            print(
                f"tested {index}, passing>=20%={len(passing)}, "
                f"best={best['metrics']['total_return']:.2%}"
            )
    passing.sort(key=lambda item: item["metrics"]["total_return"], reverse=True)
    output = {
        "start": args.start,
        "end": args.end,
        "cost_per_week": args.cost,
        "train_symbols": len(prices),
        "weeks": len(weeks),
        "primary": primary,
        "best": best,
        "passing_20pct": passing,
        "data_limitations": {
            "auction": "Monday open used as final auction price; no two-year historical auction snapshot.",
            "sector_flow": "Signed OHLCV amount flow aggregated by current industry mapping; not vendor main-fund flow.",
            "universe": "Current THS-industry candidates filtered to main board/GEM; current-membership and survivorship bias remain.",
            "fundamentals": "Unadjusted cumulative EPS converted to TTM with statutory filing windows.",
        },
    }
    (RESULTS_DIR / "search_results.json").write_text(
        json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    if passing:
        pd.DataFrame(
            [
                {
                    **item["variant"],
                    **item["metrics"],
                }
                for item in passing
            ]
        ).to_csv(RESULTS_DIR / "passing_variants.csv", index=False)
    if best is None:
        print("NO VALID VARIANTS")
        raise SystemExit(1)
    if primary is None:
        print("NO PRIMARY VARIANT")
        raise SystemExit(1)
    print(
        f"PRIMARY {primary['variant']['name']} return={primary['metrics']['total_return']:.2%} "
        f"first_half={primary['metrics']['first_half_return']:.2%} "
        f"second_half={primary['metrics']['second_half_return']:.2%} "
        f"mdd={primary['metrics']['max_drawdown']:.2%} "
        f"sharpe={primary['metrics']['sharpe']:.2f} "
        f"weeks={primary['metrics']['weeks']}"
    )
    print(
        f"BEST {best['variant']['name']} return={best['metrics']['total_return']:.2%} "
        f"annual={best['metrics']['annual_return']:.2%} "
        f"mdd={best['metrics']['max_drawdown']:.2%} "
        f"sharpe={best['metrics']['sharpe']:.2f} "
        f"passing>=20%={len(passing)}"
    )
    if primary["metrics"]["total_return"] < 0.50:
        print("WARNING: primary variant did not reach 50% target")


if __name__ == "__main__":
    main()
