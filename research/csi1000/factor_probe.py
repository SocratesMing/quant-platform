"""因子探针：检验「量能 / 大盘量能 / 趋势」等附加条件能否提升现有动量择时。

对照组 = 现有 C1000-MOM10（10日动量 >1% 入场、跌破 0 离场）。
实验组 = 在同一信号上叠加量价/趋势过滤，看年化、回撤、交易笔数的变化。
仅用于回答「要不要综合更多指标」，不改变已上线策略。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from harness import load_etf, load_index, make_config, run_backtest  # noqa: E402


def load_strategy():
    spec = importlib.util.spec_from_file_location("csi1000_strategy", HERE / "strategy.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def base_signal(frame: pd.DataFrame) -> pd.Series:
    module = load_strategy()
    params = {item["name"]: item["default"] for item in module.PARAMS}
    return pd.Series(module.generate_signals(frame, params), index=frame.index, dtype=float)


def eval_signal(frame: pd.DataFrame, signals: pd.Series, label: str) -> dict:
    config = make_config()
    result = run_backtest(frame, signals, config)
    m = result["metrics"]
    return {
        "变体": label,
        "年化": m["annual_return"],
        "总收益": m["total_return"],
        "最大回撤": m["max_drawdown"],
        "Sharpe": m["sharpe_ratio"],
        "交易": m["trade_count"],
        "持仓占比": float(result["curve"]["position"].mean()),
    }


def main() -> None:
    etf = load_etf()
    index = load_index()
    base = base_signal(etf)
    rows = [eval_signal(etf, base, "基准：纯价格动量（现行）")]

    amount = etf["amount"].astype(float)
    volume = etf["volume"].astype(float)

    # 1) ETF 自身量能确认
    for window in (20, 60):
        confirm = (amount > amount.rolling(window, min_periods=window).mean()).astype(float)
        rows.append(eval_signal(etf, base * confirm, f"+量能确认：成交额 > {window}日均量"))
    for ratio in (1.2, 1.5):
        confirm = (amount > amount.rolling(20, min_periods=20).mean() * ratio).astype(float)
        rows.append(eval_signal(etf, base * confirm, f"+放量过滤：成交额 > {ratio:.1f}×20日均量"))
    short_ma = amount.rolling(5, min_periods=5).mean()
    long_ma = amount.rolling(20, min_periods=20).mean()
    rows.append(eval_signal(etf, base * (short_ma > long_ma).astype(float), "+量能趋势：成交额5日均线>20日均线"))

    # 2) 大盘量能（用中证1000指数成交量作为市场活跃度代理，按日期对齐）
    merged = etf[["date"]].copy()
    idx = index[["date", "volume"]].rename(columns={"volume": "index_volume"})
    merged = merged.merge(idx, on="date", how="left")
    idx_volume = merged["index_volume"].astype(float)
    for window in (20, 60):
        confirm = (idx_volume > idx_volume.rolling(window, min_periods=window).mean()).astype(float)
        confirm = pd.Series(confirm.fillna(0.0).to_numpy(), index=etf.index)
        rows.append(eval_signal(etf, base * confirm, f"+大盘量能：指数成交量 > {window}日均量"))

    # 3) 趋势过滤
    close = etf["close"]
    for window in (20, 60, 120, 200):
        trend = (close > close.rolling(window, min_periods=window).mean()).astype(float)
        rows.append(eval_signal(etf, base * trend, f"+趋势过滤：收盘价 > MA{window}"))

    # 4) 波动率过滤（低波动才做多）
    ret = close.pct_change()
    vol20 = ret.rolling(20, min_periods=20).std() * np.sqrt(252)
    threshold = vol20.quantile(0.75)
    calm = (vol20 < threshold).astype(float)
    rows.append(eval_signal(etf, base * calm, f"+低波动过滤：20日年化波动 < {threshold:.0%}"))

    table = pd.DataFrame(rows)
    pd.set_option("display.width", 220)
    pd.set_option("display.float_format", lambda x: f"{x:.4f}")
    print(table.to_string(index=False))
    table.to_csv(HERE / "results" / "factor_probe.csv", index=False, encoding="utf-8-sig")


if __name__ == "__main__":
    main()
