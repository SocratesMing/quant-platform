"""生猪注册仓单数据：读取、清洗、与日线对齐、构造仓单压力因子。

仓单（注册仓单数量）反映交割库可交割库存：仓单高/增加通常意味着供给压力（偏空），
仓单低/减少意味着可交割货源偏紧（偏多）。本模块把它转成 [-1, 1] 的仓单分数：
    - 水平分位：120 日分位越低越偏多；
    - 20 日变化：仓单增加偏空、减少偏多（用 120 日变化标准差标准化）。

防未来函数：仓单日报一般在收盘后公布，因此策略信号默认使用「上一交易日已公布」的仓单
（as-of 对齐 + 滞后 1 个交易日），不使用当日未知数据。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd


def load_receipts(path: str | Path) -> pd.DataFrame:
    """读取清洗后的仓单 CSV（date, receipt, receipt_chg_5, receipt_chg_20, receipt_pct_120）。"""
    p = Path(path)
    if not p.exists():
        return pd.DataFrame(columns=["date", "receipt", "receipt_chg_5", "receipt_chg_20", "receipt_pct_120"])
    df = pd.read_csv(p)
    df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
    for col in ("receipt", "receipt_chg_5", "receipt_chg_20", "receipt_pct_120"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    return df.sort_values("date").reset_index(drop=True)


def build_receipt_features(receipts: pd.DataFrame, lookback: int = 120) -> pd.DataFrame:
    """在仓单序列上构造因果特征与仓单分数（同日收盘后可用，策略里再做 1 日滞后）。"""
    if receipts is None or len(receipts) == 0:
        return pd.DataFrame(columns=["date", "receipt", "receipt_chg_20", "receipt_pct", "receipt_score"])
    df = receipts.copy()
    df["date_ts"] = pd.to_datetime(df["date"])
    df = df.sort_values("date_ts").drop_duplicates("date_ts", keep="last")
    s = pd.to_numeric(df["receipt"], errors="coerce")
    pct = s.rolling(lookback, min_periods=max(20, lookback // 3)).apply(
        lambda a: float((a <= a[-1]).mean()), raw=True
    )
    chg20 = s.diff(20)
    vol = chg20.rolling(lookback, min_periods=max(20, lookback // 3)).std(ddof=0)
    z_chg = chg20 / vol.replace(0.0, np.nan)
    level = -(2.0 * (pct - 0.5)).clip(-1.0, 1.0)          # 高分位 -> 偏空
    change = -(np.clip(z_chg, -2.0, 2.0) / 2.0)           # 增加 -> 偏空
    score = (0.6 * level + 0.4 * change).clip(-1.0, 1.0)
    out = pd.DataFrame(
        {
            "date": df["date"].to_numpy(),
            "date_ts": df["date_ts"].to_numpy(),
            "receipt": s.to_numpy(),
            "receipt_chg_20": chg20.to_numpy(),
            "receipt_pct": pct.to_numpy(),
            "receipt_score": score.to_numpy(),
        }
    )
    return out


def align_receipts(dates, receipts: pd.DataFrame, *, lag_days: int = 1) -> pd.DataFrame:
    """把仓单特征 as-of 对齐到日线日期，并滞后 lag_days 个交易日（默认 1，防未来函数）。

    返回与 dates 等长的 DataFrame：receipt, receipt_pct, receipt_chg_20, receipt_score, receipt_available。
    缺失（早期无仓单数据）填 NaN/0 并标记不可用，策略会自动降低仓单权重。
    """
    lag_days = int(lag_days)
    out = pd.DataFrame({"date": pd.to_datetime(pd.Series(dates)).dt.strftime("%Y-%m-%d")})
    feats = build_receipt_features(receipts)
    if feats.empty:
        out["receipt"] = np.nan
        out["receipt_pct"] = np.nan
        out["receipt_chg_20"] = np.nan
        out["receipt_score"] = 0.0
        out["receipt_available"] = False
        return out

    left = out.copy()
    left["date_ts"] = pd.to_datetime(left["date"])
    right = feats[["date_ts", "receipt", "receipt_pct", "receipt_chg_20", "receipt_score"]].sort_values("date_ts")
    merged = pd.merge_asof(
        left.sort_values("date_ts"),
        right,
        on="date_ts",
        direction="backward",
        allow_exact_matches=True,
    )
    merged = merged.sort_values("date_ts").reset_index(drop=True)
    if lag_days > 0:
        # 再滞后 N 个交易日：使用 T-N 日盘后已公布的仓单
        for col in ("receipt", "receipt_pct", "receipt_chg_20", "receipt_score"):
            merged[col] = merged[col].shift(lag_days)
    merged["receipt_available"] = merged["receipt_score"].notna()
    merged["receipt_score"] = merged["receipt_score"].fillna(0.0)
    return merged[["date", "receipt", "receipt_pct", "receipt_chg_20", "receipt_score", "receipt_available"]]
