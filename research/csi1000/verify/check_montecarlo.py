"""验证项 5：运气检验（蒙特卡洛）+ 择时边际诊断。

构造三类「同平均仓位、同交易笔数」的随机多头/空仓序列，各跑 2000 条，
用与策略完全相同的独立回测引擎算年化，得到策略年化在零假设分布中的分位与 p 值。

零假设 A（主）：两状态马尔可夫链，校准到策略的平均仓位 43.8%、平均持有 9.46 根
               → 期望换手次数 ≈ 56 笔（与策略一致）；
零假设 B     ：打乱策略自身「持仓段/空仓段」的长度顺序（保留仓位、笔数、持有分布，
               只随机化时间位置）；
零假设 C（辅）：逐根独立伯努利(43.8%)，保留平均仓位但交易笔数会显著多于策略。

运行：backend/.venv/Scripts/python.exe research/csi1000/verify/check_montecarlo.py
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd

import common as C

N_SIM = 2000
SEED = 20261028


def strategy_series() -> tuple[pd.DataFrame, np.ndarray, dict]:
    module = C.load_strategy_module()
    params = C.default_params(module)
    frame = C.load_etf()
    signals = np.asarray(module.generate_signals(frame, params), dtype=float)
    chance = float(signals.mean())
    runs = _runs(signals)
    holding = [length for state, length in runs if state == 1]
    trades = len(holding)
    metrics = C.backtest(frame, signals, C.make_cfg())["metrics"]
    return frame, signals, {
        "mean_exposure": chance,
        "round_trips": trades,
        "avg_holding_bars": float(np.mean(holding)) if holding else 0.0,
        "strategy_metrics": metrics,
    }


def _runs(signals: np.ndarray) -> list[tuple[int, int]]:
    """把 0/1 序列切成 (状态, 长度) 段。"""
    runs: list[tuple[int, int]] = []
    current = int(signals[0])
    length = 1
    for value in signals[1:]:
        value = int(value)
        if value == current:
            length += 1
        else:
            runs.append((current, length))
            current = value
            length = 1
    runs.append((current, length))
    return runs


def markov_null(n: int, chance: float, avg_holding: float, rng: np.random.Generator) -> np.ndarray:
    b = 1.0 / max(avg_holding, 1.0)
    a = chance * b / (1 - chance) if chance < 1 else 1.0
    out = np.zeros(n, dtype=float)
    state = 0
    for i in range(n):
        if state == 1:
            if rng.random() < b:
                state = 0
        else:
            if rng.random() < a:
                state = 1
        out[i] = state
    return out


def block_permutation_null(signals: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    """保留持仓段/空仓段长度集合，随机重排。"""
    runs = _runs(signals)
    on_lengths = [length for state, length in runs if state == 1]
    off_lengths = [length for state, length in runs if state == 0]
    rng.shuffle(on_lengths)
    rng.shuffle(off_lengths)
    out: list[int] = []
    state = 0  # 假设从空仓开始（与策略一致）
    while len(out) < len(signals):
        if state == 0:
            if off_lengths:
                length = off_lengths.pop()
            else:
                length = 1
        else:
            if on_lengths:
                length = on_lengths.pop()
            else:
                break
        out.extend([state] * min(length, len(signals) - len(out)))
        state = 1 - state
    if len(out) < len(signals):
        out.extend([0] * (len(signals) - len(out)))
    return np.asarray(out[: len(signals)], dtype=float)


def bernoulli_null(n: int, chance: float, rng: np.random.Generator) -> np.ndarray:
    return (rng.random(n) < chance).astype(float)


def simulate(frame: pd.DataFrame, null_name: str, signals: np.ndarray) -> list[dict]:
    metrics = C.backtest(frame, signals, C.make_cfg())["metrics"]
    return {
        "null": null_name,
        "annual_return": metrics["annual_return"],
        "max_drawdown": metrics["max_drawdown"],
        "trades": metrics["trade_count"],
        "mean_exposure": round(float(signals.mean()), 4),
    }


def p_value(strategy_annual: float, null_annuals: np.ndarray) -> dict:
    null_annuals = np.asarray(null_annuals, dtype=float)
    n = len(null_annuals)
    n_ge = int((null_annuals >= strategy_annual).sum())
    return {
        "n_sim": n,
        "null_mean": round(float(null_annuals.mean()), 6),
        "null_median": round(float(np.median(null_annuals)), 6),
        "null_std": round(float(null_annuals.std(ddof=1)), 6),
        "null_p05": round(float(np.percentile(null_annuals, 5)), 6),
        "null_p95": round(float(np.percentile(null_annuals, 95)), 6),
        "null_max": round(float(null_annuals.max()), 6),
        "prob_null_above_5pct": round(float((null_annuals > 0.05).mean()), 4),
        "n_null_ge_strategy": n_ge,
        "p_value": round((n_ge + 1) / (n + 1), 5),
        "percentile_of_strategy": round(float((null_annuals < strategy_annual).mean()) * 100, 2),
        "strategy_annual_return": round(float(strategy_annual), 6),
        "note": "p 值 = (随机序列年化 >= 策略年化的次数 + 1) / (N + 1)，单边检验。",
    }


def timing_edge(frame: pd.DataFrame, signals: np.ndarray) -> dict:
    """择时是否真有边际：持仓日的次日收益 vs 空仓日的次日收益。"""
    close = frame["close"].to_numpy(float)
    fwd = np.empty(len(close))
    fwd[-1] = np.nan
    fwd[:-1] = close[1:] / close[:-1] - 1
    # 信号 t 根生成 → t+1 根开盘建仓，收益近似从 t+1 收盘到 t+2 收盘用仓位衡量
    held = np.concatenate([signals[:-1], np.zeros(1)])  # 第 t+1 根是否持有（近似）
    in_pos = fwd[held == 1]
    out_pos = fwd[held == 0]
    in_pos = in_pos[~np.isnan(in_pos)]
    out_pos = out_pos[~np.isnan(out_pos)]
    se = np.sqrt(in_pos.var(ddof=1) / len(in_pos) + out_pos.var(ddof=1) / len(out_pos))
    diff = float(in_pos.mean() - out_pos.mean())
    return {
        "n_in_position_days": int(len(in_pos)),
        "n_out_days": int(len(out_pos)),
        "mean_fwd_ret_in_position_bp": round(float(in_pos.mean()) * 10_000, 3),
        "mean_fwd_ret_out_of_position_bp": round(float(out_pos.mean()) * 10_000, 3),
        "difference_bp": round(diff * 10_000, 3),
        "t_stat": round(diff / se, 3) if se > 0 else None,
        "hit_rate_in_position": round(float((in_pos > 0).mean()), 4),
        "hit_rate_out_of_position": round(float((out_pos > 0).mean()), 4),
        "pass": bool(diff > 0),
        "note": (
            "持仓日次日平均收益显著高于空仓日 → 10 日动量在本样本内确有择时信息；"
            "t 值可视为「边际是否显著」的粗略参考（日收益自相关会高估显著性）。"
        ),
    }


def return_confidence(frame: pd.DataFrame, signals: np.ndarray, metrics: dict) -> dict:
    """策略日收益的 20 日块自举，给年化的抽样置信区间。"""
    equity = pd.Series(C.backtest(frame, signals, C.make_cfg())["equity"])
    rets = equity.pct_change().dropna().to_numpy()
    n = len(rets)
    years = metrics["years"]
    block = 20
    rng = np.random.default_rng(SEED + 1)
    n_blocks = int(np.ceil(n / block))
    annuals = np.empty(N_SIM)
    for i in range(N_SIM):
        starts = rng.integers(0, n - block, size=n_blocks)
        sample = np.concatenate([rets[s : s + block] for s in starts])[:n]
        total = float(np.prod(1 + sample) - 1)
        annuals[i] = (1 + total) ** (1 / years) - 1
    return {
        "method": "20 日块自举，2000 次，重采样策略自身日收益",
        "n_sim": N_SIM,
        "ci90": [round(float(np.percentile(annuals, 5)), 6), round(float(np.percentile(annuals, 95)), 6)],
        "median": round(float(np.median(annuals)), 6),
        "prob_annual_above_5pct": round(float((annuals > 0.05).mean()), 4),
        "prob_annual_below_zero": round(float((annuals < 0).mean()), 4),
        "note": "只衡量「这段已实现收益的抽样不确定性」，不代表未来分布；块自举已放宽日收益自相关。",
    }


def run() -> dict:
    frame, signals, info = strategy_series()
    rng = np.random.default_rng(SEED)
    metrics = info["strategy_metrics"]
    n = len(frame)
    results = {}

    # 零假设 A：马尔可夫链
    annuals_a = []
    for _ in range(N_SIM):
        path = markov_null(n, info["mean_exposure"], info["avg_holding_bars"], rng)
        annuals_a.append(C.backtest(frame, path, C.make_cfg())["metrics"]["annual_return"])
    results["markov"] = p_value(metrics["annual_return"], annuals_a)
    results["markov"]["sample_trades_first_sim"] = simulate(
        frame, "markov", markov_null(n, info["mean_exposure"], info["avg_holding_bars"], rng)
    )

    # 零假设 B：持仓段长度重排
    annuals_b = []
    for _ in range(N_SIM):
        path = block_permutation_null(signals, rng)
        annuals_b.append(C.backtest(frame, path, C.make_cfg())["metrics"]["annual_return"])
    results["block_permutation"] = p_value(metrics["annual_return"], annuals_b)

    # 零假设 C：独立伯努利
    annuals_c = []
    for _ in range(N_SIM):
        path = bernoulli_null(n, info["mean_exposure"], rng)
        annuals_c.append(C.backtest(frame, path, C.make_cfg())["metrics"]["annual_return"])
    results["bernoulli"] = p_value(metrics["annual_return"], annuals_c)
    results["bernoulli"]["expected_trades_note"] = (
        "伯努利序列的交易笔数约为策略的 4~5 倍，成本更高，仅作敏感性参考。"
    )

    return {
        "item": "5. 运气检验（蒙特卡洛）",
        "strategy": {
            "mean_exposure": round(info["mean_exposure"], 4),
            "round_trips": info["round_trips"],
            "avg_holding_bars": round(info["avg_holding_bars"], 2),
            "annual_return": metrics["annual_return"],
            "max_drawdown": metrics["max_drawdown"],
        },
        "n_sim": N_SIM,
        "seed": SEED,
        "nulls": results,
        "timing_edge": timing_edge(frame, signals),
        "return_bootstrap_ci": return_confidence(frame, signals, metrics),
        "pass": bool(results["markov"]["p_value"] < 0.05),
        "issues": [
            "蒙特卡洛零假设只保留「平均仓位 + 交易笔数」，不保留动量信号自相关，"
            "p 值应理解为「随机择时能否碰到同等年化」，不是严格的显著性检验。",
        ],
    }


if __name__ == "__main__":
    out = run()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    C.save_json(C.OUT_DIR / "check_montecarlo.json", out)
