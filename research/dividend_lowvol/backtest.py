"""红利低波 ETF 持仓策略研究：数据准备 + 策略变体回测。

标的：512890 红利低波ETF（华泰柏瑞，2019-01 起），跨标的对照 515100/515180。
数据：新浪原始日线；512890 在 2021-10-25 有约 -51% 的份额折算跳空，
用 515180（红利ETF）当日收益做代理校准前复权。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import akshare as ak
import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
OUT = BASE / "results"
DATA.mkdir(parents=True, exist_ok=True)
OUT.mkdir(parents=True, exist_ok=True)

START, END = "2021-11-08", "2026-11-06"  # 最近五年（含端点）


def fetch_sina(symbol: str) -> pd.DataFrame:
    frame = ak.fund_etf_hist_sina(symbol=symbol)
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame.sort_values("date").reset_index(drop=True)
    return frame


def splice_by_proxy(raw: pd.DataFrame, proxy: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """检测单日跌幅 > 30% 的份额折算，用代理 ETF 当日收益校准前复权。"""
    merged = raw.merge(proxy[["date", "close"]].rename(columns={"close": "proxy_close"}), on="date", how="left")
    merged["raw_ret"] = merged["close"].pct_change()
    merged["proxy_ret"] = merged["proxy_close"].pct_change()
    events = list(merged.index[merged["raw_ret"] < -0.30])
    factors = {}
    for event in events:
        ratio = (1 + merged.loc[event, "raw_ret"]) / (1 + merged.loc[event, "proxy_ret"])
        factors[event] = ratio
        for column in ("open", "high", "low", "close"):
            merged.loc[: event - 1, column] = merged.loc[: event - 1, column] * ratio
    details = [
        {
            "date": str(merged.loc[event, "date"].date()),
            "raw_return": round(float(merged.loc[event, "raw_ret"]), 4),
            "proxy_return": round(float(merged.loc[event, "proxy_ret"]), 4) if merged.loc[event, "proxy_ret"] == merged.loc[event, "proxy_ret"] else None,
            "qfq_factor": round(factors[event], 6),
        }
        for event in events
    ]
    return merged, details


def prepare_data() -> dict:
    raw = fetch_sina("sh512890")
    proxy = fetch_sina("sh515180")
    qfq, details = splice_by_proxy(raw, proxy)
    qfq = qfq[["date", "open", "high", "low", "close", "volume", "amount"]]
    qfq.to_csv(DATA / "512890_qfq.csv", index=False, encoding="utf-8-sig")
    raw[["date", "open", "high", "low", "close", "volume", "amount"]].to_csv(
        DATA / "512890_raw.csv", index=False, encoding="utf-8-sig"
    )
    for code, symbol in (("515100", "sh515100"), ("515180", "sh515180")):
        alt = fetch_sina(symbol)
        alt[["date", "open", "high", "low", "close", "volume", "amount"]].to_csv(
            DATA / f"{code}.csv", index=False, encoding="utf-8-sig"
        )
    meta = {"splits": details, "rows": int(len(qfq)), "start": str(qfq["date"].min().date()), "end": str(qfq["date"].max().date())}
    (DATA / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("数据：", meta)
    return meta


def to_frame(df: pd.DataFrame) -> pd.DataFrame:
    frame = df[(df["date"] >= "2020-01-01")].reset_index(drop=True).copy()
    frame["time"] = frame["date"].dt.strftime("%Y-%m-%dT00:00")
    frame["open_interest"] = 0.0
    return frame


def metrics_from_equity(equity: pd.Series, ret: pd.Series, trades: int, name: str, rf: float = 0.02) -> dict:
    total = float(equity.iloc[-1] / equity.iloc[0] - 1)
    years = len(equity) / 252
    annual = (1 + total) ** (1 / years) - 1 if total > -1 else total
    dd = float((equity / equity.cummax() - 1).min())
    std = float(ret.std(ddof=1))
    sharpe = float((ret.mean() - rf / 252) / std * math.sqrt(252)) if std > 0 else 0.0
    downside = ret[ret < 0]
    dstd = float(downside.std(ddof=1)) if len(downside) > 1 else 0.0
    sortino = float((ret.mean() - rf / 252) / dstd * math.sqrt(252)) if dstd > 0 else 0.0
    return {
        "name": name,
        "annual_return": float(annual),
        "total_return": total,
        "max_drawdown": dd,
        "sharpe": sharpe,
        "sortino": sortino,
        "calmar": float(annual / abs(dd)) if dd < 0 else 0.0,
        "trades": int(trades),
        "bars": int(len(equity)),
        "start": str(equity.index[0].date()) if hasattr(equity.index[0], "date") else str(equity.index[0]),
        "end": str(equity.index[-1].date()) if hasattr(equity.index[-1], "date") else str(equity.index[-1]),
    }


def backtest_signals(frame: pd.DataFrame, signals: np.ndarray, name: str, position_pct: float = 0.95,
                     commission: float = 0.0003, min_commission: float = 5.0, slip: float = 0.0001, lot: int = 100) -> tuple[dict, pd.Series]:
    """t 日收盘信号、t+1 开盘成交（与平台 DomesticEventEngine 同口径）。"""
    frame = frame.reset_index(drop=True)
    open_ = frame["open"].to_numpy()
    close = frame["close"].to_numpy()
    cash, units, trades, fee_total = 1_000_000.0, 0.0, 0, 0.0
    equity = []
    for i in range(len(frame)):
        target = int(signals[i - 1]) if i >= 1 else 0
        price = open_[i]
        if target == 1 and units == 0:
            fill = price * (1 + slip)
            qty = math.floor(cash * position_pct / (fill * lot)) * lot
            if qty > 0:
                notional = qty * fill
                fee = max(notional * commission, min_commission)
                cash -= notional + fee
                units = qty
                trades += 1
                fee_total += fee
        elif target == 0 and units > 0:
            fill = price * (1 - slip)
            notional = units * fill
            fee = max(notional * commission, min_commission)
            cash += notional - fee
            units = 0.0
            trades += 1
            fee_total += fee
        equity.append(cash + units * close[i])
    eq = pd.Series(equity, index=frame["date"])
    ret = eq.pct_change().fillna(0.0)
    result = metrics_from_equity(eq, ret, trades, name)
    result["total_fee"] = fee_total
    result["avg_position"] = float((eq / eq).mean())  # placeholder replaced below
    # 真实平均仓位
    pos = []
    for i in range(len(frame)):
        equity_val = equity[i]
        pos.append(units * close[i] / equity_val if equity_val else 0.0)
    result["avg_position"] = float(np.mean(pos))
    return result, eq


def sig_ma(frame: pd.DataFrame, window: int) -> np.ndarray:
    close = frame["close"]
    return (close > close.rolling(window, min_periods=window).mean()).astype(int).to_numpy()


def sig_ma_slope(frame: pd.DataFrame, window: int, slope: int) -> np.ndarray:
    close = frame["close"]
    ma = close.rolling(window, min_periods=window).mean()
    return ((close > ma) & (ma > ma.shift(slope))).astype(int).to_numpy()


def sig_trailing_stop(frame: pd.DataFrame, dd_stop: float, reentry_ma: int = 60) -> np.ndarray:
    """回撤止盈：从 252 日高点回撤超过 dd_stop 清仓；重新站上 MA(reentry_ma) 再入场。"""
    close = frame["close"].to_numpy()
    n = len(close)
    peak = pd.Series(close).rolling(252, min_periods=20).max().to_numpy()
    ma = pd.Series(close).rolling(reentry_ma, min_periods=reentry_ma).mean().to_numpy()
    signals = np.zeros(n)
    state = 0
    for i in range(n):
        if state == 0:
            if np.isnan(ma[i]) or close[i] > ma[i]:
                state = 1
        elif peak[i] == peak[i] and close[i] / peak[i] - 1 < -dd_stop:
            state = 0
        signals[i] = state
    return signals


def main() -> None:
    prepare_data()
    qfq = pd.read_csv(DATA / "512890_qfq.csv", parse_dates=["date"])
    frame_all = to_frame(qfq)
    # 研究窗口（信号用 2020 起预热，评价取最近五年）
    mask = (frame_all["date"] >= START) & (frame_all["date"] <= END)
    idx = frame_all.index[mask]
    start_i, end_i = idx[0], idx[-1]
    frame = frame_all.loc[:end_i].reset_index(drop=True)
    eval_start = int((frame["date"] < START).sum())

    print(f"评价区间：{frame['date'].iloc[eval_start].date()} ~ {frame['date'].iloc[-1].date()}，"
          f"{len(frame) - eval_start} 根")

    def evaluate(signals: np.ndarray, name: str) -> tuple[dict, pd.Series]:
        result, eq = backtest_signals(frame, signals, name)
        # 截取评价区间重算指标
        eq_eval = eq.iloc[eval_start:]
        ret_eval = eq_eval.pct_change().fillna(0.0)
        # 用评价区间首日净值归一
        eq_norm = eq_eval / eq_eval.iloc[0]
        metrics = metrics_from_equity(eq_norm, ret_eval, result["trades"], name)
        metrics["total_fee"] = result["total_fee"]
        metrics["avg_position"] = result["avg_position"]
        return metrics, eq_norm

    variants = []
    metrics_bh, eq_bh = evaluate(np.ones(len(frame), dtype=int), "买入持有")
    variants.append(metrics_bh)
    for window in (20, 60, 120, 150, 200, 250):
        variants.append(evaluate(sig_ma(frame, window), f"MA{window}趋势持有")[0])
    for window, slope in ((200, 20), (120, 20), (250, 20)):
        variants.append(evaluate(sig_ma_slope(frame, window, slope), f"MA{window}+斜率{slope}")[0])
    for dd in (0.06, 0.08, 0.10, 0.12):
        variants.append(evaluate(sig_trailing_stop(frame, dd), f"回撤{dd:.0%}止损+MA60再入场")[0])

    table = pd.DataFrame(variants).sort_values("annual_return", ascending=False)
    table.to_csv(OUT / "variants.csv", index=False, encoding="utf-8-sig")

    # 分年度（最优变体与买入持有）
    best_name = table.iloc[0]["name"]
    best_signals = {
        "买入持有": np.ones(len(frame), dtype=int),
        **{f"MA{w}趋势持有": sig_ma(frame, w) for w in (20, 60, 120, 200, 250)},
        **{f"MA{w}+斜率{s}": sig_ma_slope(frame, w, s) for w, s in ((200, 20), (120, 20), (250, 20))},
        **{f"回撤{dd:.0%}止损+MA60再入场": sig_trailing_stop(frame, dd) for dd in (0.06, 0.08, 0.10, 0.12)},
    }
    yearly = {}
    for name in ("买入持有", "MA200趋势持有", "回撤8%止损+MA60再入场"):
        _, eq_norm = evaluate(best_signals[name], name)
        eq_norm.index = frame["date"].iloc[eval_start:].to_numpy()
        yearly[name] = {
            int(year): float(part.iloc[-1] / part.iloc[0] - 1)
            for year, part in eq_norm.groupby(eq_norm.index.year)
        }

    # 跨标的：515100 / 515180（原始价，同样只用趋势过滤，不处理折算）
    cross = {}
    for code in ("515100", "515180"):
        alt = pd.read_csv(DATA / f"{code}.csv", parse_dates=["date"])
        alt = alt[(alt["date"] >= "2020-01-01")].reset_index(drop=True)
        alt["time"] = alt["date"].dt.strftime("%Y-%m-%dT00:00")
        alt_frame = alt[alt["date"] <= END].reset_index(drop=True)
        ev = int((alt_frame["date"] < START).sum())
        if ev < 250:
            continue
        for label, sigs in (("买入持有", np.ones(len(alt_frame), dtype=int)), ("MA200趋势持有", sig_ma(alt_frame, 200))):
            result, eq = backtest_signals(alt_frame, sigs, f"{code}-{label}")
            eq_eval = (eq.iloc[ev:] / eq.iloc[ev]) if eq.iloc[ev] else eq.iloc[ev:]
            ret = eq_eval.pct_change().fillna(0.0)
            m = metrics_from_equity(eq_eval, ret, result["trades"], f"{code}-{label}")
            cross[f"{code}-{label}"] = m

    payload = {
        "window": [START, END],
        "split_events": json.loads((DATA / "meta.json").read_text(encoding="utf-8"))["splits"],
        "variants": variants,
        "best": best_name,
        "yearly": yearly,
        "cross": cross,
    }
    (OUT / "results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    pd.set_option("display.width", 220)
    pd.set_option("display.float_format", lambda x: f"{x:.4f}")
    print("\n== 变体对比（最近五年，成本后） ==")
    print(table[["name", "annual_return", "max_drawdown", "sharpe", "sortino", "calmar", "trades", "avg_position"]].to_string(index=False))
    print("\n== 分年度 ==")
    print(pd.DataFrame(yearly).to_string())
    print("\n== 跨标的对照 ==")
    print(pd.DataFrame(cross).T[["annual_return", "max_drawdown", "sharpe", "trades"]].to_string())


if __name__ == "__main__":
    main()
