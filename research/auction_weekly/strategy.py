"""Auction-conditioned weekly sector-flow strategy.

Production signal schedule:

* every Monday after the 09:25 opening-auction match;
* select exactly five main-board / ChiNext stocks;
* require the stocks to belong to the five industries with the largest recent
  net capital inflow (amount, not turnover);
* require market cap in (5bn, 50bn), positive PE, and no ST name;
* buy at the auction/open and exit at the final trading-day close of the week.

The platform portfolio runtime is intentionally a reference implementation:
sector-flow snapshots, point-in-time financial data and historical auction
snapshots are produced by ``signal_today.py`` / ``backtest.py``.  This class
keeps the same score contract so the strategy can be opened, versioned and
inspected in the strategy library without silently pretending that OHLCV alone
contains those external filters.
"""

from typing import Any

import numpy as np
import pandas as pd
import talib
from akquant import FloatParam, IntParam, Strategy

COMPONENTS = ("boll", "macd", "ema", "kdj", "adx", "auction")
SCORE_WEIGHTS = {
    "boll": 0.043,
    "macd": 0.159,
    "ema": 0.040,
    "kdj": 0.018,
    "adx": 0.024,
    "auction": 0.716,
}
PARAMS = [
    {
        "name": "top_n",
        "label": "每周股票数",
        "type": "int",
        "default": 5,
        "min": 5,
        "max": 5,
        "description": "需求口径固定为恰好 5 只",
    },
    {
        "name": "sector_lookback",
        "label": "板块净流入窗口",
        "type": "int",
        "default": 5,
        "min": 5,
        "max": 20,
        "description": "按滚动净流入金额取前 5 个板块",
    },
    {
        "name": "boll_weight",
        "label": "布林带权重",
        "type": "float",
        "default": SCORE_WEIGHTS["boll"],
        "min": 0,
        "max": 1,
        "step": 0.001,
    },
    {
        "name": "macd_weight",
        "label": "MACD 权重",
        "type": "float",
        "default": SCORE_WEIGHTS["macd"],
        "min": 0,
        "max": 1,
        "step": 0.001,
    },
    {
        "name": "ema_weight",
        "label": "EMA 权重",
        "type": "float",
        "default": SCORE_WEIGHTS["ema"],
        "min": 0,
        "max": 1,
        "step": 0.001,
    },
    {
        "name": "kdj_weight",
        "label": "KDJ 权重",
        "type": "float",
        "default": SCORE_WEIGHTS["kdj"],
        "min": 0,
        "max": 1,
        "step": 0.001,
    },
    {
        "name": "adx_weight",
        "label": "ADX 权重",
        "type": "float",
        "default": SCORE_WEIGHTS["adx"],
        "min": 0,
        "max": 1,
        "step": 0.001,
    },
    {
        "name": "auction_weight",
        "label": "竞价强度权重",
        "type": "float",
        "default": SCORE_WEIGHTS["auction"],
        "min": 0,
        "max": 1,
        "step": 0.001,
    },
]


def _auction_frame(history: pd.DataFrame, auction_price: float) -> pd.DataFrame:
    previous_close = float(history["close"].iloc[-1])
    return pd.concat(
        [
            history[["open", "high", "low", "close", "volume"]],
            pd.DataFrame(
                {
                    "open": [previous_close],
                    "high": [max(previous_close, auction_price)],
                    "low": [min(previous_close, auction_price)],
                    "close": [auction_price],
                    "volume": [0.0],
                }
            ),
        ],
        ignore_index=True,
    )


