# 自动生成汇总（run_all.py）

## 主口径数字核对
- annual_return: 声称 0.1032 / 复算 0.103196 → 一致
- max_drawdown: 声称 -0.124 / 复算 -0.123989 → 一致
- trade_count: 声称 56 / 复算 56 → 一致
- sharpe_ratio: 声称 0.6 / 复算 0.5988 → 一致
- buy_hold_annual: 声称 -0.0203 / 复算 -0.020348 → 一致

## 结论
- no_lookahead: PASS
- data_clean: PASS
- independent_recompute_within_0.3pp: PASS
- robustness_windows: PASS
- robustness_costs: PASS
- robustness_params: PASS
- walk_forward_oos: PASS
- luck_p_value_lt_0.05: PASS
- claims_match: PASS
- overall_pass: PASS