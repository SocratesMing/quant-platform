"""尾盘买入、次日早盘卖出的 A 股日线近似回测与参数搜索。

口径说明（重要）：
* 平台只提供日线组合撮合，无法还原 14:05 / 10:00 的分钟级成交。
* 本脚本用「T 日收盘价」代理 14:05 尾盘价，用「T+1 开盘价」代理 10:00 早盘价。
  这对策略是偏乐观的近似：尾盘价通常略低于收盘价，早盘价通常略高于 10:00 价。
* 因此所有收益都按日线代理计算，并在报告中明确标注，不能当作分钟级实盘精度。

规则：
1. 股票池：主板 + 创业板（排除科创板 688/689、北交所 4/8/92），排除 ST / 退市名称。
2. 排除当日涨停 / 跌停 / 一字板：收盘价不得贴近涨跌停价，high > low。
3. 量价与指标过滤：量比、收盘位置、5 日动量、RSI6、MACD、MA 趋势、ATR、成交额。
4. 横截面打分取前 N 只等权买入；T 收盘买、T+1 开盘卖；T+1 开盘跌停则顺延。
5. 成本：双边佣金 3bp + 卖出印花税 5bp + 双边滑点 2bp ≈ 15bp 单次往返。
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import talib

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parents[1]
PRICE_DIR = REPO / "research" / "auction_weekly" / "data" / "raw"
QFQ_DIR = ROOT / "data" / "qfq"
SYMBOL_FILE = REPO / "backend" / "data" / "cache" / "symbols.parquet"
BENCHMARK_FILE = REPO / "backend" / "data" / "store" / "a_share" / "000300" / "1d" / "unknown.parquet"
RESULT_DIR = ROOT / "results"

ALLOWED_PREFIXES = ("600", "601", "603", "605", "000", "001", "002", "003", "300", "301")
SHANGHAI = ZoneInfo("Asia/Shanghai")

# 回测窗口：数据从 2024-07-01 开始，前 60 个交易日仅用于指标预热。
FULL_START = pd.Timestamp("2024-11-18")
TRAIN_END = pd.Timestamp("2025-11-17")
VALID_START = pd.Timestamp("2025-11-18")

ROUND_TRIP_COST = 0.0015


@dataclass(frozen=True)
class Variant:
    top_n: int = 3
    vol_ratio_min: float = 1.1
    close_pos_min: float = 0.6
    rsi_min: float = 50.0
    rsi_max: float = 78.0
    mom5_min: float = 0.0
    mom5_max: float = 0.12
    min_amount: float = 5e7
    trend_mode: int = 0
    min_score: float = 0.55
    market_filter: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "top_n": self.top_n,
            "vol_ratio_min": self.vol_ratio_min,
            "close_pos_min": self.close_pos_min,
            "rsi_min": self.rsi_min,
            "rsi_max": self.rsi_max,
            "mom5_min": self.mom5_min,
            "mom5_max": self.mom5_max,
            "min_amount": self.min_amount,
            "trend_mode": self.trend_mode,
            "min_score": self.min_score,
            "market_filter": self.market_filter,
        }


@dataclass
class Panel:
    dates: pd.DatetimeIndex
    symbols: list[str]
    names: dict[str, str]
    has_bar: np.ndarray
    close: np.ndarray
    open_raw: np.ndarray
    high: np.ndarray
    low: np.ndarray
    volume: np.ndarray
    amount: np.ndarray
    limit_pct: np.ndarray
    indicators: dict[str, np.ndarray]
    trade_return: np.ndarray
    benchmark_ok: np.ndarray
    excluded_st: int = 0


def _is_st(name: str) -> bool:
    text = str(name).upper().replace(" ", "")
    return "ST" in text or "退" in text


def _limit_pct(symbol: str) -> float:
    return 0.20 if symbol.startswith(("300", "301")) else 0.10


def load_panel() -> Panel:
    if not PRICE_DIR.exists():
        raise RuntimeError(f"缺少日线数据目录：{PRICE_DIR}")
    names: dict[str, str] = {}
    if SYMBOL_FILE.exists():
        frame = pd.read_parquet(SYMBOL_FILE)
        frame = frame[frame["market"] == "a_share"]
        names = dict(zip(frame["symbol"].astype(str), frame["name"].astype(str), strict=False))

    series: dict[str, pd.DataFrame] = {}
    excluded_st: list[str] = []
    for path in sorted(PRICE_DIR.glob("*.csv")):
        symbol = path.stem
        if not symbol.startswith(ALLOWED_PREFIXES):
            continue
        if _is_st(names.get(symbol, "")):
            excluded_st.append(symbol)
            continue
        # 收益计算必须用前复权价；缺失时才退回未复权数据。
        qfq_path = QFQ_DIR / f"{symbol}.csv"
        frame = pd.read_csv(qfq_path if qfq_path.exists() else path)
        frame["date"] = pd.to_datetime(frame["date"])
        frame = (
            frame.dropna(subset=["date", "close"])
            .drop_duplicates("date")
            .set_index("date")
            .sort_index()
        )
        keep = ["open", "high", "low", "close", "volume", "amount"]
        if not set(keep).issubset(frame.columns):
            continue
        series[symbol] = frame[keep].astype("float64")

    if not series:
        raise RuntimeError("没有可用的日线数据")

    dates = pd.DatetimeIndex(
        sorted(set().union(*(set(frame.index) for frame in series.values())))
    )
    symbols = sorted(series)
    rows, cols = len(dates), len(symbols)

    close_raw = np.full((rows, cols), np.nan)
    open_raw = np.full((rows, cols), np.nan)
    high = np.full((rows, cols), np.nan)
    low = np.full((rows, cols), np.nan)
    volume = np.zeros((rows, cols))
    amount = np.zeros((rows, cols))
    for col, symbol in enumerate(symbols):
        frame = series[symbol].reindex(dates)
        close_raw[:, col] = frame["close"].to_numpy()
        open_raw[:, col] = frame["open"].to_numpy()
        high[:, col] = frame["high"].to_numpy()
        low[:, col] = frame["low"].to_numpy()
        volume[:, col] = np.nan_to_num(frame["volume"].to_numpy(), nan=0.0)
        amount[:, col] = np.nan_to_num(frame["amount"].to_numpy(), nan=0.0)

    has_bar = ~np.isnan(close_raw)
    close = pd.DataFrame(close_raw).ffill().to_numpy()
    high = np.where(np.isnan(high), close, high)
    low = np.where(np.isnan(low), close, low)
    limit_pct = np.array([_limit_pct(symbol) for symbol in symbols])[None, :]
    prev_close = np.vstack([close[:1], close[:-1]])

    indicators: dict[str, np.ndarray] = {}
    for col in range(cols):
        c = close[:, col]
        h = high[:, col]
        lo = low[:, col]
        v = volume[:, col]
        macd, _signal, hist = talib.MACD(c, 12, 26, 9)
        ma5 = talib.SMA(c, 5)
        ma10 = talib.SMA(c, 10)
        ma20 = talib.SMA(c, 20)
        ma60 = talib.SMA(c, 60)
        rsi6 = talib.RSI(c, 6)
        atr = talib.ATR(h, lo, c, 14)
        vol_ma5 = talib.SMA(v, 5)
        indicators.setdefault("macd_hist", np.full((rows, cols), np.nan))[:, col] = hist / np.where(c > 0, c, np.nan)
        indicators.setdefault("ma5", np.full((rows, cols), np.nan))[:, col] = ma5
        indicators.setdefault("ma10", np.full((rows, cols), np.nan))[:, col] = ma10
        indicators.setdefault("ma20", np.full((rows, cols), np.nan))[:, col] = ma20
        indicators.setdefault("ma60", np.full((rows, cols), np.nan))[:, col] = ma60
        indicators.setdefault("rsi6", np.full((rows, cols), np.nan))[:, col] = rsi6
        indicators.setdefault("atr_pct", np.full((rows, cols), np.nan))[:, col] = atr / np.where(c > 0, c, np.nan)
        vol_ratio = v / np.where(vol_ma5 > 0, vol_ma5, np.nan)
        indicators.setdefault("vol_ratio", np.full((rows, cols), np.nan))[:, col] = vol_ratio

    indicators["close_pos"] = np.where(
        high > low, (close - low) / np.where(high > low, high - low, np.nan), 0.5
    )
    indicators["mom5"] = close / np.where(
        np.vstack([np.full((5, cols), np.nan), close[:-5]]) > 0,
        np.vstack([np.full((5, cols), np.nan), close[:-5]]),
        np.nan,
    ) - 1.0
    indicators["ma20_dev"] = close / np.where(indicators["ma20"] > 0, indicators["ma20"], np.nan) - 1.0
    indicators["trend_a"] = (
        (close > indicators["ma5"])
        & (indicators["ma5"] > indicators["ma10"])
        & (close > indicators["ma20"])
    )
    indicators["trend_b"] = (close > indicators["ma20"]) & (indicators["ma20"] > indicators["ma60"])

    limit_up = np.round(prev_close * (1 + limit_pct), 2)
    limit_down = np.round(prev_close * (1 - limit_pct), 2)
    not_limit = (close < limit_up - 0.004) & (close > limit_down + 0.004) & (high > low)
    indicators["not_limit"] = not_limit

    bench_ok = _benchmark_regime(dates)
    trade_return = _trade_returns(close, open_raw, has_bar, limit_pct)

    return Panel(
        dates=dates,
        symbols=symbols,
        names={symbol: names.get(symbol, symbol) for symbol in symbols},
        has_bar=has_bar,
        close=close,
        open_raw=open_raw,
        high=high,
        low=low,
        volume=volume,
        amount=amount,
        limit_pct=np.repeat(limit_pct, rows, axis=0),
        indicators=indicators,
        trade_return=trade_return,
        benchmark_ok=bench_ok,
        excluded_st=len(excluded_st),
    )


def _benchmark_regime(dates: pd.DatetimeIndex) -> np.ndarray:
    """沪深300 收盘在 MA20 上方才允许开仓；数据缺失时用等权代理。"""
    if BENCHMARK_FILE.exists():
        frame = pd.read_parquet(BENCHMARK_FILE)
        frame["time"] = pd.to_datetime(frame["time"])
        frame = frame.drop_duplicates("time").set_index("time").sort_index()
        close = frame["close"].reindex(dates).ffill().to_numpy(dtype="float64")
    else:
        close = np.ones(len(dates), dtype="float64")
    ma20 = talib.SMA(close, timeperiod=20)
    regime = close > ma20
    regime[np.isnan(ma20)] = False
    return regime


def _trade_returns(
    close: np.ndarray,
    open_raw: np.ndarray,
    has_bar: np.ndarray,
    limit_pct: np.ndarray,
) -> np.ndarray:
    """T 收盘买入、T+1 开盘卖出；开盘跌停或停牌则最多顺延 5 个交易日。"""
    rows, cols = close.shape
    returns = np.zeros((rows, cols), dtype="float64")
    pct = np.broadcast_to(limit_pct, (rows, cols))
    for col in range(cols):
        for row in range(rows - 1):
            entry = close[row, col]
            if not has_bar[row, col] or entry <= 0:
                continue
            for step in range(1, 6):
                nxt = row + step
                if nxt >= rows:
                    break
                if not has_bar[nxt, col]:
                    continue
                prior = close[nxt - 1, col] if nxt > 0 else entry
                limit_down = round(prior * (1 - pct[nxt, col]), 2)
                exit_price = open_raw[nxt, col]
                if exit_price > 0 and exit_price > limit_down + 0.004:
                    returns[row, col] = exit_price / entry - 1.0
                    break
    return returns


def _score(panel: Panel) -> np.ndarray:
    def rank(key: str) -> np.ndarray:
        return pd.DataFrame(panel.indicators[key]).rank(axis=1, pct=True).to_numpy()

    score = (
        0.30 * rank("vol_ratio")
        + 0.25 * rank("close_pos")
        + 0.15 * rank("mom5")
        + 0.15 * rank("ma20_dev")
        + 0.10 * rank("macd_hist")
        + 0.05 * rank("rsi6")
        - 0.05 * rank("atr_pct")
    )
    return score


def _eligibility(panel: Panel, variant: Variant) -> np.ndarray:
    ind = panel.indicators
    trend = ind["trend_a"] if variant.trend_mode == 0 else ind["trend_b"]
    eligible = (
        panel.has_bar
        & (panel.close > 0)
        & (panel.volume > 0)
        & (panel.amount >= variant.min_amount)
        & ind["not_limit"]
        & trend
        & (ind["macd_hist"] > 0)
        & (ind["vol_ratio"] >= variant.vol_ratio_min)
        & (ind["close_pos"] >= variant.close_pos_min)
        & (ind["rsi6"] >= variant.rsi_min)
        & (ind["rsi6"] <= variant.rsi_max)
        & (ind["mom5"] >= variant.mom5_min)
        & (ind["mom5"] <= variant.mom5_max)
        & (ind["atr_pct"] >= 0.015)
        & (ind["atr_pct"] <= 0.09)
    )
    # 前 60 个交易日只做指标预热，不产生信号。
    eligible[:60, :] = False
    if variant.market_filter:
        eligible &= panel.benchmark_ok[:, None]
    return eligible


def _pick_and_returns(
    score: np.ndarray,
    eligible: np.ndarray,
    trade_return: np.ndarray,
    top_n: int,
    min_score: float,
) -> tuple[np.ndarray, np.ndarray]:
    masked = np.where(eligible & (score >= min_score), score, -np.inf)
    kth = min(top_n, masked.shape[1]) - 1
    top = np.argpartition(-masked, kth, axis=1)[:, :top_n]
    picks = np.zeros_like(eligible)
    np.put_along_axis(picks, top, True, axis=1)
    picks &= eligible & (score >= min_score)
    count = picks.sum(axis=1)
    gross = np.where(count > 0, (trade_return * picks).sum(axis=1) / np.maximum(count, 1), 0.0)
    net = np.where(count > 0, gross - ROUND_TRIP_COST, 0.0)
    return net, picks


def _metrics(daily: np.ndarray) -> dict[str, float]:
    if len(daily) == 0:
        return {}
    equity = np.cumprod(1 + daily)
    total = float(equity[-1] - 1)
    years = len(daily) / 252.0
    annual = float((1 + total) ** (1 / years) - 1) if years > 0 and total > -1 else -1.0
    vol = float(np.std(daily, ddof=1) * math.sqrt(252))
    sharpe = float((np.mean(daily) * 252 - 0.02) / vol) if vol > 0 else 0.0
    peak = np.maximum.accumulate(equity)
    drawdown = equity / peak - 1
    max_dd = float(drawdown.min())
    calmar = float(annual / abs(max_dd)) if max_dd < 0 else 0.0
    return {
        "days": int(len(daily)),
        "total_return": round(total, 6),
        "annual_return": round(annual, 6),
        "annual_volatility": round(vol, 6),
        "sharpe": round(sharpe, 4),
        "max_drawdown": round(max_dd, 6),
        "calmar": round(calmar, 4),
        "win_days": int((daily > 0).sum()),
        "flat_days": int((daily == 0).sum()),
    }


def _slice(dates: pd.DatetimeIndex, daily: np.ndarray, start: pd.Timestamp, end: pd.Timestamp) -> np.ndarray:
    aligned = dates[: len(daily)]
    mask = (aligned >= start) & (aligned <= end)
    return daily[mask]


def _trade_stats(trade_return: np.ndarray, picks: np.ndarray, dates: pd.DatetimeIndex) -> dict[str, float]:
    values: list[float] = []
    rows, cols = np.nonzero(picks)
    for row, col in zip(rows, cols, strict=False):
        value = trade_return[row, col]
        if value != 0:
            values.append(float(value - ROUND_TRIP_COST))
    if not values:
        return {"trades": 0}
    arr = np.array(values)
    wins = arr[arr > 0]
    losses = arr[arr <= 0]
    return {
        "trades": int(len(arr)),
        "win_rate": round(float((arr > 0).mean()), 4),
        "avg_trade_return": round(float(arr.mean()), 6),
        "avg_win": round(float(wins.mean()), 6) if len(wins) else 0.0,
        "avg_loss": round(float(losses.mean()), 6) if len(losses) else 0.0,
        "profit_factor": round(float(wins.sum() / abs(losses.sum())), 4) if len(losses) and losses.sum() != 0 else 0.0,
        "avg_picks_per_day": round(float(picks.sum() / max(1, (picks.sum(axis=1) > 0).sum())), 2),
        "trade_days": int((picks.sum(axis=1) > 0).sum()),
    }


def _candidates(limit: int = 0) -> list[Variant]:
    variants: list[Variant] = []
    for top_n in (2, 3, 5):
        for vol_ratio_min in (1.0, 1.2, 1.5):
            for close_pos_min in (0.5, 0.6, 0.7):
                for rsi_min, rsi_max in ((45, 70), (50, 78), (55, 82)):
                    for mom5_min, mom5_max in ((0.0, 0.06), (0.0, 0.12), (0.02, 0.15)):
                        for min_amount in (5e7, 1e8):
                            for trend_mode in (0, 1):
                                for min_score in (0.5, 0.6):
                                    for market_filter in (True, False):
                                        variants.append(
                                            Variant(
                                                top_n=top_n,
                                                vol_ratio_min=vol_ratio_min,
                                                close_pos_min=close_pos_min,
                                                rsi_min=float(rsi_min),
                                                rsi_max=float(rsi_max),
                                                mom5_min=mom5_min,
                                                mom5_max=mom5_max,
                                                min_amount=min_amount,
                                                trend_mode=trend_mode,
                                                min_score=min_score,
                                                market_filter=market_filter,
                                            )
                                        )
    return variants[:limit] if limit else variants


def run_search(panel: Panel, limit: int = 0) -> dict[str, Any]:
    score = _score(panel)
    dates = panel.dates
    records: list[dict[str, Any]] = []
    for index, variant in enumerate(_candidates(limit), start=1):
        eligible = _eligibility(panel, variant)
        daily, picks = _pick_and_returns(
            score,
            eligible,
            panel.trade_return,
            variant.top_n,
            variant.min_score,
        )
        # 最后一个交易日没有次日开盘价，无法建仓，直接剔除。
        daily = daily[:-1]
        picks = picks[:-1]
        train = _metrics(_slice(dates, daily, FULL_START, TRAIN_END))
        valid = _metrics(_slice(dates, daily, VALID_START, dates[-1]))
        full = _metrics(_slice(dates, daily, FULL_START, dates[-1]))
        records.append(
            {
                "params": variant.as_dict(),
                "train": train,
                "validation": valid,
                "full": full,
                "_picks": picks,
                "_daily": daily,
            }
        )
        if index % 200 == 0:
            print(f"  已评估 {index} 组参数")

    # 先在训练集上筛选稳健候选，再用验证集挑选，避免直接用全样本挑参数。
    ordered = sorted(
        records,
        key=lambda item: (
            item["train"].get("sharpe", -9),
            item["train"].get("annual_return", -9),
        ),
        reverse=True,
    )
    shortlist = [item for item in ordered if item["train"].get("days", 0) > 100][:30]
    best = max(
        shortlist,
        key=lambda item: (
            item["validation"].get("sharpe", -9),
            item["validation"].get("annual_return", -9),
        ),
    )

    picks = best.pop("_picks")
    daily = best.pop("_daily")
    start_row = int(np.searchsorted(dates, FULL_START))
    daily_plot = daily[start_row:]
    picks_plot = picks[start_row:]
    trade_stats = _trade_stats(panel.trade_return[start_row:-1], picks_plot, dates[start_row:-1])

    equity = np.cumprod(1 + daily_plot)
    equity_dates = dates[start_row:-1]
    equity_curve: list[dict[str, Any]] = []
    peak = 0.0
    for index, (day, value) in enumerate(zip(equity_dates, equity, strict=False)):
        peak = max(peak, float(value))
        equity_curve.append(
            {
                "time": day.strftime("%Y-%m-%d"),
                "equity": round(float(value), 6),
                "drawdown": round(float(value / peak - 1) if peak > 0 else 0.0, 6),
                "position": 1.0 if picks_plot[index].sum() > 0 else 0.0,
            }
        )

    trades: list[dict[str, Any]] = []
    rows, cols = np.nonzero(picks_plot)
    for row, col in zip(rows, cols, strict=False):
        global_row = row + start_row
        entry = float(panel.close[global_row, col])
        gross = float(panel.trade_return[global_row, col])
        if entry <= 0 or gross == 0:
            continue
        exit_price = entry * (1 + gross)
        trades.append(
            {
                "symbol": panel.symbols[col],
                "name": panel.names[panel.symbols[col]],
                "entry_date": dates[global_row].strftime("%Y-%m-%d"),
                "exit_date": dates[global_row + 1].strftime("%Y-%m-%d"),
                "entry_price": round(entry, 3),
                "exit_price": round(exit_price, 3),
                "return_pct": round(gross - ROUND_TRIP_COST, 6),
                "holding_days": 1,
            }
        )
    trades.sort(key=lambda item: item["entry_date"])

    yearly: dict[str, dict[str, float]] = {}
    for label, start, end in (
        ("2024-11~2025-11", FULL_START, TRAIN_END),
        ("2025-11~2026-11", VALID_START, dates[-1]),
    ):
        yearly[label] = _metrics(_slice(dates, daily, start, end))

    benchmark = _benchmark_returns(dates, panel)
    benchmark_metrics = _metrics(_slice(dates, benchmark, FULL_START, dates[-1]))

    return {
        "generated_at": datetime.now(tz=SHANGHAI).isoformat(timespec="seconds"),
        "universe": {
            "symbols": len(panel.symbols),
            "excluded_st": panel.excluded_st,
            "start": dates[60].strftime("%Y-%m-%d"),
            "end": dates[-1].strftime("%Y-%m-%d"),
            "boards": "主板 + 创业板（排除科创板/北交所/ST/退市）",
            "price_source": str(QFQ_DIR if any(QFQ_DIR.glob("*.csv")) else PRICE_DIR),
        },
        "assumptions": [
            "T 日收盘价代理 14:05 尾盘买入价，T+1 开盘价代理 10:00 早盘卖出价。",
            "日线数据无法还原盘中成交量与价格路径；量比使用 T 日成交量 / 前 5 日均量。",
            "T+1 开盘跌停或停牌时最多顺延 5 个交易日卖出。",
            f"单次往返成本 {ROUND_TRIP_COST * 100:.2f}%（佣金 6bp + 印花税 5bp + 滑点 4bp）。",
            "股票池为当前存续的主板/创业板候选，存在幸存者偏差。",
        ],
        "best": best,
        "trade_stats": trade_stats,
        "yearly": yearly,
        "benchmark": {
            "metrics": benchmark_metrics,
            "note": "沪深300 日线买入持有，仅到本地库最后日期。",
        },
        "shortlist": [
            {
                "params": item["params"],
                "train": item["train"],
                "validation": item["validation"],
                "full": item["full"],
            }
            for item in shortlist
        ],
        "equity_curve": equity_curve,
        "trades": trades,
    }


def _benchmark_returns(dates: pd.DatetimeIndex, panel: Panel) -> np.ndarray:
    if BENCHMARK_FILE.exists():
        frame = pd.read_parquet(BENCHMARK_FILE)
        frame["time"] = pd.to_datetime(frame["time"])
        frame = frame.drop_duplicates("time").set_index("time").sort_index()
        close = frame["close"].reindex(dates).ffill().to_numpy(dtype="float64")
        returns = np.zeros(len(dates))
        returns[1:] = close[1:] / np.where(close[:-1] > 0, close[:-1], np.nan) - 1
        returns = np.nan_to_num(returns, nan=0.0)
        return returns
    closes = np.nanmean(panel.close / panel.close[:1], axis=1)
    returns = np.zeros(len(dates))
    returns[1:] = closes[1:] / np.where(closes[:-1] > 0, closes[:-1], np.nan) - 1
    return np.nan_to_num(returns, nan=0.0)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default=str(RESULT_DIR / "search_results.json"))
    parser.add_argument("--max-variants", type=int, default=0, help="仅调试：限制参数组合数量")
    parser.add_argument("--shortlist", type=int, default=30, help="输出候选数量")
    args = parser.parse_args()

    print("加载日线数据 ...")
    panel = load_panel()
    print(f"股票池 {len(panel.symbols)} 只，交易日 {len(panel.dates)} 个，区间 {panel.dates[0].date()} → {panel.dates[-1].date()}")
    result = run_search(panel, args.max_variants)
    result["shortlist"] = result["shortlist"][: args.shortlist]

    out = Path(args.output)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    pd.DataFrame(result["equity_curve"]).to_csv(out.with_name("equity_curve.csv"), index=False, encoding="utf-8-sig")
    pd.DataFrame(result["trades"]).to_csv(out.with_name("trades.csv"), index=False, encoding="utf-8-sig")

    print(json.dumps(
        {
            "best_params": result["best"]["params"],
            "train": result["best"]["train"],
            "validation": result["best"]["validation"],
            "full": result["best"]["full"],
            "trade_stats": result["trade_stats"],
            "trades": len(result["trades"]),
            "output": str(out),
        },
        ensure_ascii=False,
        indent=2,
    ))


if __name__ == "__main__":
    main()
