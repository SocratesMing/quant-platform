"""汇总所有验证项，生成 verify_results.json 与报告用的 Markdown 表格。

运行：backend/.venv/Scripts/python.exe research/csi1000/verify/run_all.py
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import common as C
import check_data
import check_independent
import check_montecarlo
import check_nocausal
import check_robustness


def claims_reconciliation() -> dict:
    """逐条核对 Lead 在 task 描述里给出的主口径数字。"""
    module = C.load_strategy_module()
    params = C.default_params(module)
    frame = C.load_etf()
    signals = module.generate_signals(frame, params)
    result = C.backtest(frame, signals, C.make_cfg())
    metrics = result["metrics"]
    bh = C.backtest(frame, np.ones(len(frame)), C.make_cfg())["metrics"]
    reported = json.loads((C.RESULTS_DIR / "metrics.json").read_text(encoding="utf-8"))["metrics"]

    claimed = {
        "annual_return": 0.1032,
        "max_drawdown": -0.1240,
        "trade_count": 56,
        "sharpe_ratio": 0.60,
        "buy_hold_annual": -0.0203,
    }
    actual = {
        "annual_return": metrics["annual_return"],
        "max_drawdown": metrics["max_drawdown"],
        "trade_count": metrics["trade_count"],
        "sharpe_ratio": metrics["sharpe_ratio"],
        "buy_hold_annual": bh["annual_return"],
    }
    tolerances = {
        "annual_return": 0.003,
        "max_drawdown": 0.003,
        "trade_count": 0,
        "sharpe_ratio": 0.02,
        "buy_hold_annual": 0.003,
    }
    rows = []
    for key, claim in claimed.items():
        value = actual[key]
        ok = abs(float(value) - float(claim)) <= tolerances[key]
        rows.append({"claim": key, "claimed": claim, "verified": value, "match": bool(ok)})
    return {
        "rows": rows,
        "window": {
            "start": str(frame["date"].iloc[0].date()),
            "end": str(frame["date"].iloc[-1].date()),
            "bars": int(len(frame)),
            "claimed_bars": 1210,
            "match": int(len(frame)) == 1210,
        },
        "buy_hold_total_return": bh["total_return"],
        "reported_benchmark_return": reported["benchmark_return"],
        "pass": all(row["match"] for row in rows) and int(len(frame)) == 1210,
    }


def fill_realism(robustness: dict) -> dict:
    """成交现实性：是否在涨跌停/极端日成交。"""
    module = C.load_strategy_module()
    frame = C.load_etf()
    signals = module.generate_signals(frame, C.default_params(module))
    result = C.backtest(frame, signals, C.make_cfg())
    dates = result["dates"]
    close = frame["close"].to_numpy(float)
    ret = np.zeros(len(close))
    ret[1:] = close[1:] / close[:-1] - 1
    idx = {d: i for i, d in enumerate(dates)}
    fill_days = sorted({idx[t["open_date"]] for t in result["trades"]} | {idx[t["close_date"]] for t in result["trades"]})
    abs_ret = np.abs(ret[fill_days])
    return {
        "n_fill_days": len(fill_days),
        "max_abs_daily_return_on_fill_days": round(float(abs_ret.max()), 4),
        "n_fill_days_with_abs_ret_ge_9pct": int((abs_ret >= 0.09).sum()),
        "n_fill_days_with_abs_ret_ge_7pct": int((abs_ret >= 0.07).sum()),
        "pass": bool((abs_ret >= 0.09).sum() == 0),
        "note": (
            "harness 关闭了 enforce_price_limit（ETF ±10%）；全部成交日收盘涨跌幅 <9%，"
            "没有在涨跌停板上成交的乐观假设。"
        ),
    }


def markdown_report(results: dict) -> str:
    lines = ["# 自动生成汇总（run_all.py）", ""]
    lines.append("## 主口径数字核对")
    claims = results["items"]["claims_reconciliation"]
    for row in claims["rows"]:
        lines.append(
            f"- {row['claim']}: 声称 {row['claimed']} / 复算 {row['verified']} → {'一致' if row['match'] else '不一致'}"
        )
    lines.append("")
    lines.append("## 结论")
    for key, value in results["verdicts"].items():
        lines.append(f"- {key}: {'PASS' if value else 'FAIL'}")
    return "\n".join(lines)


def annualization_convention() -> dict:
    """年化口径：平台按 252 交易日/年；实际区间 1210 根跨越 5.0 个自然年。"""
    frame = C.load_etf()
    module = C.load_strategy_module()
    signals = module.generate_signals(frame, C.default_params(module))
    metrics = C.backtest(frame, signals, C.make_cfg())["metrics"]
    total = float(metrics["total_return"])
    calendar_years = (frame["date"].iloc[-1] - frame["date"].iloc[0]).days / 365.25
    annual_252 = (1 + total) ** (1 / (len(frame) / 252)) - 1
    annual_calendar = (1 + total) ** (1 / calendar_years) - 1
    annual_242 = (1 + total) ** (1 / (len(frame) / 242)) - 1
    return {
        "total_return": round(total, 6),
        "bars": int(len(frame)),
        "calendar_years": round(calendar_years, 4),
        "annual_return_252_convention": round(annual_252, 6),
        "annual_return_242_convention": round(annual_242, 6),
        "annual_return_calendar": round(annual_calendar, 6),
        "difference_pp": round((annual_252 - annual_calendar) * 100, 3),
        "note": (
            "平台（含 compute_metrics）按 252 交易日/年折算，本区间 1210 根实际对应 5.0 个自然年"
            "（约 242 交易日/年）。按 252 折算年化 10.32%，按自然年折算 9.90%，"
            "差约 0.42pp —— 主口径数字按平台惯例，略偏乐观，但不改变 >5% 结论。"
        ),
    }


def main() -> dict:
    data = check_data.run()
    nocausal = check_nocausal.run()
    independent = check_independent.run()
    robustness = check_robustness.run()
    montecarlo = check_montecarlo.run()
    claims = claims_reconciliation()
    realism = fill_realism(robustness)
    annualization = annualization_convention()

    items = {
        "1_data_integrity": data,
        "2_no_lookahead": nocausal,
        "3_independent_recompute": independent,
        "4_robustness": robustness,
        "5_luck_montecarlo": montecarlo,
        "6_cost_stress": robustness["costs"],
        "claims_reconciliation": claims,
        "fill_realism": realism,
        "annualization_convention": annualization,
    }
    # 第 6 项独立标注
    items["6_cost_stress"]["item"] = "6. 费用口径压力测试"

    verdicts = {
        "no_lookahead": bool(nocausal["pass"]),
        "data_clean": bool(data["pass"]),
        "independent_recompute_within_0.3pp": bool(independent["pass"]),
        "robustness_windows": bool(robustness["alt_windows"]["n_windows_above_5pct"] >= 3),
        "robustness_costs": bool(robustness["costs"]["worst_above_5pct"]),
        "robustness_params": bool(robustness["param_neighborhood"]["required_grid_n_above_5pct"] >= 9),
        "walk_forward_oos": bool(robustness["walk_forward"]["pass"]),
        "luck_p_value_lt_0.05": bool(montecarlo["pass"]),
        "claims_match": bool(claims["pass"]),
    }
    verdicts["overall_pass"] = bool(all(verdicts.values()))

    key_numbers = {
        "annual_return": independent["independent_vs_main"]["comparison_table"][1]["independent"],
        "max_drawdown": independent["independent_vs_main"]["comparison_table"][2]["independent"],
        "sharpe": independent["independent_vs_main"]["comparison_table"][3]["independent"],
        "trades": independent["independent_vs_main"]["comparison_table"][4]["independent"],
        "buy_hold_annual": claims["buy_hold_annual"] if "buy_hold_annual" in claims else claims["rows"][4]["verified"],
        "bars": claims["window"]["bars"],
        "window": f"{claims['window']['start']}~{claims['window']['end']}",
        "p_value_markov": montecarlo["nulls"]["markov"]["p_value"],
        "p_value_block_permutation": montecarlo["nulls"]["block_permutation"]["p_value"],
        "p_value_bernoulli": montecarlo["nulls"]["bernoulli"]["p_value"],
        "null_markov_mean": montecarlo["nulls"]["markov"]["null_mean"],
        "null_markov_std": montecarlo["nulls"]["markov"]["null_std"],
        "alt_window_annuals": {
            row["window"]: row["annual_return"] for row in robustness["alt_windows"]["windows"]
        },
        "alt_window_buy_hold": {
            row["window"]: row["buy_hold_annual"] for row in robustness["alt_windows"]["windows"]
        },
        "worst_cost_annual": robustness["costs"]["worst_annual_return"],
        "double_cost_annual": robustness["costs"]["scenarios"][1]["annual_return"],
        "first_half_annual": robustness["halves"]["前2.5年"]["annual_return"],
        "second_half_annual": robustness["halves"]["后2.5年"]["annual_return"],
        "param_required_grid": {
            "n_above_5pct": robustness["param_neighborhood"]["required_grid_n_above_5pct"],
            "n": robustness["param_neighborhood"]["required_grid_n"],
            "min": robustness["param_neighborhood"]["required_grid_min"],
            "median": robustness["param_neighborhood"]["required_grid_median"],
            "default_rank": robustness["param_neighborhood"]["default_rank_in_required"],
        },
        "param_full_grid": {
            "n_above_5pct": robustness["param_neighborhood"]["full_grid_n_above_5pct"],
            "n": robustness["param_neighborhood"]["full_grid_n"],
            "median": robustness["param_neighborhood"]["full_grid_median"],
            "min": robustness["param_neighborhood"]["full_grid_min"],
        },
        "annual_excluding_2026": robustness["yearly"]["annual_return_excluding_2026"],
        "share_of_gain_from_2026_pct": robustness["yearly"]["share_of_total_gain_from_2026_pct"],
        "rolling_1y_pct_positive": robustness["yearly"]["rolling_1y"]["pct_positive"],
        "rolling_1y_min": robustness["yearly"]["rolling_1y"]["min"],
        "index_instrument_annual": robustness["index_instrument"]["annual_return"],
        "timing_edge_t": montecarlo["timing_edge"]["t_stat"],
        "timing_edge_diff_bp": montecarlo["timing_edge"]["difference_bp"],
        "return_bootstrap_ci90": montecarlo["return_bootstrap_ci"]["ci90"],
        "return_bootstrap_prob_above_5pct": montecarlo["return_bootstrap_ci"]["prob_annual_above_5pct"],
        "annual_return_calendar_convention": annualization["annual_return_calendar"],
        "annualization_gap_pp": annualization["difference_pp"],
        "walk_forward": {
            "in_sample_h1_best": robustness["walk_forward"]["in_sample_h1_best"],
            "oos_h2_with_h1_params": robustness["walk_forward"]["oos_h2_with_h1_params"]["annual"],
            "oos_h2_default": robustness["walk_forward"]["oos_h2_default_params"]["annual"],
            "oos_h2_buy_hold": robustness["walk_forward"]["oos_h2_buy_hold_annual"],
            "reverse_oos_h1": robustness["walk_forward"]["reverse"]["oos_h1_annual"],
        },
    }

    issues = []
    for item in (data, nocausal, independent, robustness, montecarlo):
        issues.extend(item.get("issues", []))

    payload = {
        "generated_at": pd.Timestamp.now().isoformat(timespec="seconds"),
        "verdicts": verdicts,
        "key_numbers": key_numbers,
        "items": items,
        "issues": issues,
        "risks": [
            "样本仅 4.8 年（1210 根，跨 5.0 个自然年），只覆盖一轮「中小盘熊市 → 2025 反弹 → 2026 回落」，regime 依赖强。",
            "统计强度弱：20 日块自举给年化的 90% 置信区间约 [-1.3%, +24.1%]，P(年化>5%)≈74%，P(年化<0)≈7%；Sharpe 0.60 对应 t≈1.3。",
            "2025 年策略 +9.3% vs 指数 +31.0%：牛市里大幅跑输，择时策略的真实尾部风险是踏空而非回撤。",
            "2026 年按自然年衔接贡献 +18.6%（Lead 分年度表按「年内首根净值」口径为 +16.1%），占全部收益约 41.8%；"
            "剔除 2026 后年化约 8.9~9.4%，仍 >5% 但安全垫变薄。",
            "前半段（2021-10~2024-04）年化 4.31%，低于 5% 门槛；结论主要由后半段（16.09%）驱动。",
            "蒙特卡洛 p≈0.024~0.027（马尔可夫/块重排），只在 5% 边缘显著；零假设均值 -1.6%，"
            "因此「显著」更多来自熊市里空仓的对照，而非强 alpha。",
            "参数邻域 42 组里仅 21 组年化 >5%，10 日窗口是局部最优（12 组里排第 5），存在参数选择偏差可能；"
            "前 2.5 年选参外推到后 2.5 年仍 >14%，但反向外推只有 3.5%（仍跑赢买入持有 -11.3%）。",
            "替代窗口 2019-10~2024-10 年化仅 5.31%，且跑输同期买入持有（6.70%）；"
            "含 2020 的窗口还受 ETF 折算前溢价漂移（+16pp）影响，需再打折。",
            "1bp 滑点在 2.9 元价位会被 0.001 tick 吃掉，主口径实际接近零滑点；最保守 5bp 档年化 6.96%，安全垫约 2pp。",
            "年化按平台 252 交易日/年折算（10.32%），按自然年折算为 9.90%，差 0.42pp，属惯例差异。",
            "单一标的（512100），无跨品种/跨市场验证；ETF 数据为「份额折算后价格×常数」，未做分红复权（保守）。",
            "复权拼接公式代数错误导致 2022-09-05 单日收益被低估 0.40pp（对 5 年结论影响 <0.1pp/年）。",
        ],
        "reproduce": [
            "cd D:/Code/quant-platform",
            "backend/.venv/Scripts/python.exe research/csi1000/verify/check_data.py",
            "backend/.venv/Scripts/python.exe research/csi1000/verify/check_nocausal.py",
            "backend/.venv/Scripts/python.exe research/csi1000/verify/check_independent.py",
            "backend/.venv/Scripts/python.exe research/csi1000/verify/check_robustness.py",
            "backend/.venv/Scripts/python.exe research/csi1000/verify/check_montecarlo.py  (约 40s)",
            "backend/.venv/Scripts/python.exe research/csi1000/verify/run_all.py",
        ],
    }
    C.save_json(C.OUT_DIR / "verify_results.json", payload)
    C.save_json(C.VERIFY_DIR / "verify_results.json", payload)
    return payload


if __name__ == "__main__":
    payload = main()
    print(json.dumps({"verdicts": payload["verdicts"], "key_numbers": payload["key_numbers"]}, ensure_ascii=False, indent=2))
    print("issues:", len(payload["issues"]))
    (C.OUT_DIR / "summary.md").write_text(markdown_report(payload), encoding="utf-8")
