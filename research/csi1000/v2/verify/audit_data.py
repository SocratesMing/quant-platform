"""v2 审计 1：数据与时间对齐独立检查。

产物：out/data_audit.json（脚本自身打印摘要）
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import FEATURES, OUT, V1_DATA, load_features, window, START, END  # noqa: E402

OUT.mkdir(exist_ok=True)


def premium_alignment(f: pd.DataFrame, code: str) -> dict:
    """核心：premium 是否只含 t 日收盘后可知信息。

    若 NAV 是 T 日盘后公布（同一天对齐），premium 的日变化应远小于价格日收益；
    若 NAV 实际滞后一天，premium_t ≈ price_t / nav_{t-1}，其变化会与当日收益同量级。
    """
    r = f["raw_close"].pct_change()
    dp = f["premium"].diff()
    # 事件日（份额折算）会污染，先剔除 |dp|>2% 的极端值
    mask = dp.abs() < 0.02
    corr_t = float(np.corrcoef(dp[mask].fillna(0), r[mask].fillna(0))[0, 1])
    std_ratio = float(dp[mask].std() / r[mask].std())
    fwd = f["raw_close"].pct_change().shift(-1)
    corr_fwd = float(np.corrcoef(f["premium"].fillna(0), fwd.fillna(0))[0, 1])
    # 同日：premium 已包含当日价格变化，故 dp 与当日收益弱相关才是同一天对齐
    return {
        "code": code,
        "premium_std": float(f["premium"].std()),
        "premium_change_std": float(dp[mask].std()),
        "raw_daily_return_std": float(r.std()),
        "std_ratio_dp_over_ret": std_ratio,
        "corr_dp_vs_same_day_return": corr_t,
        "corr_premium_vs_next_day_return": corr_fwd,
        "verdict": "同一天对齐（无 T+1 净值前视）" if std_ratio < 0.25 else "疑似净值滞后/错位",
    }


def event_days(f: pd.DataFrame, code: str) -> list[dict]:
    """识别 premium 极端日及其前后价格尺度变化，判断是否份额折算日。"""
    out = []
    for i in range(1, len(f)):
        p, p0 = f["premium"].iloc[i], f["premium"].iloc[i - 1]
        if abs(p) > 0.05 and np.isfinite(p):
            out.append(
                {
                    "date": str(f["date"].iloc[i].date()),
                    "premium": round(float(p), 4),
                    "premium_prev": round(float(p0), 4),
                    "raw_close": float(f["raw_close"].iloc[i]),
                    "nav": float(f["nav"].iloc[i]),
                    "raw_close_prev": float(f["raw_close"].iloc[i - 1]),
                    "nav_prev": float(f["nav"].iloc[i - 1]),
                    "price_scale_jump": round(float(f["raw_close"].iloc[i] / f["raw_close"].iloc[i - 1]), 4),
                    "nav_scale_jump": round(float(f["nav"].iloc[i] / f["nav"].iloc[i - 1]), 4),
                }
            )
    return out


def nav_checks(f: pd.DataFrame) -> dict:
    return {
        "nav_missing": int(f["nav"].isna().sum()),
        "nav_nonpositive": int((f["nav"] <= 0).sum()),
        "nav_duplicate_dates": int(f["date"].duplicated().sum()),
        "dates_sorted": bool(f["date"].is_monotonic_increasing),
        "nav_stale_but_price_move_gt_0.5pct": int(
            ((f["nav"].diff() == 0) & (f["raw_close"].pct_change().abs() > 0.005)).sum()
        ),
        "premium_abs_gt_1pct_days": int((f["premium"].abs() > 0.01).sum()),
        "premium_abs_gt_2pct_days": int((f["premium"].abs() > 0.02).sum()),
        "open_high_low_zero": int(((f[["open", "high", "low", "close"]] <= 0).any(axis=1)).sum()),
        "volume_zero_days": int((f["volume"] <= 0).sum()),
        "amount_zero_days": int((f["amount"] <= 0).sum()),
        "amount_vs_volume_consistency": float(
            (f["amount"] / (f["volume"] * f["raw_close"])).replace([np.inf, -np.inf], np.nan).median()
        ),
    }


def rebuild_features(raw: pd.DataFrame, nav: pd.DataFrame, index: pd.DataFrame) -> pd.DataFrame:
    """独立重建特征（与 v2 的 prep 独立实现）：严格 (1+r)/(1+idx) 前复权 + premium。"""
    m = raw.merge(index[["date", "close"]].rename(columns={"close": "index_close"}), on="date", how="left")
    m["raw_ret"] = m["close"].pct_change()
    m["idx_ret"] = m["index_close"].pct_change()
    score = (1 + m["raw_ret"]) / (1 + m["idx_ret"]) - 1
    events = list(m.index[score.abs() > 0.15])
    factors = {e: float(1 + score.loc[e]) for e in events}
    for col in ("open", "high", "low", "close"):
        for e in events:
            m.loc[: e - 1, col] = m.loc[: e - 1, col] * factors[e]
    m = m.merge(nav, on="date", how="left")
    m = m.merge(
        index[["date", "close", "volume"]].rename(columns={"close": "index_close2", "volume": "index_volume"}),
        on="date", how="left",
    )
    m["raw_close"] = m["close"]
    for e in events:  # 逆变换回折算前原始价
        m.loc[m.index < e, "raw_close"] = m.loc[m.index < e, "raw_close"] / factors[e]
    m["premium"] = m["raw_close"] / m["nav"] - 1
    return m, [{"date": str(m.loc[e, "date"].date()), "factor": round(factors[e], 6)} for e in events]


def main() -> None:
    report: dict = {"checks": {}, "notes": []}
    v1_index = pd.read_csv(V1_DATA / "csi1000_index_000852.csv", parse_dates=["date"])

    for code in ("512100", "159845"):
        f = load_features(code)
        print(f"\n{'='*72}\n{code}: {len(f)} 行 {f.date.iloc[0].date()} → {f.date.iloc[-1].date()}")
        checks = {
            "rows": len(f),
            "date_range": [str(f.date.iloc[0].date()), str(f.date.iloc[-1].date())],
            "premium_alignment": premium_alignment(f, code),
            "premium_extreme_days": event_days(f, code),
            "nav": nav_checks(f),
        }
        # 512100 5y 窗口根数
        w = window(f)
        checks["window_rows"] = len(w)
        checks["window_range"] = [str(w.date.iloc[0].date()), str(w.date.iloc[-1].date())]

        # close / raw_close 隐含因子：应分段常数（只在折算日跳变）
        ratio = (f["close"] / f["raw_close"]).to_numpy()
        steps = [i for i in range(1, len(ratio)) if abs(ratio[i] / ratio[i - 1] - 1) > 1e-4]
        checks["close_raw_ratio_steps"] = [
            {"date": str(f.date.iloc[i].date()), "before": round(ratio[i - 1], 6), "after": round(ratio[i], 6)}
            for i in steps
        ]
        # 折算日收益连续性：折算日 return 应与指数收益同量级
        ret = f["close"].pct_change()
        idx_ret = f["index_close"].pct_change()
        jump_days = [str(f.date.iloc[i].date()) for i in steps if abs(ret.iloc[i] - idx_ret.iloc[i]) > 0.05]
        checks["remaining_split_gaps"] = jump_days

        # index 对齐：与 v1 index CSV 逐日核对
        merged = f.merge(v1_index[["date", "close"]].rename(columns={"close": "v1_idx"}), on="date", how="left")
        checks["index_close_mismatch_days"] = int(
            ((merged["index_close"] - merged["v1_idx"]).abs() > 1e-6).sum()
        )
        checks["index_volume_zero_days"] = int((f["index_volume"] <= 0).sum())

        # 与 v1 前复权价比对（仅 512100）
        if code == "512100":
            v1 = pd.read_csv(V1_DATA / "csi1000_etf_512100_qfq.csv", parse_dates=["date"])
            mm = f.merge(v1[["date", "close"]].rename(columns={"close": "v1_close"}), on="date")
            mm = mm[(mm.date >= START) & (mm.date <= END)]
            checks["v1_qfq_compare"] = {
                "rows": len(mm),
                "identical": bool(np.allclose(mm.close, mm.v1_close)),
                "pre_split_ratio_median": float(
                    (mm[mm.date < "2022-09-05"].close / mm[mm.date < "2022-09-05"].v1_close).median()
                ),
                "post_split_ratio_median": float(
                    (mm[mm.date >= "2022-09-05"].close / mm[mm.date >= "2022-09-05"].v1_close).median()
                ),
            }

        # 独立重建（用本地 raw + nav + v1 index），与交付特征逐列比对
        raw_name = "csi1000_etf_512100.csv" if code == "512100" else "csi1000_etf_159845_raw.csv"
        raw_path = V1_DATA / raw_name
        if raw_path.exists() and (FEATURES / f"nav_{code}.csv").exists():
            raw = pd.read_csv(raw_path, parse_dates=["date"])
            nav = pd.read_csv(FEATURES / f"nav_{code}.csv", parse_dates=["date"])
            rebuilt, events = rebuild_features(raw, nav, v1_index)
            rebuilt = rebuilt[(rebuilt.date >= f.date.iloc[0]) & (rebuilt.date <= f.date.iloc[-1])]
            cmp = f.merge(rebuilt[["date", "close", "raw_close", "premium"]], on="date", suffixes=("", "_rb"))
            checks["rebuild"] = {
                "events": events,
                "rows_compared": len(cmp),
                "close_max_abs_diff": float((cmp["close"] - cmp["close_rb"]).abs().max()),
                "raw_close_max_abs_diff": float((cmp["raw_close"] - cmp["raw_close_rb"]).abs().max()),
                "premium_max_abs_diff": float((cmp["premium"] - cmp["premium_rb"]).abs().max()),
                "premium_diff_gt_1bp_days": int(((cmp["premium"] - cmp["premium_rb"]).abs() > 1e-4).sum()),
            }
            # 折算日 volume 水平断裂（份额折算会改变股数，amount 不受影响）
            breaks = []
            for e in events:
                d = pd.Timestamp(e["date"])
                if d in set(f["date"]):
                    i = int(f.index[f["date"] == d][0])
                    breaks.append(
                        {
                            "date": e["date"],
                            "volume_jump": round(float(f["volume"].iloc[i] / f["volume"].iloc[i - 1]), 4),
                            "amount_jump": round(float(f["amount"].iloc[i] / f["amount"].iloc[i - 1]), 4),
                        }
                    )
            checks["split_volume_breaks"] = breaks

        report["checks"][code] = checks
        print(json.dumps(checks, ensure_ascii=False, indent=1, default=str)[:4000])

    (OUT / "data_audit.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"\n写入 {OUT / 'data_audit.json'}")


if __name__ == "__main__":
    main()
