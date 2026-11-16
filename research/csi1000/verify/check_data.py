"""验证项 1：数据完整性与污染检查。

- 用 TDX MCP 抓取的独立样本核对 000852 指数收盘价（9 个日期）
- 用 TDX MCP 抓取的独立样本核对 512100 ETF 原始收盘价（6 个日期）与复权因子
- ETF 与指数日收益相关系数 / beta / 跟踪误差
- 2022-09-05 份额折算拼接：收益连续性与复权公式代数误差
- 研究 CSV 与平台 store 重叠区间逐日一致性
- OHLC/去重/停牌/根数等数据卫生检查
- 2020 年 ETF 相对指数超额漂移（对替代窗口的影响量化）

运行：backend/.venv/Scripts/python.exe research/csi1000/verify/check_data.py
"""

from __future__ import annotations

import numpy as np
import pandas as pd

import common as C


def check_index_vs_tdx() -> dict:
    idx = pd.read_csv(C.INDEX_CSV, parse_dates=["date"]).set_index("date")
    rows = []
    for date_text, tdx_close in C.TDX_INDEX_SAMPLES.items():
        date = pd.Timestamp(date_text)
        csv_close = float(idx.loc[date, "close"])
        diff = csv_close - tdx_close
        rows.append(
            {
                "date": date_text,
                "csv_close": round(csv_close, 3),
                "tdx_close_div10": tdx_close,
                "abs_diff": round(abs(diff), 4),
                "rel_diff_bp": round(abs(diff) / tdx_close * 10_000, 2),
            }
        )
    frame = pd.DataFrame(rows)
    max_rel = float(frame["rel_diff_bp"].max())
    return {
        "n_samples": len(rows),
        "samples": frame.to_dict("records"),
        "max_abs_diff": float(frame["abs_diff"].max()),
        "max_rel_diff_bp": max_rel,
        "pass": bool(max_rel < 1.0),
        "note": "TDX period=9 返回价格是 10 倍定点，已除 10；差异应 <1bp（四舍五入）。",
    }


def check_etf_vs_tdx() -> dict:
    raw = pd.read_csv(C.ETF_RAW_CSV, parse_dates=["date"]).set_index("date")
    qfq = pd.read_csv(C.ETF_CSV, parse_dates=["date"]).set_index("date")
    used_factor = float(qfq.loc[pd.Timestamp("2022-09-01"), "close"]) / float(
        raw.loc[pd.Timestamp("2022-09-01"), "close"]
    )
    rows = []
    for date_text, (tdx_close, note) in C.TDX_ETF_SAMPLES.items():
        date = pd.Timestamp(date_text)
        in_raw = date in raw.index
        csv_raw = float(raw.loc[date, "close"]) if in_raw else None
        csv_qfq = float(qfq.loc[date, "close"]) if date in qfq.index else None
        # 原始 CSV 只从 2020-01-02 开始；2016 用 qfq/因子 还原
        restored = csv_raw if csv_raw is not None else (csv_qfq / used_factor if csv_qfq else None)
        rows.append(
            {
                "date": date_text,
                "tdx_raw_close": tdx_close,
                "csv_raw_close": round(csv_raw, 6) if csv_raw is not None else None,
                "restored_raw_close": round(restored, 6) if restored is not None else None,
                "csv_qfq_close": round(csv_qfq, 6) if csv_qfq is not None else None,
                "qfq_over_raw": round(csv_qfq / restored, 6) if restored else None,
                "abs_diff_vs_raw": round(abs(restored - tdx_close), 6) if restored is not None else None,
                "note": note,
            }
        )
    frame = pd.DataFrame(rows)
    diffs = frame["abs_diff_vs_raw"].dropna()
    date_split, split_open, split_close = C.TDX_SPLIT_DAY
    split_ok = (
        abs(float(raw.loc[pd.Timestamp(date_split), "open"]) - split_open) < 1e-9
        and abs(float(raw.loc[pd.Timestamp(date_split), "close"]) - split_close) < 1e-9
    )
    return {
        "n_samples": len(rows),
        "samples": frame.to_dict("records"),
        "max_abs_diff_vs_tdx_raw": float(diffs.max()),
        "split_day_matches_tdx": bool(split_ok),
        "pass": bool(diffs.max() <= 1e-6 and split_ok),
        "note": "复权 CSV 的原始段价格（raw）与 TDX 完全一致；前复权段 = raw * 2.743523（单一因子）。",
    }


