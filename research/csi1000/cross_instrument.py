"""跨标的复核：用另一只中证1000ETF（159845 华夏中证1000ETF）跑同一策略。

159845 于 2021-03 上市，覆盖主窗口起点（2021-10-28）之后全部区间，可作为
「非 512100」的独立标的检验策略是否只对 512100 数据敏感。
159845 有两次份额折算（2022-08-02、2023-03-01），这里用中证1000指数当日收益
逐次拼接前复权（因子 = (1+原始收益)/(1+指数收益)），保留真实市场收益、只消除折算。
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import akshare as ak
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from harness import load_index, make_config, run_backtest, summary  # noqa: E402

DATA = HERE / "data"
START, END = "2021-10-28", "2026-10-27"


def load_strategy():
    spec = importlib.util.spec_from_file_location("csi1000_strategy", HERE / "strategy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def fetch_etf(symbol: str) -> pd.DataFrame:
    frame = ak.fund_etf_hist_sina(symbol=symbol)
    frame["date"] = pd.to_datetime(frame["date"])
    frame = frame[(frame["date"] >= "2021-01-01") & (frame["date"] <= "2026-10-28")]
    return frame[["date", "open", "high", "low", "close", "volume", "amount"]].sort_values("date").reset_index(drop=True)


def splice_splits(frame: pd.DataFrame, index: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """检测单日偏离指数 >15% 的折算日，并按指数收益逐次前复权。"""
    merged = frame.merge(index[["date", "close"]].rename(columns={"close": "index_close"}), on="date", how="left")
    merged["raw_ret"] = merged["close"].pct_change()
    merged["idx_ret"] = merged["index_close"].pct_change()
    jump_score = (1 + merged["raw_ret"]) / (1 + merged["idx_ret"]) - 1
    events = list(merged.index[jump_score.abs() > 0.15])
    factors = {event: float(1 + jump_score.loc[event]) for event in events}
    for column in ("open", "high", "low", "close"):
        for event in events:
            merged.loc[: event - 1, column] = merged.loc[: event - 1, column] * factors[event]
    details = [
        {
            "date": str(merged.loc[event, "date"].date()),
            "raw_return": round(float(merged.loc[event, "raw_ret"]), 4),
            "index_return": round(float(merged.loc[event, "idx_ret"]), 4),
            "adjust_factor": round(factors[event], 6),
        }
        for event in events
    ]
    return merged[["date", "open", "high", "low", "close", "volume", "amount"]], details


def main() -> None:
    module = load_strategy()
    params = {item["name"]: item["default"] for item in module.PARAMS}
    index = load_index()

    rows = []
    for code, name in (("sz159845", "159845 华夏中证1000ETF"), ("sh512100", "512100 南方中证1000ETF")):
        raw = fetch_etf(code)
        spliced, details = splice_splits(raw, index)
        print(f"{name}: {len(spliced)} 根, 折算/跳空 {len(details)} 处 -> {details}")

        window = spliced[(spliced["date"] >= START) & (spliced["date"] <= END)].reset_index(drop=True)
        window["time"] = window["date"].dt.strftime("%Y-%m-%dT00:00")
        window["open_interest"] = 0.0
        config = make_config(symbol=code[2:], name=name)
        result = run_backtest(window, module.generate_signals(window, params), config)
        rows.append(
            {
                "标的": name,
                "区间": f"{window['date'].iloc[0].date()} ~ {window['date'].iloc[-1].date()}",
                "根数": len(window),
                "adj_events": details,
                **{
                    key: result["metrics"][key]
                    for key in ("total_return", "annual_return", "max_drawdown", "sharpe_ratio", "trade_count", "win_rate")
                },
                "exposure": float(result["curve"]["position"].mean()),
            }
        )
        print(f"  {summary(result['metrics'])}")

    table = pd.DataFrame(
        [{key: value for key, value in row.items() if key != "adj_events"} for row in rows]
    )
    pd.set_option("display.width", 220)
    pd.set_option("display.float_format", lambda x: f"{x:.4f}")
    print()
    print(table.to_string(index=False))
    (DATA / "cross_instrument.json").write_text(
        json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8"
    )


if __name__ == "__main__":
    main()