def technical_components(history: pd.DataFrame, auction_price: float) -> dict[str, float] | None:
    """Recalculate indicators after appending only the auction price."""
    if len(history) < 80 or not np.isfinite(auction_price) or auction_price <= 0:
        return None
    previous_close = float(history["close"].iloc[-1])
    frame = _auction_frame(history, float(auction_price))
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
    bandwidth = max(float(upper[-1] - middle[-1]), max(auction_price * 1e-4, 1e-8))
    values = {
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
    return values if all(np.isfinite(value) for value in values.values()) else None


def weights_from_params(params: dict[str, Any] | None = None) -> dict[str, float]:
    params = params or {}
    values = {
        component: max(0.0, float(params.get(f"{component}_weight", weight)))
        for component, weight in SCORE_WEIGHTS.items()
    }
    total = sum(values.values())
    if total <= 0:
        raise ValueError("至少需要一个正的技术指标权重")
    return {component: weight / total for component, weight in values.items()}


def rank_and_score(rows: pd.DataFrame, weights: dict[str, float]) -> pd.DataFrame:
    """Rank each component cross-sectionally, then apply the audited weights."""
    scored = rows.copy()
    for component in COMPONENTS:
        scored[f"rank_{component}"] = scored[component].rank(pct=True).fillna(0.0)
    scored["score"] = sum(
        weighted * scored[f"rank_{component}"]
        for component, weighted in weights.items()
    )
    return scored


def select_weekly_five(rows: pd.DataFrame, weights: dict[str, float]) -> pd.DataFrame:
    """Return exactly five unique symbols or raise instead of emitting a short list."""
    candidates = rows.drop_duplicates("symbol").copy()
    if len(candidates) < 5:
        raise ValueError(f"合格股票只有 {len(candidates)} 只，无法输出恰好 5 只")
    scored = rank_and_score(candidates, weights)
    return scored.nlargest(5, "score").reset_index(drop=True)


def _frame(raw: pd.DataFrame) -> pd.DataFrame:
    data = raw.copy()
    if "time" in data:
        data.index = pd.to_datetime(data["time"]).dt.normalize()
    elif "date" in data:
        data.index = pd.to_datetime(data["date"]).dt.normalize()
    else:
        data.index = pd.to_datetime(data.index).normalize()
    return data[~data.index.duplicated(keep="last")].sort_index()


def evaluate_portfolio_weights(
    frames: dict[str, pd.DataFrame],
    market: pd.DataFrame,
    params: dict[str, Any] | None = None,
) -> pd.DataFrame:
    """Reference portfolio implementation for the strategy workspace.

    It applies the technical score at each week's first available opening
    price and holds equal weights through that week.  The production signal
    additionally applies current sector-flow, market-cap, PE and ST filters in
    ``signal_today.py``; those external point-in-time datasets are deliberately
    not invented from K-line data here.
    """
    params = params or {}
    weights = weights_from_params(params)
    normalized = {symbol: _frame(frame) for symbol, frame in frames.items() if not frame.empty}
    all_dates = pd.DatetimeIndex(
        sorted({date for frame in normalized.values() for date in frame.index})
    )
    if all_dates.empty:
        return pd.DataFrame()
    output = pd.DataFrame(
        0.0,
        index=all_dates,
        columns=list(normalized),
    )
    week_groups = pd.Series(all_dates, index=all_dates).groupby(all_dates.to_period("W-FRI"))
    held: dict[str, float] = {}
    for _, group in week_groups:
        dates = pd.DatetimeIndex(group.values)
        signal_date = dates[0]
        rows: list[dict[str, Any]] = []
        for symbol, frame in normalized.items():
            if signal_date not in frame.index:
                continue
            history = frame[frame.index < signal_date].tail(120)
            if len(history) < 80:
                continue
            auction_price = float(frame.loc[signal_date, "open"])
            components = technical_components(history, auction_price)
            if components is not None:
                rows.append({"symbol": symbol, **components})
        held = {}
        if len(rows) >= 5:
            try:
                picks = select_weekly_five(pd.DataFrame(rows), weights)
            except ValueError:
                picks = pd.DataFrame()
            held = {str(symbol): 1.0 / 5.0 for symbol in picks.get("symbol", [])}
        for date in dates:
            for symbol, weight in held.items():
                output.loc[date, symbol] = weight
    return output


def generate_portfolio_weights(frames, market, params):
    """Sandbox-compatible portfolio entry used by migration verification."""
    return evaluate_portfolio_weights(frames, market, params)


class AkQuantStrategy(Strategy):
    """Strategy-library entry for the exact-five weekly auction strategy."""

    top_n = IntParam(5, title="每周股票数", ge=5, le=5)
    sector_lookback = IntParam(5, title="板块净流入窗口", ge=5, le=20)
    boll_weight = FloatParam(SCORE_WEIGHTS["boll"], title="布林带权重", ge=0, le=1)
    macd_weight = FloatParam(SCORE_WEIGHTS["macd"], title="MACD 权重", ge=0, le=1)
    ema_weight = FloatParam(SCORE_WEIGHTS["ema"], title="EMA 权重", ge=0, le=1)
    kdj_weight = FloatParam(SCORE_WEIGHTS["kdj"], title="KDJ 权重", ge=0, le=1)
    adx_weight = FloatParam(SCORE_WEIGHTS["adx"], title="ADX 权重", ge=0, le=1)
    auction_weight = FloatParam(SCORE_WEIGHTS["auction"], title="竞价强度权重", ge=0, le=1)

    @classmethod
    def evaluate_portfolio_weights(cls, frames, market, params):
        return evaluate_portfolio_weights(frames, market, params)