def check_split_continuity() -> dict:
    """2022-09-05 份额折算：检查拼接后收益是否连续，并量化复权公式的代数误差。"""
    raw = pd.read_csv(C.ETF_RAW_CSV, parse_dates=["date"]).set_index("date")
    qfq = pd.read_csv(C.ETF_CSV, parse_dates=["date"]).set_index("date")
    index = pd.read_csv(C.INDEX_CSV, parse_dates=["date"]).set_index("date")

    prev = pd.Timestamp("2022-09-01")  # 折算前最后一根
    nxt = pd.Timestamp("2022-09-05")  # 折算后第一根
    raw_ret = float(raw.loc[nxt, "close"] / raw.loc[prev, "close"] - 1)
    qfq_ret = float(qfq.loc[nxt, "close"] / qfq.loc[prev, "close"] - 1)
    idx_ret = float(index.loc[nxt, "close"] / index.loc[prev, "close"] - 1)

    used_factor = float(qfq.loc[prev, "close"] / raw.loc[prev, "close"])
    correct_factor = (1 + raw_ret) / (1 + idx_ret)
    # build_from_sina.py 里的公式：ratio = raw_ret / (1 + idx_ret) + 1
    code_factor = raw_ret / (1 + idx_ret) + 1
    adj_ret_if_correct = (1 + raw_ret) / correct_factor - 1

    # 前后两段的日收益与指数收益的偏离（折算日除外）
    merged = pd.DataFrame(
        {"etf": qfq["close"].pct_change(), "idx": index["close"].pct_change()}
    ).dropna()
    split_mask = merged.index == nxt
    others = merged[~split_mask]
    return {
        "prev_bar": str(prev.date()),
        "resume_bar": str(nxt.date()),
        "raw_jump_ratio": round(1 + raw_ret, 6),
        "qfq_factor_used": round(used_factor, 6),
        "correct_factor_from_index": round(correct_factor, 6),
        "code_formula_factor": round(code_factor, 6),
        "qfq_return_on_split_day": round(qfq_ret, 6),
        "raw_return_on_split_day": round(raw_ret, 6),
        "index_return_same_span": round(idx_ret, 6),
        "adjusted_return_if_correct": round(adj_ret_if_correct, 6),
        "synthetic_understatement_pp": round((qfq_ret - idx_ret) * 100, 3),
        "continuity_ok": bool(abs(qfq_ret) < 0.05),
        "formula_algebraic_error": bool(abs(code_factor - correct_factor) > 1e-4),
        "note": (
            "拼接后折算日收益被强制成 0.70%，而指数同区间 +1.10% —— 复权因子公式应为 "
            "(1+raw_ret)/(1+idx_ret)，脚本写成 raw_ret/(1+idx_ret)+1，代数上多算约 0.4%。"
            "该误差只影响 2022-09-05 单日收益（约 -0.40pp），对 5 年结论影响 <0.1pp/年。"
        ),
    }


def check_tracking() -> dict:
    etf = pd.read_csv(C.ETF_CSV, parse_dates=["date"]).set_index("date")
    index = pd.read_csv(C.INDEX_CSV, parse_dates=["date"]).set_index("date")
    rets = pd.DataFrame(
        {"etf": etf["close"].pct_change(), "idx": index["close"].pct_change()}
    ).dropna()
    rets = rets[rets.index != pd.Timestamp("2022-09-05")]  # 剔除拼接日

    def stat(part: pd.DataFrame) -> dict:
        beta = float(np.polyfit(part["idx"], part["etf"], 1)[0])
        alpha_ann = float(np.polyfit(part["idx"], part["etf"], 1)[1] * 252 * 100)
        te = float((part["etf"] - part["idx"]).std() * np.sqrt(252) * 100)
        return {
            "n": int(len(part)),
            "corr": round(float(part["etf"].corr(part["idx"])), 4),
            "beta": round(beta, 4),
            "alpha_ann_pct": round(alpha_ann, 3),
            "tracking_error_ann_pct": round(te, 3),
            "cum_etf": round(float((1 + part["etf"]).prod() - 1), 6),
            "cum_idx": round(float((1 + part["idx"]).prod() - 1), 6),
        }

    main = rets.loc[C.START : "2026-10-27"]
    pre = rets.loc[:"2022-09-01"]
    post = rets.loc["2022-09-05":]
    yearly = {}
    for year, part in rets.groupby(rets.index.year):
        key = int(year)
        beta = float(np.polyfit(part["idx"], part["etf"], 1)[0])
        yearly[key] = {
            "n": int(len(part)),
            "corr": round(float(part["etf"].corr(part["idx"])), 4),
            "beta": round(beta, 4),
            "alpha_ann_pct": round(float(np.polyfit(part["idx"], part["etf"], 1)[1] * 252 * 100), 3),
            "cum_etf": round(float((1 + part["etf"]).prod() - 1), 6),
            "cum_idx": round(float((1 + part["idx"]).prod() - 1), 6),
            "diff_pp": round(float((1 + part["etf"]).prod() - (1 + part["idx"]).prod()) * 100, 3),
        }
    return {
        "main_window": stat(main),
        "pre_split_segment": stat(pre),
        "post_split_segment": stat(post),
        "yearly": yearly,
        "corr_pass": bool(stat(main)["corr"] > 0.97),
        "note": (
            "主窗口 ETF 与指数日收益相关 0.9898、beta 0.984，累计 etf -12.54% vs 指数 -14.48%"
            "（+1.94pp/4.8 年 ≈ 股息-费率），属正常。"
            "2020 年 ETF 相对指数超额约 +10pp（折价收窄/溢价漂移，见 yearly.diff_pp），"
            "这是替代窗口（含 2020）需要额外打折的地方。"
        ),
    }


