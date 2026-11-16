"""中证1000 十日动量择时策略：五年回测、阶段业绩与稳健性输出。

运行（仓库根目录）：
    backend/.venv/Scripts/python.exe research/csi1000/final_backtest.py

产物（research/csi1000/results/）：
- metrics.json        主口径指标（ETF 实际费率）
- yearly_returns.csv  分年度收益（策略 vs 指数 vs 买入持有）
- equity_curve.csv    净值 / 回撤 / 仓位明细
- trades.csv          逐笔交易
- sensitivity.csv     参数邻域与成本敏感性
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from harness import load_etf, load_index, make_config, run_backtest, summary  # noqa: E402

RESULTS = HERE / "results"
STRATEGY_PATH = HERE / "strategy.py"


def load_strategy_module():
    spec = importlib.util.spec_from_file_location("csi1000_strategy", STRATEGY_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def default_params(module) -> dict[str, Any]:
    return {item["name"]: item["default"] for item in module.PARAMS}


def yearly_table(curve: pd.DataFrame, index: pd.DataFrame) -> pd.DataFrame:
    strategy = curve.copy()
    strategy["date"] = pd.to_datetime(strategy["date"])
    strategy = strategy.set_index("date")
    index = index.copy()
    index["date"] = pd.to_datetime(index["date"])
    index = index.set_index("date")

    rows = []
    for year in sorted(set(strategy.index.year)):
        part = strategy[strategy.index.year == year]
        idx_part = index[index.index.year == year]
        bench_total = part["benchmark"].iloc[-1] / part["benchmark"].iloc[0] - 1
        rows.append(
            {
                "年份": year,
                "策略收益": part["equity"].iloc[-1] / part["equity"].iloc[0] - 1,
                "策略最大回撤": part["drawdown"].min(),
                "平均仓位": part["position"].mean(),
                "指数收益": idx_part["close"].iloc[-1] / idx_part["close"].iloc[0] - 1,
                "买入持有收益": bench_total,
            }
        )
    return pd.DataFrame(rows)


def main() -> None:
    RESULTS.mkdir(parents=True, exist_ok=True)
    module = load_strategy_module()
    params = default_params(module)
    etf = load_etf()
    index = load_index()

    signals_etf = module.generate_signals(etf, params)
    signals_index = module.generate_signals(index, params)

    # 主口径：512100 ETF，佣金万三、最低 5 元、滑点 1bp、ETF 免印花税、95% 仓位
    etf_config = make_config(symbol="512100", name="中证1000十日动量择时(512100)")
    primary = run_backtest(etf, signals_etf, etf_config)

    # 交叉验证：中证1000 指数本位，lot=1、指数点值近似，费用同为万三 + 1bp
    index_config = make_config(
        symbol="000852",
        lot_size=1,
        tick_size=0.01,
        initial_capital=10_000_000.0,
        name="中证1000十日动量择时(000852)",
    )
    index_result = run_backtest(index, signals_index, index_config)

    # 平台默认参数（A 股 ETF 仍按印花税计提，属于更保守口径）
    conservative_config = make_config(symbol="512100", stamp_duty=0.0005, name="保守口径")
    conservative = run_backtest(etf, signals_etf, conservative_config)

    benchmark = run_backtest(etf, pd.Series(1.0, index=etf.index), etf_config)

    metrics = primary["metrics"]
    curve = primary["curve"].copy()
    yearly = yearly_table(curve, index)

    # 稳健性：当前参数邻域
    neighbor_rows = []
    for lookback in (5, 8, 10, 12, 15, 20, 30):
        for entry in (0.0, 0.5, 1.0, 1.5, 2.0, 3.0):
            trial = {**params, "lookback": lookback, "entry_threshold": entry}
            result = run_backtest(etf, module.generate_signals(etf, trial), etf_config)["metrics"]
            neighbor_rows.append(
                {
                    "lookback": lookback,
                    "entry_threshold": entry,
                    "annual_return": result["annual_return"],
                    "max_drawdown": result["max_drawdown"],
                    "sharpe": result["sharpe_ratio"],
                    "trades": result["trade_count"],
                }
            )
    sensitivity = pd.DataFrame(neighbor_rows)

    # 成本敏感性
    cost_rows = []
    for commission, slip, stamp in [
        (0.0001, 0.5, 0.0),
        (0.0003, 1.0, 0.0),
        (0.0005, 2.0, 0.0),
        (0.0008, 3.0, 0.0005),
        (0.0010, 5.0, 0.0005),
    ]:
        config = make_config(commission_rate=commission, slippage_bps=slip, stamp_duty=stamp)
        result = run_backtest(etf, signals_etf, config)["metrics"]
        cost_rows.append(
            {
                "commission": commission,
                "slippage_bps": slip,
                "stamp_duty": stamp,
                "annual_return": result["annual_return"],
                "max_drawdown": result["max_drawdown"],
                "sharpe": result["sharpe_ratio"],
                "total_commission": result["total_commission"],
                "trades": result["trade_count"],
            }
        )
    costs = pd.DataFrame(cost_rows)

    curve.to_csv(RESULTS / "equity_curve.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(primary["trades"]).to_csv(RESULTS / "trades.csv", index=False, encoding="utf-8-sig")
    yearly.to_csv(RESULTS / "yearly_returns.csv", index=False, encoding="utf-8-sig")
    sensitivity.to_csv(RESULTS / "sensitivity.csv", index=False, encoding="utf-8-sig")
    costs.to_csv(RESULTS / "cost_sensitivity.csv", index=False, encoding="utf-8-sig")

    payload = {
        "strategy": "C1000-MOM10",
        "symbol": "512100 中证1000ETF",
        "period": f"{etf['date'].iloc[0].date()} ~ {etf['date'].iloc[-1].date()}",
        "bars": int(len(etf)),
        "params": params,
        "metrics": metrics,
        "index_metrics": index_result["metrics"],
        "conservative_metrics": conservative["metrics"],
        "benchmark_metrics": benchmark["metrics"],
        "cost_sensitivity": costs.to_dict("records"),
        "yearly": yearly.to_dict("records"),
    }
    (RESULTS / "metrics.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )

    print(f"样本区间：{payload['period']}，{payload['bars']} 根日线")
    print("参数：", params)
    print("主口径（512100 ETF，佣金万三 + 1bp 滑点，免印花税）：", summary(metrics))
    print("指数口径（000852）：", summary(index_result["metrics"]))
    print("保守口径（额外计提 0.05% 卖出印花税）：", summary(conservative["metrics"]))
    print("买入持有基准：", summary(benchmark["metrics"]))
    print("\n分年度：")
    print(
        yearly.to_string(
            index=False,
            formatters={
                "策略收益": "{:+.2%}".format,
                "策略最大回撤": "{:.2%}".format,
                "平均仓位": "{:.0%}".format,
                "指数收益": "{:+.2%}".format,
                "买入持有收益": "{:+.2%}".format,
            },
        )
    )
    print("\n成本敏感性：")
    print(
        costs.to_string(
            index=False,
            formatters={
                "commission": "{:.4f}".format,
                "slippage_bps": "{:.1f}".format,
                "stamp_duty": "{:.4f}".format,
                "annual_return": "{:+.2%}".format,
                "max_drawdown": "{:.2%}".format,
                "sharpe": "{:.2f}".format,
                "total_commission": "{:.0f}".format,
            },
        )
    )
    positive = (sensitivity["annual_return"] > 0.05).mean()
    print(f"\n参数邻域 {len(sensitivity)} 组中，年化 > 5% 的比例：{positive:.1%}")
    print(f"年化中位数：{sensitivity['annual_return'].median():+.2%}，最差：{sensitivity['annual_return'].min():+.2%}")


if __name__ == "__main__":
    main()
