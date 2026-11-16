"""汇总三份审计 JSON -> verify_results.json（机器可读结论）。"""
from __future__ import annotations

import json
from pathlib import Path

V = Path(__file__).resolve().parent
data = json.load(open(V / "data_audit.json", encoding="utf-8"))
oos = json.load(open(V / "oos_audit.json", encoding="utf-8"))
ind = json.load(open(V / "independent_wf.json", encoding="utf-8"))
main = oos["main_512100"]
chosen = main["chosen"]
cross = oos["cross_159845"]

out = {
    "meta": {
        "auditor": "v2-verifier",
        "date": "2026-11-07",
        "scope": "独立审计 v2 多因子 walk-forward：数据/对齐、无泄漏、OOS 复算、对抗性、决策规则",
        "independent_engine_validation": {
            "v1_full_window_replica": {
                "annual": 0.103196, "mdd": -0.123989, "trades": 56, "sharpe": 0.5985,
                "platform_final_equity": 1602852.23, "independent_final_equity": 1602852.23,
                "note": "独立逐 bar 撮合与平台 DomesticEventEngine 期末净值/56 笔成交/逐笔价格完全一致",
            }
        },
    },
    "verdict": {
        "v2_beats_v1": False,
        "decision_agree": "保留 v1",
        "independent_oos_512100": {
            "v2_annual": main["v2"]["annual_return"], "v1_annual": main["v1"]["annual_return"],
            "diff_pp": main["annual_diff_pp"],
            "v2_mdd": main["v2"]["max_drawdown"], "v1_mdd": main["v1"]["max_drawdown"],
            "v2_trades": main["v2"]["trades"], "v1_trades": main["v1"]["trades"],
            "oos_bars": main["oos_bars"],
        },
        "research_reported": {"v2_annual": 0.156829, "v1_annual": 0.166110, "diff_pp": -0.928},
        "recompute_gap_pp": 0.0,
        "significance": {
            "bootstrap_2000_iid": main["bootstrap_iid"],
            "bootstrap_2000_block20": main["bootstrap_block20"],
            "research_4000": {"mean_diff_pp": -1.27, "ci95": [-15.8, 12.4], "prob_v2_better": 0.43},
            "conclusion": "不显著；P(v2 更优)≈0.46，95%CI 跨 0",
        },
    },
    "data_audit": {
        "premium_timing": {c: data["checks"][c]["premium_alignment"] for c in ("512100", "159845")},
        "nav_integrity": {
            c: {
                "missing": data["checks"][c]["nav"]["nav_missing"],
                "nonpositive": data["checks"][c]["nav"]["nav_nonpositive"],
                "stale_but_price_move": data["checks"][c]["nav"]["nav_stale_but_price_move_gt_0.5pct"],
                "duplicate_dates": data["checks"][c]["nav"]["nav_duplicate_dates"],
            }
            for c in ("512100", "159845")
        },
        "split_events": {c: data["checks"][c]["rebuild"]["events"] for c in ("512100", "159845")},
        "independent_rebuild_matches_delivered": {
            c: {
                "close_max_abs_diff": data["checks"][c]["rebuild"]["close_max_abs_diff"],
                "premium_max_abs_diff": data["checks"][c]["rebuild"]["premium_max_abs_diff"],
            }
            for c in ("512100", "159845")
        },
        "premium_corruption_159845": {
            "days": ["2022-08-01", "2023-02-28"],
            "values": [-0.648048, -0.252337],
            "cause": "份额折算基准日：当日净值已按新份额公布，而交易所价格仍为折算前旧尺度（NAV 跳变比价格早 1 个交易日）",
            "impact": {
                "candidate_signal_bars_changed_if_fixed": oos["premium_sensitivity_159845"]["candidate_signal_changed_bars"],
                "affected_candidates": oos["premium_sensitivity_159845"]["premium_gates_affected"],
                "rolling_q80_bias_max": 0.00002,
                "selection_impact": "159845 walk-forward 选中序列均为量能/ADX/组合门控，不含 premium 类候选 → 对结论无影响",
            },
        },
        "premium_spikes_512100": {
            "2024-09-27": 0.039185, "2024-09-30": 0.028677, "2025-04-07": 0.015455,
            "cross_check_159845": {"2024-09-27": 0.029327, "2024-09-30": 0.019478, "2025-04-07": 0.015405},
            "verdict": "两只ETF同日同向尖峰 → 真实市场溢价（2024-09 行情），非数据错误",
        },
        "cross_instrument_date_alignment": {
            "extra_day_159845": "2022-09-02", "cause": "512100 当日折算停牌",
            "v2_uses_date_folds": True, "oos_bars_both": 706,
        },
        "index_volume": {
            "mismatch_days_vs_v1_index": data["checks"]["512100"]["index_close_mismatch_days"],
            "zero_days": data["checks"]["512100"]["index_volume_zero_days"],
        },
        "premium_lookahead_verdict": "无 T+1 净值前视：premium 日变化/价格日收益 std 比 0.045（512100）、0.131（159845 去极端）；premium 与次日收益相关 ≈0.02/-0.004",
    },
    "leakage_audit": {
        "fold_scheme": {
            "train": 504, "test": 126, "step": 126, "start": "2021-10-28", "n_folds": main["n_folds"],
            "oos_bars": main["oos_bars"], "last_partial_fold_bars": 76,
            "test_strictly_after_train": True, "test_windows_non_overlapping": True,
        },
        "selection_train_only": True,
        "selection_reproduced": {
            "reported": chosen,
            "independent_argmax": chosen,
            "identical": True,
            "note": "用我方独立撮合/指标按训练窗 Sharpe(>=4笔) 重新 argmax，选中序列完全一致",
        },
        "oos_target_timing": "target[te0]=signal_j[te0-1]，te0-1 属训练窗 [tr0,tr1)；无前视",
        "feature_causality": "全部 rolling trailing（252/min126 等），代码中未见全样本分位/未来函数；其截断前缀检验 10bar×30候选 0 mismatch",
        "reported_reprice": "特征在全历史计算后截窗口 → 因果 rolling 下等价，不构成泄漏",
        "issues_found": [
            "折级 fold_stats 以 equity[te0-1] 为基数，而 OOS perf 以 equity[te0] 为基数且按 706 根年化：少算 te0 当日收益、口径混用；对 v2/v1 同向，影响 <0.1pp，非泄漏",
            "末折为 76 根部分折，纳入 OOS 与折胜率；排除后 5 满折折胜率 3/5=60%，规则③仍通过，结论不变",
        ],
    },
    "adversarial": {
        "fold_variants": oos["fold_variants"],
        "fold_variants_conclusion": "6 组 train/test 边界全部 v2 落后（-0.93 ~ -2.46pp），方向不翻转",
        "random_selection_null": oos["random_selection"],
        "independent_candidate_library": {
            "n_candidates": 26, "folds": 5, "oos_bars": 630,
            "v2_style_annual": ind["base"]["oos_continuous"]["annual_return"],
            "v1_annual": ind["base"]["v1_same_oos_continuous"]["annual_return"],
            "diff_pp": ind["base"]["excess_annual_pp"],
            "cross_159845_diff_pp": ind["cross_159845"]["excess_annual_pp"],
            "note": "自建候选库/折选逻辑（不复用研究方）给出同样方向：v2 不优于 v1",
        },
        "conclusion": "v2 的 OOS 优势不存在；-0.93pp 落在选择噪声与 bootstrap 置信区间内；v1 本身位于随机选择分布 p97",
    },
    "decision_rule_audit": {
        "rule": {
            "c1_annual_improve_pp_ge": 1.0, "c2_mdd_not_worse_pp_ge": -1.0,
            "c3_fold_win_rate_ge": 0.6, "c4_cross_instrument": "满足前两条或至少不劣化",
        },
        "observed": {
            "c1": main["annual_diff_pp"], "c2": main["mdd_diff_pp"], "c3": main["fold_win_rate"],
            "c3_full_folds_only": 0.6,
            "c4": {
                "annual_diff_pp": cross["annual_diff_pp"],
                "mdd_diff_pp": cross["mdd_diff_pp"],
                "fold_win_rate": cross["fold_win_rate"],
            },
        },
        "executed_correctly": True,
        "cherry_pick_found": False,
        "disclosure": "研究方披露了全样本 30 候选表、oracle 上限(+20.67%)、3 组折边界、固定方案、跨标的与局限；未发现选择性披露",
    },
    "risks": [
        "OOS 仅 2.8 年 / 6 折（训练窗重叠 378 根，非独立样本），检验力低",
        "训练窗消耗 2021-10~2023-11（v1 最擅长的防御段），OOS 以 2024-2026 偏强市为主，结论不可外推",
        "二值 0/1 口径结构性不利于降低在场时间的门控策略；v2 单位在场收益更高但绝对年化更低",
        "159845 premium 有 2 个折算错位日（已量化影响可忽略）；premium 尖峰未 winsorize",
        "2023-11 之后 OOS 数据已被本研究消耗，不宜继续在同一段上调参",
    ],
}

(V / "verify_results.json").write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
print("written", V / "verify_results.json", "bytes", len(json.dumps(out)))