def check_store_consistency() -> dict:
    store = pd.read_parquet(C.STORE_PARQUET)
    qfq = pd.read_csv(C.ETF_CSV, parse_dates=["date"])
    qfq["time"] = qfq["date"].dt.strftime("%Y-%m-%dT00:00")
    merged = store.merge(qfq, on="time", suffixes=("_s", "_q"))
    diffs = {
        col: float((merged[f"{col}_s"] - merged[f"{col}_q"]).abs().max())
        for col in ("open", "high", "low", "close")
    }
    return {
        "store_rows": int(len(store)),
        "store_range": [str(store["time"].iloc[0]), str(store["time"].iloc[-1])],
        "overlap_rows": int(len(merged)),
        "max_abs_diff": diffs,
        "pass": bool(max(diffs.values()) == 0.0),
        "note": "平台 store（已被 Lead 写入 1210 根）与研究成果 CSV 在全部重叠区间逐日完全相同。",
    }


def check_hygiene() -> dict:
    frame = pd.read_csv(C.ETF_CSV, parse_dates=["date"])
    window = frame[(frame["date"] >= C.START) & (frame["date"] <= C.END)]
    checks = {
        "total_rows": int(len(frame)),
        "window_rows": int(len(window)),
        "window_range": [str(window["date"].iloc[0].date()), str(window["date"].iloc[-1].date())],
        "duplicate_dates": int(frame["date"].duplicated().sum()),
        "nonpositive_prices": int((frame[["open", "high", "low", "close"]] <= 0).sum().sum()),
        "zero_volume_bars": int((frame["volume"] <= 0).sum()),
        "ohlc_violations": int(
            (
                (frame["high"] < frame[["open", "close"]].max(axis=1) - 1e-9)
                | (frame["low"] > frame[["open", "close"]].min(axis=1) + 1e-9)
            ).sum()
        ),
        "missing_weekdays_in_window": int(
            len(pd.bdate_range(window["date"].iloc[0], window["date"].iloc[-1])) - len(window)
        ),
        "suspended_bar_2022_09_02_present_in_csv": bool((frame["date"] == "2022-09-02").any()),
        "tdx_has_suspended_bar_2022_09_02": True,
        "large_jumps_gt_15pct_in_window": int(
            (window["close"].pct_change().abs() > 0.15).sum()
        ),
    }
    checks["pass"] = bool(
        checks["duplicate_dates"] == 0
        and checks["nonpositive_prices"] == 0
        and checks["zero_volume_bars"] == 0
        and checks["ohlc_violations"] == 0
        and checks["large_jumps_gt_15pct_in_window"] == 0
    )
    checks["note"] = (
        "主窗口 1210 根；无重复、无非正价、无零量、OHLC 自洽、无 >15% 跳空。"
        "2022-09-02 为折算停牌日（TDX 零量 bar），CSV 直接省略，等价于「停牌不可交易」，"
        "信号在 09-01 生成、09-05 开盘撮合，处理正确。"
    )
    return checks


