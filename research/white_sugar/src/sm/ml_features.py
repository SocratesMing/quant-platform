"""机器学习共用模块：因果特征工程 + 标签 + walk-forward 引擎 + 预测缓存。

本模块是 ml_svm / ml_gbdt / ml_rf / ml_lstm 四个模型的共享底座，包含三部分：

1. 特征工程 :func:`build_features`
   - 45 个特征：多周期收益/动量、MA/EMA 偏离、ATR%、ADX/DI、RSI、布林 %B/带宽、
     唐奇安位置、MACD、量能/持仓量 z-score、结算价基差代理、星期/月份、
     棉花(CF0)/玉米(C0)/淀粉(CS0) 的收益与价格比值。
   - **全部因果**：只使用当前 bar 及之前的数据（rolling 以当根为右端点，最多
     ``shift(1)``），没有任何 ``shift(-n)`` / 中心化窗口。唯一用到未来数据的是
     :func:`build_labels`（训练标签），它只在训练时调用，绝不出现在预测路径里。

2. 标签 :func:`build_labels`
   5 日远期收益（``close[t+h]/close[t]-1``）按 ATR 归一化后三分类：
   ``+1 / 0 / -1``，阈值来自配置 ``threshold``（默认 0.004）。

3. walk-forward 预测引擎 :func:`ml_targets`（模型只需提供 ``fit_predict``）
   - 预测日 t 的训练样本末端 ``train_end <= t - horizon - embargo``，
     即标签窗口 [i+1, i+horizon] 完全落在 t-embargo 之前；
   - 标准化器只用训练集拟合（各模型在 ``fit_predict`` 内完成）；
   - 每 ``retrain_days`` 个交易日重训一次，训练集只增不改；
   - 输出 target ∈ {-1,0,1} / score=P(涨)-P(跌) / confidence=|score| / 中文 reason；
   - 预测缓存 ``data/cache/preds_<key>.parquet``，按「行数+首尾日期+参数+跨品种
     数据指纹」失效，daily 运行可直接复用（同一天重复调用不会重训）。
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

from . import indicators as I
from .config import load_config, project_path

FEATURE_VERSION = 1

# 共享默认参数（模型 DEFAULT_PARAMS 会合并这些；config.yaml 中的同名参数优先）
ML_DEFAULT_PARAMS: dict[str, Any] = {
    "horizon": 10,           # 标签远期天数（v2 调参：5→10，OOS 方向命中率提升）
    "threshold": 0.003,      # ATR 归一化后的方向阈值（v2：0.004→0.003）
    "train_min": 600,        # 首次预测所需最少训练样本
    "train_window": 500,     # 滚动训练窗口上限（只用最近 N 个可用样本，0=扩张窗口）
    "retrain_days": 63,      # 重训间隔（交易日）
    "embargo": 6,            # 训练标签窗口与预测日之间的隔离天数
    "pred_start": "2021-01-04",  # walk-forward 预测起点（数据不足时自动后移）
    "enter_score": 0.30,     # |score| 达到该值才开仓
    "exit_score": 0.12,      # |score| 低于该值离场
    "min_hold": 3,           # 最小持有交易日（抑制换手）
    "force_score": 0.55,     # 最小持有期内允许反向换仓的强信号阈值
    "prob_min": 0.0,         # 可选：最大类概率低于该值时不产生方向分（强信号门槛）
    "feature_subset": None,  # 可选：只用指定特征子集（特征选择，抑制高维噪声过拟合）
    "use_cache": True,       # 是否读写 data/cache/preds_<key>.parquet
}

# 特征列（顺序即模型输入顺序，共 45 个）
FEATURE_COLUMNS: list[str] = [
    # ---- 收益 / 动量（5）
    "ret_1", "ret_5", "ret_10", "ret_20", "ret_60",
    # ---- 价格结构（2）
    "gap_1", "close_loc",
    # ---- 均线偏离 / 斜率（6）
    "ma5_dev", "ma20_dev", "ma60_dev", "ema12_26", "ma20_slope", "ma60_slope",
    # ---- 趋势效率 / 波动（5）
    "er_20", "atr_pct", "atr_rank_60", "hl_range", "vol_z_20",
    # ---- 量能 / 持仓（5）
    "vol_ma5_20", "hold_chg_1", "hold_chg_5", "hold_z_20", "basis",
    # ---- MACD / RSI / 布林 / 唐奇安 / ADX（9）
    "macd_dif", "macd_hist", "rsi_14", "boll_pct_b", "boll_bw",
    "donch_pos_20", "donch_pos_55", "adx_14", "di_diff",
    # ---- 日历（4）
    "weekday_sin", "weekday_cos", "month_sin", "month_cos",
    # ---- 跨品种（9）
    "cf0_ret_5", "cf0_ret_20", "c0_ret_5", "c0_ret_20", "cs0_ret_5", "cs0_ret_20",
    "cf0_ratio_dev", "c0_ratio_dev", "cs0_ratio_dev",
]

CROSS_CODES = ("CF0", "C0", "CS0")
CROSS_MAX_RET = 0.08  # 跨品种原始主连异常日收益清洗阈值

# 趋势/动量特征子集：45 个全特征在 600~1300 条训练样本上维度过高，ML 模型默认
# 只用这 12 个方向性特征（特征选择，与回测区间无关）。可通过 params["feature_subset"]
# 覆盖为 None（用全部 45 个）或自定义列表。
MOMENTUM_FEATURES: list[str] = [
    "ret_5", "ret_10", "ret_20", "ret_60",
    "ma20_dev", "ma60_dev",
    "donch_pos_20", "donch_pos_55",
    "adx_14", "di_diff", "rsi_14", "boll_pct_b",
]


# ======================================================================
# 基础工具
# ======================================================================
def _arr(df: pd.DataFrame, col: str) -> np.ndarray:
    """取数值列，缺失列返回 NaN 数组。"""
    if df is None or col not in df.columns:
        return np.full(0 if df is None else len(df), np.nan)
    return pd.to_numeric(df[col], errors="coerce").to_numpy(dtype="float64")


def _s(x) -> pd.Series:
    return pd.Series(np.asarray(x, dtype="float64"))


def _rolling_zscore(x, n: int = 120, min_periods: int = 60, clip: float = 5.0) -> np.ndarray:
    """滚动 z-score（窗口 n，最少 min_periods 根；只使用过去数据）。"""
    s = _s(x)
    mean = s.rolling(n, min_periods=min_periods).mean()
    std = s.rolling(n, min_periods=min_periods).std(ddof=0)
    out = I.safe_div((s - mean).to_numpy(), std.to_numpy())
    return np.clip(out, -clip, clip)


def clean_cross(df: pd.DataFrame, max_ret: float = CROSS_MAX_RET) -> pd.DataFrame:
    """清洗跨品种原始主连的异常价（换月/数据错误）。

    做法：|日收益| > max_ret 的交易日视为异常，把该日收盘置为前一有效收盘
    （等价于把异常收益归零），再做前向填充。只改动收益异常点，不影响正常价格。
    """
    if df is None or len(df) == 0 or "close" not in df.columns:
        return df
    out = df.copy()
    close = pd.to_numeric(out["close"], errors="coerce")
    ret = close.pct_change()
    bad = ret.abs() > float(max_ret)
    if bool(bad.any()):
        close = close.mask(bad).ffill()
        out["close"] = close
    return out


# ======================================================================
# 跨品种特征
# ======================================================================
def _cross_features(df: pd.DataFrame, cross: dict[str, pd.DataFrame] | None) -> pd.DataFrame:
    """把 CF0/C0/CS0 对齐到白糖交易日，生成跨品种收益 / 比值特征（因果）。"""
    n = len(df)
    dates = df["date"].astype(str).to_numpy()
    m_close = _arr(df, "close")
    base = pd.DataFrame({"date": dates, "m_close": m_close})
    cols: dict[str, np.ndarray] = {}
    for code in CROSS_CODES:
        lo = code.lower()
        cdf = (cross or {}).get(code)
        sub = pd.DataFrame()
        if cdf is not None and len(cdf) and {"date", "close"}.issubset(cdf.columns):
            cdf = clean_cross(cdf)
            sub = cdf[["date", "close"]].copy()
            sub["date"] = sub["date"].astype(str)
            sub = sub.rename(columns={"close": f"{lo}_close"})
            sub = sub.drop_duplicates(subset="date", keep="last")
        if len(sub):
            base = base.merge(sub, on="date", how="left")
            # 跨品种节假日缺失：有限前向填充（绝不回填未来值）
            base[f"{lo}_close"] = pd.to_numeric(base[f"{lo}_close"], errors="coerce").ffill(limit=3)
        else:
            base[f"{lo}_close"] = np.nan
    for code in CROSS_CODES:
        lo = code.lower()
        cs = pd.to_numeric(base.get(f"{lo}_close"), errors="coerce") if f"{lo}_close" in base else _s(np.full(n, np.nan))
        cols[f"{lo}_ret_5"] = cs.pct_change(5).to_numpy()
        cols[f"{lo}_ret_20"] = cs.pct_change(20).to_numpy()
        ratio = np.log(base["m_close"].to_numpy(float) / cs.to_numpy(float))
        cols[f"{lo}_ratio_dev"] = _rolling_zscore(ratio, 120, 60)
    out = pd.DataFrame(cols)
    # 比值列命名与 FEATURE_COLUMNS 对齐：m_a_ratio_dev / m_y_ratio_dev / m_b_ratio_dev
    return out


# ======================================================================
# 特征工程（因果）
# ======================================================================
def build_features(df: pd.DataFrame, cross: dict[str, pd.DataFrame] | None = None) -> pd.DataFrame:
    """构建 45 个因果特征，返回与 df 同 index / 同长度的 DataFrame（只含特征列）。"""
    if df is None or len(df) == 0:
        return pd.DataFrame(columns=FEATURE_COLUMNS)
    n = len(df)
    o, h, l, c = _arr(df, "open"), _arr(df, "high"), _arr(df, "low"), _arr(df, "close")
    v, hold, settle = _arr(df, "volume"), _arr(df, "hold"), _arr(df, "settle")
    cs = _s(c)
    out: dict[str, np.ndarray] = {}

    # ---------------- 收益 / 动量 ----------------
    for nd in (1, 5, 10, 20, 60):
        out[f"ret_{nd}"] = cs.pct_change(nd).to_numpy()
    # 隔夜跳空
    prev_c = cs.shift(1)
    out["gap_1"] = np.clip(I.safe_div(o, prev_c.to_numpy()) - 1.0, -0.25, 0.25)
    # 收盘在当日区间中的位置，[-1, 1]
    out["close_loc"] = np.clip(2.0 * I.safe_div(c - l, h - l) - 1.0, -1.0, 1.0)

    # ---------------- 均线 / 斜率 ----------------
    ma5, ma20, ma60 = I.sma(c, 5), I.sma(c, 20), I.sma(c, 60)
    out["ma5_dev"] = I.safe_div(c, ma5) - 1.0
    out["ma20_dev"] = I.safe_div(c, ma20) - 1.0
    out["ma60_dev"] = I.safe_div(c, ma60) - 1.0
    ema12, ema26 = I.ema(c, 12), I.ema(c, 26)
    out["ema12_26"] = I.safe_div(ema12, ema26) - 1.0
    out["ma20_slope"] = I.rolling_slope(c, 20)
    out["ma60_slope"] = I.rolling_slope(c, 60)
    out["er_20"] = I.efficiency_ratio(c, 20)

    # ---------------- 波动率 ----------------
    a = I.atr(h, l, c, 14)
    atr_p = I.safe_div(a, c)
    out["atr_pct"] = atr_p
    out["atr_rank_60"] = np.clip(2.0 * I.rolling_pct_rank(atr_p, 60) - 1.0, -1.0, 1.0)
    out["hl_range"] = np.clip(I.safe_div(h - l, c), 0.0, 0.3)

    # ---------------- 量能 / 持仓 ----------------
    log_v = np.log(np.maximum(v, 1.0))
    out["vol_z_20"] = _rolling_zscore(log_v, 20, 20, clip=5.0)
    out["vol_ma5_20"] = I.safe_div(I.sma(v, 5), I.sma(v, 20)) - 1.0
    hs = _s(hold)
    out["hold_chg_1"] = np.clip(hs.pct_change(1).to_numpy(), -1.0, 1.0)
    out["hold_chg_5"] = np.clip(hs.pct_change(5).to_numpy(), -1.0, 1.0)
    out["hold_z_20"] = _rolling_zscore(np.log(np.maximum(hold, 1.0)), 20, 20, clip=5.0)
    # 结算价基差代理（后复权后 settle 与 close 同尺度；0/缺失用前值补齐）
    settle_s = pd.Series(settle).where(lambda x: x > 0).ffill(limit=3)
    out["basis"] = I.safe_div(c - settle_s.to_numpy(), c)

    # ---------------- 动量指标 ----------------
    dif, _dea, hist = I.macd(c)
    out["macd_dif"] = I.safe_div(dif, c)
    out["macd_hist"] = I.safe_div(hist, c)
    out["rsi_14"] = I.rsi(c, 14) / 100.0
    _mid, _up, _lo, bw, pct_b = I.boll(c, 20, 2.0)
    out["boll_pct_b"] = np.clip(pct_b, -0.5, 1.5)
    out["boll_bw"] = bw
    du20, dl20 = I.donchian(h, l, 20)
    out["donch_pos_20"] = np.clip(I.safe_div(c - dl20, du20 - dl20), -0.5, 1.5)
    du55, dl55 = I.donchian(h, l, 55)
    out["donch_pos_55"] = np.clip(I.safe_div(c - dl55, du55 - dl55), -0.5, 1.5)
    adx_v, pdi, mdi = I.adx(h, l, c, 14)
    out["adx_14"] = adx_v / 100.0
    out["di_diff"] = (pdi - mdi) / 100.0

    # ---------------- 日历 ----------------
    dt = pd.to_datetime(df["date"], errors="coerce")
    wd = dt.dt.weekday.to_numpy(dtype="float64")
    mo = dt.dt.month.to_numpy(dtype="float64")
    out["weekday_sin"] = np.sin(2.0 * np.pi * wd / 5.0)
    out["weekday_cos"] = np.cos(2.0 * np.pi * wd / 5.0)
    out["month_sin"] = np.sin(2.0 * np.pi * (mo - 1.0) / 12.0)
    out["month_cos"] = np.cos(2.0 * np.pi * (mo - 1.0) / 12.0)

    feats = pd.DataFrame(out, index=df.index)
    cross_feats = _cross_features(df, cross)
    if len(cross_feats):
        cross_feats.index = feats.index
        feats = pd.concat([feats, cross_feats], axis=1)
    # 统一列顺序、只保留特征列
    for col in FEATURE_COLUMNS:
        if col not in feats.columns:
            feats[col] = np.nan
    return feats[FEATURE_COLUMNS]


def feature_columns(df: pd.DataFrame | None = None) -> list[str]:
    """返回特征列清单；传入特征表时只返回实际存在的列（保持固定顺序）。"""
    if df is None:
        return list(FEATURE_COLUMNS)
    have = set(df.columns)
    cols = [c for c in FEATURE_COLUMNS if c in have]
    return cols if cols else list(FEATURE_COLUMNS)


# ======================================================================
# 标签
# ======================================================================
def build_labels(
    df: pd.DataFrame,
    horizon: int = 5,
    threshold: float = 0.004,
    atr_n: int = 14,
    atr_window: int = 250,
) -> pd.Series:
    """远期收益的 ATR 归一化三分类标签（仅供训练使用，默认 10 日）。

    计算口径：
        fwd[t]  = close[t+h] / close[t] - 1             # 远期收益
        atr[t]  = ATR(14)[t] / close[t]                 # 当日 ATR%（波动率）
        ref[t]  = atr[t] 的过去 atr_window 日滚动中位数  # 只看过去，因果
        norm[t] = fwd[t] * ref[t] / atr[t]              # ATR 归一化远期收益
        label[t] = +1 if norm[t] >= threshold
                   -1 if norm[t] <= -threshold
                    0 否则
    含义：把高波动区间的远期收益按波动率压缩、低波动区间放大，使 ±threshold
    在不同波动环境下代表相同的「风险调整后方向强度」。末尾 horizon 根无标签（NaN）。

    注意：标签含未来收益，只能在训练集上使用；预测路径只调用 build_features。
    """
    n = len(df)
    if n == 0:
        return pd.Series(dtype="float64")
    h = max(1, int(horizon))
    c = pd.to_numeric(df["close"], errors="coerce")
    high = _arr(df, "high")
    low = _arr(df, "low")
    close = _arr(df, "close")
    fwd = (c.shift(-h) / c - 1.0).to_numpy(dtype="float64")
    atr_p = I.atr_pct(high, low, close, int(atr_n))
    ref = (
        pd.Series(atr_p)
        .rolling(int(atr_window), min_periods=60)
        .median()
        .to_numpy(dtype="float64")
    )
    # ATR 归一化：ref/atr 的比值只在两者都有效时使用，否则退化为原始远期收益
    scale = I.safe_div(ref, atr_p, fill=1.0)
    scale = np.where(np.isfinite(scale) & (scale > 0), scale, 1.0)
    norm = fwd * scale
    lab = np.zeros(n, dtype="float64")
    thr = float(threshold)
    valid = np.isfinite(norm)
    lab[valid & (norm >= thr)] = 1.0
    lab[valid & (norm <= -thr)] = -1.0
    lab[~np.isfinite(fwd)] = np.nan  # 末尾 horizon 根无标签
    return pd.Series(lab, index=df.index, name="label")


# ======================================================================
# 跨品种数据加载（模块级缓存，供模型 targets(df) 使用）
# ======================================================================
_CROSS_CACHE: dict[str, Any] = {}


def load_cross() -> dict[str, pd.DataFrame]:
    """懒加载跨品种日线（CF0/C0/CS0），进程内缓存。"""
    if "cross" in _CROSS_CACHE:
        return _CROSS_CACHE["cross"]
    cross: dict[str, pd.DataFrame] = {}
    try:
        from .data import load_all

        bundle = load_all(load_config(), refresh=False, intraday=False)
        cross = bundle.get("cross", {}) or {}
    except Exception:  # noqa: BLE001 - 跨品种缺失时降级为纯 SR 特征
        cross = {}
    _CROSS_CACHE["cross"] = cross
    return cross


def _frame_digest(df: pd.DataFrame, cols: tuple[str, ...] = ("open", "high", "low", "close", "volume", "hold")) -> str:
    """行情数值摘要：价格/量能任一变化都会改变指纹（防止复权重算后误用旧预测缓存）。"""
    h = hashlib.sha1()
    for col in cols:
        if df is not None and col in df.columns:
            arr = pd.to_numeric(df[col], errors="coerce").fillna(0.0).to_numpy(dtype="float64")
            h.update(np.round(arr, 4).astype("float64").tobytes())
    return h.hexdigest()[:12]


def cross_fingerprint(cross: dict[str, pd.DataFrame] | None) -> dict[str, list]:
    out: dict[str, list] = {}
    for code, cdf in (cross or {}).items():
        if cdf is None or len(cdf) == 0:
            out[str(code)] = [0, "", "", ""]
        else:
            out[str(code)] = [
                int(len(cdf)),
                str(cdf["date"].iloc[0]),
                str(cdf["date"].iloc[-1]),
                _frame_digest(cdf, ("close",)),
            ]
    return out


# ======================================================================
# 预测缓存
# ======================================================================
def data_fingerprint(
    df: pd.DataFrame,
    params: dict[str, Any] | None = None,
    cross: dict[str, pd.DataFrame] | None = None,
) -> str:
    """数据 + 参数指纹：行数、首尾日期、行情数值摘要、特征版本、参数、跨品种摘要。"""
    dates = df["date"].astype(str)
    safe_params = {}
    for k, v in sorted((params or {}).items()):
        if isinstance(v, (int, float, str, bool)) or v is None:
            safe_params[str(k)] = round(float(v), 6) if isinstance(v, float) else v
        else:
            safe_params[str(k)] = str(v)
    payload = {
        "v": FEATURE_VERSION,
        "rows": int(len(df)),
        "first": str(dates.iloc[0]),
        "last": str(dates.iloc[-1]),
        "data_digest": _frame_digest(df),
        "params": safe_params,
        "cross": cross_fingerprint(cross),
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def cache_path(key: str, cache_dir: str | Path | None = None) -> Path:
    d = Path(cache_dir) if cache_dir else project_path("data/cache")
    return d / f"preds_{key}.parquet"


def load_predictions_cache(path: Path, fingerprint: str, n: int) -> pd.DataFrame | None:
    """读取缓存；指纹/长度不符返回 None。"""
    p = Path(path)
    if not p.exists():
        return None
    try:
        cached = pd.read_parquet(p)
    except Exception:  # noqa: BLE001 - 缓存损坏时重算
        return None
    need = {"date", "target", "score", "confidence", "fingerprint"}
    if not need.issubset(cached.columns) or len(cached) != n:
        return None
    if set(cached["fingerprint"].astype(str).unique().tolist()) != {str(fingerprint)}:
        return None
    out = cached.drop(columns=["fingerprint"]).copy()
    if "reason" not in out.columns:
        out["reason"] = ""
    return out[["date", "target", "score", "confidence", "reason"]].reset_index(drop=True)


def save_predictions_cache(
    path: Path,
    fingerprint: str,
    preds: pd.DataFrame,
) -> None:
    p = Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        out = preds.copy()
        out["fingerprint"] = str(fingerprint)
        out.to_parquet(p, index=False)
    except Exception:  # noqa: BLE001 - 缓存失败不影响主流程
        pass


# ======================================================================
# 目标仓位状态机（抑制过度换手）
# ======================================================================
def targets_from_scores(scores: np.ndarray, params: dict[str, Any] | None = None) -> np.ndarray:
    """由方向得分序列生成 -1/0/1 目标仓位（含最小持有期/离场阈值）。"""
    p = {**ML_DEFAULT_PARAMS, **(params or {})}
    enter = float(p["enter_score"])
    exit_ = float(p["exit_score"])
    min_hold = int(p["min_hold"])
    force = float(p["force_score"])
    pos = 0
    held = 0
    out = np.zeros(len(scores), dtype=int)
    for i, s in enumerate(np.asarray(scores, dtype="float64")):
        if not np.isfinite(s):
            s = 0.0
        if pos == 0:
            new = 1 if s >= enter else (-1 if s <= -enter else 0)
        elif s * pos >= exit_:                 # 同向信号仍足够强 → 继续持有
            new = pos
        elif abs(s) < exit_:                   # 信号衰减到离场区 → 平仓
            new = 0
        elif held < min_hold and s * pos > -force:   # 最小持有期内不因噪声反向
            new = pos
        elif abs(s) >= enter:                  # 反向信号足够强 → 换向
            new = 1 if s > 0 else -1
        else:                                  # 反向但不强 → 离场观望
            new = 0
        if new != pos:
            pos = new
            held = 0
        else:
            held += 1
        out[i] = pos
    return out


# ======================================================================
# walk-forward 引擎
# ======================================================================
# fit_predict(X, y, train_idx, pred_idx) -> 概率矩阵 (len(pred_idx), 3)，列顺序 [P(跌), P(平), P(涨)]
FitPredict = Callable[[np.ndarray, np.ndarray, np.ndarray, np.ndarray], np.ndarray]


def _reason_text(
    display_name: str,
    probs_row: np.ndarray,
    n_train: int,
    retrain_date: str,
) -> str:
    """中文决策理由（≤60 字），probs 顺序为 [P(跌), P(平), P(涨)]。"""
    p_down, p_flat, p_up = (float(x) for x in probs_row[:3])
    return (
        f"{display_name}：P(涨)={p_up:.2f} P(平)={p_flat:.2f} P(跌)={p_down:.2f}，"
        f"训练样本{n_train}，重训日{retrain_date}"
    )


def _empty_targets(df: pd.DataFrame, note: str = "") -> pd.DataFrame:
    n = len(df)
    return pd.DataFrame(
        {
            "date": df["date"].astype(str).to_numpy() if n else np.array([]),
            "target": np.zeros(n, dtype=int),
            "score": np.zeros(n, dtype="float64"),
            "confidence": np.zeros(n, dtype="float64"),
            "reason": np.array([note] * n, dtype=object) if n else np.array([], dtype=object),
        }
    )


def _walk_forward(
    df: pd.DataFrame,
    X: np.ndarray,
    y: np.ndarray,
    fit_predict: FitPredict,
    params: dict[str, Any],
    display_name: str,
) -> pd.DataFrame:
    """核心 walk-forward 循环：滚动重训 + 严格 embargo + 目标仓位状态机。"""
    n = len(df)
    dates = df["date"].astype(str).to_numpy()
    horizon = int(params["horizon"])
    embargo = int(params["embargo"])
    train_min = int(params["train_min"])
    retrain_days = max(1, int(params["retrain_days"]))
    pred_start = str(params.get("pred_start") or "2021-01-04")

    out = _empty_targets(df, "训练样本不足，空仓")
    feat_ok = np.isfinite(X).all(axis=1)
    label_ok = np.isfinite(y)
    usable = feat_ok & label_ok

    # 首个可预测日：日期 >= pred_start 且可用训练样本 >= train_min
    start_idx = int(np.searchsorted(dates, pred_start))
    first_t = None
    for t in range(max(0, start_idx), n):
        te = t - horizon - embargo          # 训练集最后一个样本索引（含）
        if te < 0:
            continue
        if int(usable[: te + 1].sum()) >= train_min and bool(feat_ok[t]):
            first_t = t
            break
    if first_t is None:
        return out

    scores = np.zeros(n, dtype="float64")
    probs_all = np.full((n, 3), np.nan, dtype="float64")
    ntrain_all = np.zeros(n, dtype=int)
    rdate_all = np.array([""] * n, dtype=object)
    predicted = np.zeros(n, dtype=bool)

    # 分块滚动重训：块边界只与预测起点索引有关（不依赖未来数据）
    chunk_starts = list(range(first_t, n, retrain_days))
    for t0 in chunk_starts:
        t1 = min(t0 + retrain_days, n)
        te = t0 - horizon - embargo
        if te < 0:
            continue
        train_idx = np.where(usable[: te + 1])[0]
        # 首次预测样本门槛按「累计可用样本」判断（train_min），滚动窗口只限制实际入模样本
        if len(train_idx) < train_min:
            continue
        # 滚动训练窗口：只用最近 train_window 个样本（抑制早期 regime 过拟合）
        tw = int(params.get("train_window", 0) or 0)
        if tw > 0 and len(train_idx) > tw:
            train_idx = train_idx[-tw:]
        pred_idx = np.array([t for t in range(t0, t1) if feat_ok[t]], dtype=int)
        if len(pred_idx) == 0:
            continue
        probs = np.asarray(fit_predict(X, y, train_idx, pred_idx), dtype="float64")
        if probs.shape != (len(pred_idx), 3):
            raise ValueError(
                f"{display_name}: fit_predict 返回概率形状 {probs.shape}，"
                f"应为 {(len(pred_idx), 3)}"
            )
        if not np.all(np.isfinite(probs)):
            probs = np.nan_to_num(probs, nan=0.0, posinf=0.0, neginf=0.0)
        rdate = str(dates[t0])
        prob_min = float(params.get("prob_min", 0.0) or 0.0)
        for r, t in enumerate(pred_idx):
            probs_all[t] = probs[r]
            s = float(probs[r, 2] - probs[r, 0])
            if prob_min > 0.0 and float(probs[r].max()) < prob_min:
                s = 0.0  # 置信度不足 → 不产生方向分
            scores[t] = s
            ntrain_all[t] = len(train_idx)
            rdate_all[t] = rdate
            predicted[t] = True

    # 状态机只在「有预测」的连续行上推进；未预测行保持空仓
    asserted_scores = np.where(predicted, scores, np.nan)
    tgts = targets_from_scores(asserted_scores, params)
    out["target"] = tgts.astype(int)
    out["score"] = np.where(predicted, scores, 0.0)
    out["confidence"] = np.abs(out["score"].to_numpy(dtype="float64"))

    reason_arr = np.array([""] * n, dtype=object)
    for t in np.where(predicted)[0]:
        reason_arr[t] = _reason_text(display_name, probs_all[t], int(ntrain_all[t]), str(rdate_all[t]))
    out["reason"] = reason_arr
    # 未预测行给出说明（最新一根若未预测，日报能看到原因）
    for t in range(n):
        if not predicted[t]:
            if t >= first_t:
                reason_arr[t] = reason_arr[t] or "特征缺失，空仓"
            else:
                reason_arr[t] = "训练样本不足，空仓"
    out["reason"] = reason_arr
    return out


def ml_targets(
    key: str,
    display_name: str,
    df: pd.DataFrame,
    fit_predict: FitPredict,
    *,
    params: dict[str, Any] | None = None,
    cross: dict[str, pd.DataFrame] | None = None,
    cache_dir: str | Path | None = None,
) -> pd.DataFrame:
    """模型 targets() 的统一实现：特征 → 标签 → walk-forward → 缓存。"""
    p = {**ML_DEFAULT_PARAMS, **(params or {})}
    if df is None or len(df) == 0:
        return _empty_targets(pd.DataFrame({"date": []}), "")
    if cross is None:
        cross = load_cross()
    try:
        feats = build_features(df, cross)
    except Exception:  # noqa: BLE001 - 特征异常时退化为全空仓，不中断整条流水线
        return _empty_targets(df, "特征计算失败，空仓")
    labels = build_labels(df, int(p["horizon"]), float(p["threshold"]))
    cols = feature_columns(feats)
    subset = p.get("feature_subset")
    if subset:
        keep = set(subset)
        sub_cols = [c for c in cols if c in keep]
        if len(sub_cols) >= 5:
            cols = sub_cols
    X = feats[cols].to_numpy(dtype="float64")
    y = labels.to_numpy(dtype="float64")
    fp = data_fingerprint(df, p, cross)
    path = cache_path(key, cache_dir)
    if bool(p.get("use_cache", True)):
        cached = load_predictions_cache(path, fp, len(df))
        if cached is not None:
            return cached
    try:
        preds = _walk_forward(df, X, y, fit_predict, p, display_name)
    except Exception as exc:  # noqa: BLE001 - 单模型异常不影响其他模型
        preds = _empty_targets(df, f"{display_name}训练失败，空仓({type(exc).__name__})")
        if bool(p.get("use_cache", True)):
            return preds
    if bool(p.get("use_cache", True)):
        save_predictions_cache(path, fp, preds)
    return preds