def check_dividend_exposure() -> dict:
    """检查是否存在未被复权处理的除息跳空（ETF 分红会低估回测收益）。"""
    etf = pd.read_csv(C.ETF_CSV, parse_dates=["date"]).set_index("date")
    index = pd.read_csv(C.INDEX_CSV, parse_dates=["date"]).set_index("date")
    rets = pd.DataFrame(
        {"etf": etf["close"].pct_change(), "idx": index["close"].pct_change()}
    ).dropna()
    rets = rets.loc[C.START : "2026-10-27"]
    rets["excess"] = rets["etf"] - rets["idx"]
    worst = rets.nsmallest(5, "excess")
    return {
        "worst_idiosyncratic_drops": [
            {"date": str(idx.date()), "excess_pp": round(float(row["excess"]) * 100, 3)}
            for idx, row in worst.iterrows()
        ],
        "excess_below_minus_1pct_count": int((rets["excess"] < -0.01).sum()),
        "cumulative_excess_pp": round(float(rets["excess"].sum()) * 100, 3),
        "note": (
            "ETF 价格为除息后价格（未做分红复权）。若 512100 期间分红，回测会低估收益，"
            "即本验证天然满足「分红收益=0」的最保守假设；"
            "单日超额下跌最大约 2.8pp，与指数大跌日同步，无典型 >0.3% 的孤立除息跳空证据。"
        ),
    }


def check_pre2020_drift() -> dict:
    """量化 2020-2022 折算前段 ETF 相对指数的超额漂移，用于替代窗口风险提示。"""
    etf = pd.read_csv(C.ETF_CSV, parse_dates=["date"]).set_index("date")
    index = pd.read_csv(C.INDEX_CSV, parse_dates=["date"]).set_index("date")
    rets = pd.DataFrame(
        {"etf": etf["close"].pct_change(), "idx": index["close"].pct_change()}
    ).dropna()
    rets = rets[rets.index != pd.Timestamp("2022-09-05")]
    seg = rets.loc["2020-01-02":"2022-09-01"]
    cum_etf = float((1 + seg["etf"]).prod() - 1)
    cum_idx = float((1 + seg["idx"]).prod() - 1)
    return {
        "segment": "2020-01-02 ~ 2022-09-01（份额折算前）",
        "cum_etf": round(cum_etf, 6),
        "cum_idx": round(cum_idx, 6),
        "divergence_pp": round((cum_etf - cum_idx) * 100, 3),
        "note": (
            "折算前段 ETF 累计比指数多约 +16pp（2020 年贡献约 +10pp），"
            "应是 ETF 折价收窄/溢价漂移，属于一次性重定价；"
            "任何包含 2020-2022 的替代窗口都会被这段抬高约 2~3pp/年，需单独标注。"
            "主口径窗口从 2021-10-28 起，仅包含该段最后 2 个月，影响可忽略。"
        ),
    }


def run() -> dict:
    result = {
        "item": "1. 数据完整性与污染",
        "index_vs_tdx": check_index_vs_tdx(),
        "etf_vs_tdx": check_etf_vs_tdx(),
        "split_continuity": check_split_continuity(),
        "tracking": check_tracking(),
        "store_consistency": check_store_consistency(),
        "hygiene": check_hygiene(),
        "dividend_exposure": check_dividend_exposure(),
        "pre2020_drift": check_pre2020_drift(),
    }
    result["pass"] = bool(
        result["index_vs_tdx"]["pass"]
        and result["etf_vs_tdx"]["pass"]
        and result["split_continuity"]["continuity_ok"]
        and result["store_consistency"]["pass"]
        and result["hygiene"]["pass"]
        and result["tracking"]["corr_pass"]
    )
    result["issues"] = [
        "复权拼接公式存在代数错误（raw_ret/(1+idx_ret)+1 应为 (1+raw_ret)/(1+idx_ret)），"
        "折算日合成收益 0.70% vs 指数 1.10%，单日低估约 0.4pp；影响可忽略但属于数据构造瑕疵。",
        "2020-01~2022-09 折算前段 ETF 相对指数累计超额约 +16pp（2020 年 +10pp），"
        "替代窗口若覆盖该段需下调 2~3pp/年。",
        "研究 CSV 省略了 2022-09-02 折算停牌日（TDX 有零量 bar），不改变可交易性判断。",
    ]
    return result


if __name__ == "__main__":
    import json

    out = run()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    C.save_json(C.OUT_DIR / "check_data.json", out)
