"""每日信号流水线：取数 → 盘中合成 → 全部模型信号 → 综合信号 → 落盘 → 日报。

典型用法（在项目根目录执行）::

    python scripts/run_daily.py                      # 刷新数据 + 今日 14:45 盘中信号 + 日报
    python scripts/run_daily.py --no-refresh         # 只用本地缓存（离线 / 复盘）
    python scripts/run_daily.py --date 2026-11-05    # 指定交易日
    python scripts/run_daily.py --at 14:30 --intraday  # 指定 5 分钟线截断时点（历史回放）
    python scripts/run_daily.py --no-report          # 只落盘信号，不生成日报

流水线步骤：
    1. :func:`load_market_data` 调用 :func:`sm.data.load_all` 读取日线 / 跨品种 / 5 分钟线；
    2. :func:`prepare_market_data` 用 ``sm.data.intraday_bar`` + ``append_provisional_bar``
       合成当日 14:45 的盘中 bar（provisional=True，data_cutoff 取最后一根 5 分钟线时间）；
       5 分钟线不可用时降级为日线收盘，并在 ``warnings`` 中标注；
    3. :func:`build_pipeline_models` 用 :mod:`sm.models.registry` 构建模型（模块未就绪
       时容错跳过），并按 registry 顺序统一包装 ``ensemble`` 综合信号；
    4. 逐个模型调用 ``latest_signal`` 得到 :class:`sm.signals.DailySignal`，
       同时计算样本外回测指标与图表所需的历史序列；
    5. :func:`build_composite` 汇总加权得分 / 同向模型数 / 行情状态；
    6. :func:`persist_signals` 写 ``output/signals/latest.json``、
       ``output/signals/YYYY-MM-DD.csv``、``output/signals/history.csv``（按日期+模型去重）；
    7. 调用 :func:`sm.report.render_report` 生成 Markdown / HTML / Excel 日报与图表。

本模块只读取 ``sm`` 核心接口，不修改它们；模型未就绪（例如 registry 里某些 key
的模块还没实现）时属于预期降级，会有 warning 进入报告。
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

from . import data as D
from . import indicators as I
from .backtest import FuturesSpec, run_backtest
from .config import get, load_config, project_path
from .evaluate import equity_metrics, format_num, format_pct
from .models.base import BaseModel
from .report import DISCLAIMER, render_report
from .signals import (
    DailySignal,
    action_from_positions,
    position_from_score,
)

LOG = logging.getLogger(__name__)

# ---------------------------------------------------------------- 常量
CHART_DAYS = 250
TRADING_DAYS = 252
FALLBACK_MODEL_ORDER = ["trend", "swing", "oscillation", "ml_svm", "ml_lstm", "ml_gbdt", "ml_rf"]
PERIOD_PREFIX = {"全样本": "all", "样本内": "is", "样本外": "oos"}
METRIC_KEYS = [
    "ret",
    "ann",
    "mdd",
    "sharpe",
    "calmar",
    "win_rate",
    "profit_factor",
    "trades",
    "exposure",
]

SIGNAL_CSV_COLS = [
    "signal_date",
    "generated_at",
    "model_key",
    "display_name",
    "family",
    "current_position",
    "target_position",
    "action",
    "action_cn",
    "score",
    "confidence",
    "reason",
    "last_price",
    "provisional",
    "data_cutoff",
    "oos_ann",
    "oos_mdd",
    "oos_sharpe",
    "oos_trades",
]

# 模型注册表导入守卫：核心 registry 出现导入问题时整个日报不应崩，
# 只降级为「无模型」并发 warning（真正的修复由 Lead 在核心文件完成）。
try:  # pragma: no cover - 取决于核心文件状态
    from .models.registry import MODEL_ORDER, build_models, model_metric_periods

    _REGISTRY_IMPORT_ERROR: str | None = None
except Exception as exc:  # noqa: BLE001
    _REGISTRY_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"
    LOG.warning("模型注册表不可用，将降级运行：%s", _REGISTRY_IMPORT_ERROR)
    MODEL_ORDER = list(FALLBACK_MODEL_ORDER)

    def build_models(cfg, *, include_ensemble=True, strict=False):  # type: ignore[misc]
        return {}, [f"模型注册表导入失败：{_REGISTRY_IMPORT_ERROR}"]

    def model_metric_periods(cfg):  # type: ignore[misc]
        return _default_metric_periods(cfg)


def _default_metric_periods(cfg: Mapping[str, Any]) -> dict[str, tuple[str | None, str | None]]:
    return {
        "全样本": (get(cfg, "evaluation.start"), None),
        "样本内": (get(cfg, "evaluation.start"), get(cfg, "evaluation.is_end")),
        "样本外": (get(cfg, "evaluation.oos_start"), None),
    }


# ======================================================================
# 1. 基础工具
# ======================================================================
def now_cn() -> datetime:
    return D.now_cn()


def _date_str(value: Any) -> str:
    return pd.Timestamp(value).strftime("%Y-%m-%d")


def _now_iso(now: datetime | None = None) -> str:
    return (now or now_cn()).isoformat(timespec="seconds")


def _json_safe(obj: Any) -> Any:
    """把 numpy / NaN / 不可序列化对象转成标准 JSON 值。"""
    if obj is None or isinstance(obj, (str, bool)):
        return obj
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        f = float(obj)
        return f if math.isfinite(f) else None
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [_json_safe(v) for v in obj.tolist()]
    if isinstance(obj, (pd.Timestamp, datetime)):
        return obj.isoformat()
    return str(obj)


def resolve_output_dirs(cfg: Mapping[str, Any], output_dir: str | Path | None = None) -> dict[str, Path]:
    """解析输出目录并创建：output/{signals,reports,figures,backtest}。"""
    base = Path(output_dir) if output_dir else project_path(get(cfg, "report.output_dir", "output"))
    dirs = {
        "root": base,
        "signals": base / "signals",
        "reports": base / "reports",
        "figures": base / "figures",
        "backtest": base / "backtest",
    }
    for path in dirs.values():
        path.mkdir(parents=True, exist_ok=True)
    return dirs


# ======================================================================
# 2. 取数 + 盘中合成
# ======================================================================
@dataclass
class PreparedMarket:
    """行情准备结果：含（可能）盘中合成 bar 的日线 DataFrame。"""

    df: pd.DataFrame
    session_date: str
    provisional: bool
    data_cutoff: str
    data_mode: str          # intraday / daily_close / fallback_daily
    data_mode_cn: str
    intraday: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    requested_session_date: str = ""


def load_market_data(
    cfg: Mapping[str, Any],
    *,
    refresh: bool | None = None,
    refresh_intraday: bool | None = None,
    intraday: bool = True,
) -> dict[str, Any]:
    """按配置读取全部行情（支持离线 --no-refresh）。"""
    if refresh is None:
        refresh = bool(get(cfg, "data.refresh_on_daily_run", True))
    if refresh_intraday is None:
        refresh_intraday = bool(refresh) and bool(get(cfg, "data.intraday_refresh", True))
    return D.load_all(
        cfg,
        refresh=bool(refresh),
        intraday=bool(intraday),
        refresh_intraday=bool(refresh_intraday),
    )


def resolve_session_date(
    daily: pd.DataFrame,
    intraday: pd.DataFrame | None = None,
    session_date: Any | None = None,
    now: datetime | None = None,
) -> str:
    """确定信号所属交易日。

    - 显式传入 ``session_date`` 时直接使用；
    - 否则取「今天」：若今天有日线或 5 分钟线数据就用今天，否则退到最近一个交易日。
    """
    if daily is None or len(daily) == 0:
        raise RuntimeError("日线数据为空，无法确定信号交易日")
    if session_date:
        return _date_str(session_date)
    today = (now or now_cn()).strftime("%Y-%m-%d")
    sessions: set[str] = set()
    if intraday is not None and len(intraday):
        try:
            sessions = set(D.assign_session_date(intraday, daily)["session_date"].astype(str))
        except Exception:  # noqa: BLE001 - 归属失败不影响日线模式
            sessions = set()
    available = sorted(set(daily["date"].astype(str)) | sessions)
    if today in available:
        return today
    past = [d for d in available if d <= today]
    if past:
        return past[-1]
    return str(daily["date"].iloc[-1])


def prepare_market_data(
    data: Mapping[str, Any],
    cfg: Mapping[str, Any] | None = None,
    *,
    session_date: Any | None = None,
    at: str | None = None,
    use_intraday: bool | None = None,
    now: datetime | None = None,
) -> PreparedMarket:
    """合成信号用行情：优先当日/指定日 ``at``（默认 14:45）的盘中 bar，失败降级日线。

    规则：
    - 目标交易日 *没有* 已收盘日线，且有 5 分钟线 → 盘中合成（provisional=True）；
    - 显式 ``use_intraday=True`` 时，即使已有日线也回放盘中截面（复盘用）；
    - 5 分钟线缺失 / 无当日 bar → 降级日线收盘（provisional=False 并记录 warning）；
    - 目标日完全没有行情（节假日 / 未来日期）→ 退到最近交易日日线。
    """
    cfg = cfg or load_config()
    daily = data.get("daily")
    if daily is None or len(daily) == 0:
        raise RuntimeError("日线数据为空：请先运行 scripts/refresh_data.py 或 build_continuous.py")
    intraday = data.get("intraday")
    if intraday is not None and len(intraday) == 0:
        intraday = None
    today = (now or now_cn()).strftime("%Y-%m-%d")
    at = str(at or get(cfg, "signal.decision_time", "14:45")).strip() or "14:45"
    requested = _date_str(session_date) if session_date else ""
    session = resolve_session_date(daily, intraday, session_date, now)
    warnings: list[str] = []
    daily_dates = set(daily["date"].astype(str))
    has_daily_close = session in daily_dates

    sessions5: set[str] = set()
    if intraday is not None:
        try:
            sessions5 = set(D.assign_session_date(intraday, daily)["session_date"].astype(str))
        except Exception as exc:  # noqa: BLE001
            warnings.append(f"5 分钟线交易日归属失败，按日线模式处理：{type(exc).__name__}: {exc}")

    want_intraday = True if use_intraday is None else bool(use_intraday)
    can_intraday = session in sessions5
    # 默认行为：该交易日尚无收盘日线时用盘中；显式 --intraday 时强制盘中回放
    if want_intraday and can_intraday and (bool(use_intraday) or not has_daily_close):
        try:
            bar = D.intraday_bar(intraday, session, at, daily)
        except Exception as exc:  # noqa: BLE001
            bar = None
            warnings.append(f"盘中 bar 合成失败，降级日线：{type(exc).__name__}: {exc}")
        if bar:
            if has_daily_close:
                base = daily[daily["date"].astype(str) < session].reset_index(drop=True)
            else:
                base = daily
            df = D.append_provisional_bar(base, bar)
            last_bar = pd.Timestamp(bar.get("_last_bar")) if bar.get("_last_bar") else None
            data_cutoff = last_bar.strftime("%Y-%m-%d %H:%M") if last_bar is not None else f"{session} {at}"
            intraday_info = {
                "session_date": session,
                "cutoff": at,
                "last_bar": data_cutoff,
                "bars": int(bar.get("_bars") or 0),
                "volume": float(bar.get("volume") or 0.0),
                "volume_raw": float(bar.get("_volume_raw") or 0.0),
                "volume_estimated": bool(bar.get("_volume_estimated")),
                "close": float(bar.get("close") or 0.0),
            }
            if intraday_info["volume_estimated"]:
                warnings.append(
                    "盘中成交量为估算值（近 20 日成交量中位数 × 交易时段进度），仅供展示"
                )
            return PreparedMarket(
                df=df,
                session_date=session,
                provisional=True,
                data_cutoff=data_cutoff,
                data_mode="intraday",
                data_mode_cn=f"盘中预览（5 分钟线合成，数据截止 {data_cutoff}，计划决策时点 {at}）",
                intraday=intraday_info,
                warnings=warnings,
                requested_session_date=requested or session,
            )
        warnings.append(f"{session} 在 {at} 前无可用 5 分钟线，降级使用日线收盘")
    elif want_intraday and not can_intraday:
        warnings.append(f"{session} 无 5 分钟线数据，降级使用日线收盘")

    if has_daily_close:
        df = daily[daily["date"].astype(str) <= session].reset_index(drop=True)
        return PreparedMarket(
            df=df,
            session_date=session,
            provisional=False,
            data_cutoff=f"{session} 15:00",
            data_mode="daily_close",
            data_mode_cn="日线收盘（T 日收盘信号，T+1 开盘成交）",
            intraday={},
            warnings=warnings,
            requested_session_date=requested or session,
        )

    # 目标交易日没有日线收盘：优先取「该日之前最近一个交易日」（历史日 / 节假日复盘）
    past = daily[daily["date"].astype(str) <= session]
    if len(past):
        used = str(past["date"].iloc[-1])
        if used != session:
            warnings.append(f"{session} 无行情数据，已降级为最近交易日 {used} 的日线收盘")
        return PreparedMarket(
            df=past.reset_index(drop=True),
            session_date=used,
            provisional=False,
            data_cutoff=f"{used} 15:00",
            data_mode="fallback_daily" if used != session else "daily_close",
            data_mode_cn=f"降级：最近交易日（{used}）日线收盘",
            intraday={},
            warnings=warnings,
            requested_session_date=requested or session,
        )

    last = str(daily["date"].iloc[-1])
    warnings.append(
        f"{session} 早于数据起点 {daily['date'].iloc[0]}，已改用最近交易日 {last} 的日线收盘"
    )
    return PreparedMarket(
        df=daily.copy(),
        session_date=last,
        provisional=False,
        data_cutoff=f"{last} 15:00",
        data_mode="fallback_daily",
        data_mode_cn=f"降级：最近交易日（{last}）日线收盘",
        intraday={},
        warnings=warnings,
        requested_session_date=requested or session,
    )


# ======================================================================
# 3. 市场概览指标（报告头部）
# ======================================================================
def _last_valid(arr: np.ndarray) -> float | None:
    vals = np.asarray(arr, dtype=float)
    vals = vals[~np.isnan(vals)]
    return float(vals[-1]) if len(vals) else None


def compute_market(df: pd.DataFrame, cfg: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """计算报告头部所需的行情指标：价格、ATR / ATR%、ADX、行情状态。"""
    cfg = cfg or {}
    if df is None or len(df) == 0:
        return {}
    close = pd.to_numeric(df["close"], errors="coerce").to_numpy(dtype=float)
    high = pd.to_numeric(df["high"], errors="coerce").to_numpy(dtype=float)
    low = pd.to_numeric(df["low"], errors="coerce").to_numpy(dtype=float)
    last = df.iloc[-1]
    price = float(close[-1])
    prev_close = float(close[-2]) if len(close) > 1 else price
    change = price - prev_close
    change_pct = change / prev_close if prev_close else 0.0

    atr14 = _last_valid(I.atr(high, low, close, 14))
    atr_pct = (atr14 / price) if atr14 and price else None
    adx14, pdi, mdi = I.adx(high, low, close, 14)
    er20 = _last_valid(I.efficiency_ratio(close, 20))
    _, _, _, bw, _ = I.boll(close, 20, 2.0)
    bw_rank = _last_valid(I.rolling_pct_rank(bw, 60))

    regime = None
    regime_label = None
    try:
        from .ensemble import RegimeDetector

        latest = RegimeDetector(adx_trend=float(get(cfg, "ensemble.adx_trend", 23.0))).latest(df)
        regime = latest.get("regime")
        regime_label = latest.get("label")
        if latest.get("adx") is not None:
            adx14 = np.append(adx14, float(latest["adx"])) if len(adx14) else adx14
        if latest.get("er20") is not None:
            er20 = float(latest["er20"])
        if latest.get("bw_rank") is not None:
            bw_rank = float(latest["bw_rank"])
    except Exception:  # noqa: BLE001 - 行情状态识别失败不阻塞信号
        regime = None

    adx_value = _last_valid(adx14)
    if regime_label is None:
        if adx_value is None:
            regime_label = "过渡"
        elif adx_value >= float(get(cfg, "ensemble.adx_trend", 23.0)) and (er20 or 0) >= 0.30:
            regime_label = "趋势"
        else:
            regime_label = "震荡"
    regime_cn = {"trend": "趋势", "range": "震荡", "neutral": "过渡"}.get(str(regime), regime_label)

    return {
        "last_date": str(last.get("date")),
        "last_price": round(price, 2),
        "open": round(float(pd.to_numeric(pd.Series([last.get("open")]), errors="coerce").iloc[0]), 2)
        if last.get("open") is not None
        else None,
        "high": round(float(pd.to_numeric(pd.Series([last.get("high")]), errors="coerce").iloc[0]), 2)
        if last.get("high") is not None
        else None,
        "low": round(float(pd.to_numeric(pd.Series([last.get("low")]), errors="coerce").iloc[0]), 2)
        if last.get("low") is not None
        else None,
        "prev_close": round(prev_close, 2),
        "change": round(change, 2),
        "change_pct": round(change_pct, 5),
        "atr": round(atr14, 2) if atr14 is not None else None,
        "atr_pct": round(atr_pct, 5) if atr_pct is not None else None,
        "adx": round(adx_value, 2) if adx_value is not None else None,
        "di_plus": round(_last_valid(pdi) or 0.0, 2) if _last_valid(pdi) is not None else None,
        "di_minus": round(_last_valid(mdi) or 0.0, 2) if _last_valid(mdi) is not None else None,
        "er20": round(er20, 4) if er20 is not None else None,
        "bw_rank": round(bw_rank, 3) if bw_rank is not None else None,
        "regime": regime or ("trend" if regime_cn == "趋势" else "range" if regime_cn == "震荡" else "neutral"),
        "regime_label": regime_cn,
        "bars": int(len(df)),
        "data_start": str(df["date"].iloc[0]),
    }


# ======================================================================
# 4. 模型构建（容错）
# ======================================================================
def ensure_ensemble(
    cfg: Mapping[str, Any],
    models: Mapping[str, BaseModel],
    *,
    include_ensemble: bool = True,
) -> dict[str, BaseModel]:
    """按配置把子模型包装成 ensemble（已存在则原样返回；输入始终是模型字典）。"""
    out = dict(models)
    if not include_ensemble or "ensemble" in out or not out:
        return out
    if not bool(get(cfg, "ensemble.enabled", True)):
        return out
    try:
        from .ensemble import EnsembleModel
    except Exception as exc:  # noqa: BLE001
        LOG.warning("综合信号模块不可用，跳过 ensemble：%s", exc)
        return out
    params = {
        "enter_threshold": float(get(cfg, "ensemble.enter_threshold", 0.35)),
        "min_agree": int(get(cfg, "ensemble.min_agree", 2)),
        "adx_trend": float(get(cfg, "ensemble.adx_trend", 23.0)),
    }
    out["ensemble"] = EnsembleModel(
        models={k: v for k, v in out.items() if k != "ensemble"},
        trend_weights=dict(get(cfg, "ensemble.trend_weights", {}) or {}),
        range_weights=dict(get(cfg, "ensemble.range_weights", {}) or {}),
        params=params,
    )
    return out


def build_pipeline_models(
    cfg: Mapping[str, Any],
    *,
    models: Mapping[str, BaseModel] | None = None,
    include_ensemble: bool = True,
    model_keys: Sequence[str] | None = None,
) -> tuple[dict[str, BaseModel], list[str]]:
    """构建流水线所需模型字典（含 ensemble）。

    ``models`` 非空时直接使用注入的模型字典（测试 / 调试用），否则调用
    :func:`sm.models.registry.build_models`；无论哪种情况都统一补 ensemble。
    """
    warnings: list[str] = []
    if models is not None:
        built = dict(models)
    else:
        try:
            built, warnings = build_models(cfg, include_ensemble=False)
        except Exception as exc:  # noqa: BLE001 - 核心注册表异常时降级
            built, warnings = {}, [f"构建模型失败：{type(exc).__name__}: {exc}"]
    if model_keys:
        wanted = [str(k).strip() for k in model_keys if str(k).strip()]
        missing = [k for k in wanted if k not in built and k != "ensemble"]
        if missing:
            warnings.append(f"未找到模型：{', '.join(missing)}")
        if "ensemble" not in wanted:
            include_ensemble = False
        built = {k: v for k, v in built.items() if k in wanted}
    built = ensure_ensemble(cfg, built, include_ensemble=include_ensemble)
    order = [k for k in MODEL_ORDER if k in built]
    order += [k for k in built if k not in MODEL_ORDER and k != "ensemble"]
    if "ensemble" in built and "ensemble" not in order:
        order.append("ensemble")
    return {k: built[k] for k in order}, warnings


def _metric_periods(cfg: Mapping[str, Any]) -> dict[str, tuple[str | None, str | None]]:
    try:
        return dict(model_metric_periods(cfg))
    except Exception:  # noqa: BLE001
        return _default_metric_periods(cfg)


# ======================================================================
# 5. 回测指标 + 图表数据
# ======================================================================
def _flatten_periods(periods: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for period_cn, prefix in PERIOD_PREFIX.items():
        metrics = periods.get(period_cn) or {}
        if not isinstance(metrics, Mapping):
            continue
        for key in METRIC_KEYS:
            value = metrics.get(key)
            if value is None:
                continue
            flat[f"{prefix}_{key}"] = float(value) if not isinstance(value, str) else value
    return flat


def load_metrics_cache(dirs: Mapping[str, Path]) -> dict[str, Any]:
    """读取 run_backtest.py 产出的全模型指标缓存（``output/backtest/metrics.json``）。

    文件结构（由 scripts/run_backtest.py 写入，与 report.py 口径一致）::

        {
          "generated_at": "ISO 时间",
          "periods": {"全样本": [start, null], "样本内": [...], "样本外": [...]},
          "models": {
            "<model_key>": {
              "model_key": ..., "display_name": ..., "family": ...,
              "periods": {"全样本": {...equity_metrics...}, "样本内": {...}, "样本外": {...}},
              "trades": 12
            }
          },
          "warnings": [...]
        }
    """
    for name in ("metrics.json", "model_metrics.json"):
        path = Path(dirs["backtest"]) / name
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            LOG.warning("读取回测指标缓存失败（%s）：%s", name, exc)
            continue
        models = data.get("models") if isinstance(data, Mapping) else None
        if isinstance(models, Mapping):
            return dict(models)
    return {}


def _cached_flat(cache_entry: Mapping[str, Any] | None) -> dict[str, Any]:
    if not cache_entry:
        return {}
    periods = cache_entry.get("periods") if isinstance(cache_entry, Mapping) else None
    if isinstance(periods, Mapping):
        return _flatten_periods(periods)
    return dict(cache_entry) if isinstance(cache_entry, Mapping) else {}


def _history_from_run(
    model: BaseModel,
    df: pd.DataFrame,
    out: pd.DataFrame,
    history_days: int,
) -> list[dict[str, Any]]:
    """用模型逐日 target 序列生成最近 N 个交易日的信号历史（无需等 history.csv 累积）。"""
    n = min(max(int(history_days), 1), len(df))
    if n <= 0:
        return []
    dates = df["date"].astype(str).tolist()
    target = np.asarray(out["target"], dtype=int)
    score = pd.to_numeric(out["score"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
    reason = out["reason"].astype(str).tolist() if "reason" in out.columns else [""] * len(df)
    current_series = np.concatenate([[0], target[:-1]]).astype(int)  # 与 BaseModel.signals 口径一致
    rows: list[dict[str, Any]] = []
    for i in range(len(df) - n, len(df)):
        action = action_from_positions(int(current_series[i]), int(target[i]))
        rows.append(
            {
                "signal_date": dates[i],
                "model_key": model.key,
                "display_name": model.display_name,
                "current_position": int(current_series[i]),
                "target_position": int(target[i]),
                "action": action.value,
                "action_cn": action.cn,
                "score": round(float(score[i]), 4),
                "reason": reason[i],
            }
        )
    return rows


def evaluate_model(
    model: BaseModel,
    df: pd.DataFrame,
    cfg: Mapping[str, Any],
    *,
    eval_df: pd.DataFrame | None = None,
    chart_days: int = CHART_DAYS,
    history_days: int = 10,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """跑一遍模型 target 序列 → 回测 → 样本内/外指标 + 图表序列 + 最近 N 日信号历史。

    ``eval_df`` 用于绩效回测：盘中信号场景下传入「只含已收盘日线」的行情，
    避免用未收盘的盘中 bar 计算净值/回撤（信号仍用含盘中 bar 的 ``df``）。
    由于模型均满足因果性（追加一根未来 bar 不改变此前 target），可直接截断 target。
    """
    out = model.run(df)
    targets = np.asarray(out["target"], dtype=int)
    history_rows = _history_from_run(model, df, out, history_days)
    spec = FuturesSpec.from_config(dict(cfg))
    if eval_df is not None and len(eval_df) > 0:
        eval_df = eval_df.reset_index(drop=True)
        if len(eval_df) == len(df):
            same_tail = (
                str(eval_df["date"].iloc[-1]) == str(df["date"].iloc[-1])
                and abs(float(eval_df["close"].iloc[-1]) - float(df["close"].iloc[-1])) < 1e-9
            )
            if same_tail:
                result = run_backtest(df, targets, spec, name=model.key)
            else:
                # 历史复盘：盘中 bar 替换了同一交易日的收盘 bar，需用完整日线重算一次
                out_eval = model.run(eval_df)
                result = run_backtest(
                    eval_df, np.asarray(out_eval["target"], dtype=int), spec, name=model.key
                )
        else:
            result = run_backtest(eval_df, targets[: len(eval_df)], spec, name=model.key)
    else:
        result = run_backtest(df, targets, spec, name=model.key)
    periods = _metric_periods(cfg)
    period_metrics = {name: equity_metrics(result, start=start, end=end) for name, (start, end) in periods.items()}
    metrics = _flatten_periods(period_metrics)

    window = int(min(max(chart_days, 20), len(df)))
    chart_targets = targets[-window:].astype(int).tolist()
    bt = result.daily
    oos_start = get(cfg, "evaluation.oos_start")
    sel = bt[bt["date"] >= oos_start].reset_index(drop=True) if oos_start else bt
    if len(sel) < 5:
        sel = bt.reset_index(drop=True)
    equity = pd.to_numeric(sel["equity"], errors="coerce").to_numpy(dtype=float)
    base = float(equity[0]) if len(equity) else float(spec.capital)
    if not math.isfinite(base) or base <= 0:
        base = float(spec.capital)
    net_value = equity / base
    peak = np.maximum.accumulate(equity) if len(equity) else equity
    drawdown = equity / peak - 1.0 if len(equity) else equity
    returns = pd.Series(equity).pct_change().dropna()
    sharpe = (
        float(returns.mean() / returns.std(ddof=1) * math.sqrt(TRADING_DAYS))
        if len(returns) > 2 and returns.std(ddof=1) > 0
        else 0.0
    )
    total_return = float(net_value[-1] - 1.0) if len(net_value) else 0.0
    ann = (
        (1.0 + total_return) ** (TRADING_DAYS / len(net_value)) - 1.0
        if len(net_value) > 2 and total_return > -1.0
        else -1.0
    )
    mdd = float(drawdown.min()) if len(drawdown) else 0.0
    chart = {
        "model_key": model.key,
        "display_name": model.display_name,
        "family": model.family,
        "targets": chart_targets,
        "dates": sel["date"].astype(str).tolist(),
        "equity": [round(float(x), 2) for x in equity],
        "net_value": [round(float(x), 6) for x in net_value],
        "drawdown": [round(float(x), 6) for x in drawdown],
        "total_return": round(total_return, 6),
        "ann": round(ann, 6),
        "mdd": round(mdd, 6),
        "sharpe": round(sharpe, 4),
        "calmar": round(ann / abs(mdd), 4) if mdd < 0 else 0.0,
        "trades": int(len(result.trades)),
        "skipped_entries": int(result.skipped_entries),
        "margin_calls": int(result.margin_calls),
    }
    return metrics, chart, history_rows


# ======================================================================
# 6. 逐模型信号
# ======================================================================
def build_signals(
    models: Mapping[str, BaseModel],
    df: pd.DataFrame,
    cfg: Mapping[str, Any],
    *,
    generated_at: str,
    provisional: bool,
    data_cutoff: str,
    metrics_cache: Mapping[str, Any] | None = None,
    with_metrics: bool = True,
    need_charts: bool = False,
    chart_days: int = CHART_DAYS,
    history_days: int = 10,
    eval_df: pd.DataFrame | None = None,
) -> tuple[list[DailySignal], dict[str, Any], list[str], dict[str, list[dict[str, Any]]]]:
    """逐个模型生成 DailySignal，并收集图表数据、最近 N 日信号历史与告警。"""
    signals: list[DailySignal] = []
    states: list[dict[str, Any]] = []
    equity: list[dict[str, Any]] = []
    history_map: dict[str, list[dict[str, Any]]] = {}
    warnings: list[str] = []
    metrics_cache = metrics_cache or {}
    need_eval = bool(with_metrics or need_charts)
    for key, model in models.items():
        cached = metrics_cache.get(key)
        metrics_flat = _cached_flat(cached)
        chart: dict[str, Any] | None = None
        history_rows: list[dict[str, Any]] = []
        if need_eval:
            try:
                metrics_flat, chart, history_rows = evaluate_model(
                    model, df, cfg, eval_df=eval_df, chart_days=chart_days, history_days=history_days
                )
            except Exception as exc:  # noqa: BLE001 - 单模型失败不阻塞日报
                warnings.append(f"模型 {key} 回测/指标计算失败：{type(exc).__name__}: {exc}")
                LOG.warning("模型 %s 回测失败：%s", key, exc)
                if not metrics_flat:
                    metrics_flat = _cached_flat(cached)
        try:
            sig = model.latest_signal(
                df,
                generated_at=generated_at,
                provisional=provisional,
                data_cutoff=data_cutoff,
                metrics=metrics_flat,
            )
        except Exception as exc:  # noqa: BLE001 - 模型异常时跳过该模型
            warnings.append(f"模型 {key} 信号计算失败，已跳过：{type(exc).__name__}: {exc}")
            LOG.warning("模型 %s 信号计算失败：%s", key, exc, exc_info=LOG.isEnabledFor(logging.DEBUG))
            continue
        signals.append(sig)
        if history_rows:
            history_map[sig.model_key] = history_rows
        if chart is not None:
            states.append(
                {
                    "model_key": sig.model_key,
                    "display_name": sig.display_name,
                    "family": sig.family,
                    "targets": chart["targets"],
                }
            )
            equity.append(chart)
    charts = {"states": states, "equity": equity}
    return signals, charts, warnings, history_map


# ======================================================================
# 7. 综合信号
# ======================================================================
def build_composite(
    signals: Sequence[DailySignal],
    market: Mapping[str, Any],
    cfg: Mapping[str, Any],
) -> dict[str, Any]:
    """汇总综合信号：目标仓位建议 / 加权得分 / 同向模型数 / 行情状态。"""
    subs = [s for s in signals if s.model_key != "ensemble"]
    ens = next((s for s in signals if s.model_key == "ensemble"), None)
    threshold = (
        float(get(cfg, "ensemble.enter_threshold", 0.35))
        if ens is not None
        else float(get(cfg, "signal.min_score", 0.35))
    )
    if ens is not None:
        target = int(ens.target_position)
        weighted = float(ens.score)
        regime_info = ens.extras.get("regime") or {}
        regime_label = str(regime_info.get("label") or market.get("regime_label") or "—")
        components: list[dict[str, Any]] = list(ens.extras.get("components") or [])
        action_cn = ens.action_cn
        current_position = int(ens.current_position)
    else:
        scores = [float(s.score) for s in subs]
        weighted = float(np.mean(scores)) if scores else 0.0
        target = position_from_score(weighted, threshold)
        regime_label = str(market.get("regime_label") or "—")
        components = [
            {
                "model_key": s.model_key,
                "display_name": s.display_name,
                "family": s.family,
                "current_position": s.current_position,
                "target_position": s.target_position,
                "action": s.action.value,
                "action_cn": s.action_cn,
                "score": round(float(s.score), 4),
                "reason": s.reason,
            }
            for s in subs
        ]
        action_cn = action_from_positions(0, target).cn
        current_position = 0
    # 综合信号只对「纳入加权」的模型计同向数：权重为 0 的模型（如当前 ML 模型）
    # 仅作独立观察信号展示，不参与综合信号的投票口径。
    weighted_models: list[str] = []
    if ens is not None:
        regime_key = str(regime_info.get("regime") or "")
        if regime_key == "trend":
            raw_w = dict(get(cfg, "ensemble.trend_weights", {}) or {})
        elif regime_key == "range":
            raw_w = dict(get(cfg, "ensemble.range_weights", {}) or {})
        else:
            tw = dict(get(cfg, "ensemble.trend_weights", {}) or {})
            rw = dict(get(cfg, "ensemble.range_weights", {}) or {})
            raw_w = {
                k: 0.5 * float(tw.get(k, 0.0)) + 0.5 * float(rw.get(k, 0.0))
                for k in set(tw) | set(rw)
            }
        weighted_models = [k for k, v in raw_w.items() if float(v) > 0.0]
    if weighted_models:
        counted = [s for s in subs if s.model_key in set(weighted_models)]
    else:
        counted = list(subs)
    same_direction = sum(1 for s in counted if target != 0 and int(s.target_position) == target)
    total = len(counted)
    lots_cn = {1: "1 手多", -1: "1 手空", 0: "0 手（空仓）"}.get(target, "0 手（空仓）")
    direction_word = {1: "做多", -1: "做空", 0: "空仓"}.get(target, "空仓")
    if target == 0:
        comment = (
            f"行情状态为{regime_label}；加权得分 {weighted:+.2f} 未达到开仓阈值 {threshold:.2f} "
            f"或同向模型不足（{same_direction}/{total}），综合信号选择空仓观望。"
        )
    else:
        comment = (
            f"行情状态为{regime_label}；加权得分 {weighted:+.2f} 超过阈值 {threshold:.2f}，"
            f"{same_direction}/{total} 个子模型与综合方向同向；综合给出{direction_word}信号"
            f"（目标仓位 {target:+d}，对应 {lots_cn}），T+1 开盘执行。"
        )
    return {
        "target_position": target,
        "target_position_cn": {1: "多头", -1: "空头", 0: "空仓"}.get(target, "空仓"),
        "direction": target,
        "target_lots": abs(target),
        "lots_cn": lots_cn,
        "wave_score": round(weighted, 4),
        "weighted_score": round(weighted, 4),
        "threshold": round(threshold, 4),
        "same_direction": int(same_direction),
        "model_count": int(total),
        "weighted_models": weighted_models,
        "agree_ratio": round(same_direction / total, 4) if total else 0.0,
        "regime": market.get("regime"),
        "regime_label": regime_label,
        "current_position": current_position,
        "action": ens.action.value if ens is not None else action_from_positions(0, target).value,
        "action_cn": action_cn,
        "ensemble_present": ens is not None,
        "ensemble_model_key": "ensemble" if ens is not None else None,
        "components": components,
        "comment": comment,
    }


# ======================================================================
# 8. 落盘（signals/latest.json + 日期 CSV + history.csv 去重追加）
# ======================================================================
def _signal_frame(signals: Sequence[DailySignal], meta: Mapping[str, Any]) -> pd.DataFrame:
    rows = []
    for sig in signals:
        d = sig.to_dict()
        extras = d.get("extras") or {}
        metrics = d.get("metrics") or {}
        rows.append(
            {
                "signal_date": d.get("signal_date"),
                "generated_at": d.get("generated_at"),
                "model_key": d.get("model_key"),
                "display_name": d.get("display_name"),
                "family": d.get("family"),
                "current_position": d.get("current_position"),
                "target_position": d.get("target_position"),
                "action": d.get("action"),
                "action_cn": d.get("action_cn"),
                "score": d.get("score"),
                "confidence": extras.get("confidence"),
                "reason": d.get("reason"),
                "last_price": d.get("last_price"),
                "provisional": d.get("provisional"),
                "data_cutoff": d.get("data_cutoff"),
                "oos_ann": metrics.get("oos_ann"),
                "oos_mdd": metrics.get("oos_mdd"),
                "oos_sharpe": metrics.get("oos_sharpe"),
                "oos_trades": metrics.get("oos_trades"),
            }
        )
    return pd.DataFrame(rows, columns=SIGNAL_CSV_COLS)


def _read_csv_any(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame()
    for encoding in ("utf-8-sig", "utf-8"):
        try:
            return pd.read_csv(path, encoding=encoding)
        except Exception:  # noqa: BLE001
            continue
    return pd.DataFrame()


def build_history_rows(
    hist: pd.DataFrame,
    history_days: int,
    model_keys: Sequence[str] | None = None,
    *,
    model_history: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> list[dict[str, Any]]:
    """组装报告用的「最近 N 个交易日信号历史」。

    优先使用本次运行中各模型 ``targets()`` 序列推导的逐日信号（``model_history``），
    这样**首份报告**就能展示完整的 N 天历史，不必等 history.csv 逐日累积；
    没有逐日序列时（例如 --no-metrics 且不出报告）回退到 history.csv 审计轨迹。
    """
    history_days = int(max(history_days, 1))
    keys = list(model_keys) if model_keys else []
    order = {key: i for i, key in enumerate(keys)}
    if model_history:
        rows = [
            dict(row)
            for key, items in model_history.items()
            if (not keys or key in order)
            for row in items
        ]
        if rows:
            dates = sorted({str(row["signal_date"]) for row in rows}, reverse=True)[:history_days]
            keep = set(dates)
            rows = [row for row in rows if str(row["signal_date"]) in keep]
            rows.sort(key=lambda r: (dates.index(str(r["signal_date"])), order.get(str(r["model_key"]), 999)))
            return rows
    if hist is None or len(hist) == 0:
        return []
    frame = hist.copy()
    if model_keys:
        frame = frame[frame["model_key"].isin(list(model_keys))]
    if len(frame) == 0:
        return []
    dates = sorted(frame["signal_date"].astype(str).unique().tolist())[-history_days:]
    frame = frame[frame["signal_date"].astype(str).isin(dates)]
    frame = frame.sort_values(["signal_date", "model_key"], ascending=[False, True])
    rows = []
    for _, row in frame.iterrows():
        rows.append(
            {
                "signal_date": str(row["signal_date"]),
                "model_key": str(row["model_key"]),
                "display_name": str(row.get("display_name") or row["model_key"]),
                "current_position": int(row.get("current_position") or 0),
                "target_position": int(row.get("target_position") or 0),
                "action": str(row.get("action") or ""),
                "action_cn": str(row.get("action_cn") or ""),
                "score": float(row.get("score") or 0.0),
            }
        )
    return rows


def persist_signals(
    signals: Sequence[DailySignal],
    meta: Mapping[str, Any],
    dirs: Mapping[str, Path],
    *,
    model_history: Mapping[str, Sequence[Mapping[str, Any]]] | None = None,
) -> dict[str, Any]:
    """落盘 date.csv / history.csv / latest.json 所需数据，返回路径与历史记录。

    ``history.csv`` 是逐日追加去重的审计轨迹；报告展示用的「最近 N 日历史」优先由
    ``model_history``（本次运行各模型逐日 target 推导）提供，保证首份报告即有 N 天。
    """
    signal_date = str(meta["signal_date"])
    frame = _signal_frame(signals, meta)
    date_csv = Path(dirs["signals"]) / f"{signal_date}.csv"
    frame.to_csv(date_csv, index=False, encoding="utf-8-sig")

    history_csv = Path(dirs["signals"]) / "history.csv"
    existing = _read_csv_any(history_csv)
    if len(existing):
        for col in SIGNAL_CSV_COLS:
            if col not in existing.columns:
                existing[col] = np.nan
        combined = pd.concat([existing[SIGNAL_CSV_COLS], frame], ignore_index=True)
    else:
        combined = frame.copy()
    combined = (
        combined.drop_duplicates(subset=["signal_date", "model_key"], keep="last")
        .sort_values(["signal_date", "model_key"])
        .reset_index(drop=True)
    )
    combined.to_csv(history_csv, index=False, encoding="utf-8-sig")

    history_days = int(meta.get("history_days") or 10)
    model_keys = [s.model_key for s in signals]
    history_rows = build_history_rows(
        combined,
        history_days,
        model_keys=model_keys,
        model_history=model_history,
    )
    return {
        "date_csv": str(date_csv),
        "history_csv": str(history_csv),
        "history_frame": combined,
        "history_rows": history_rows,
        "rows": int(len(frame)),
    }


def write_latest_json(payload: Mapping[str, Any], dirs: Mapping[str, Path]) -> Path:
    path = Path(dirs["signals"]) / "latest.json"
    text = json.dumps(_json_safe(dict(payload)), ensure_ascii=False, indent=2, allow_nan=False)
    path.write_text(text + "\n", encoding="utf-8")
    return path


# ======================================================================
# 9. payload 组装
# ======================================================================
def build_meta(
    cfg: Mapping[str, Any],
    prepared: PreparedMarket,
    models: Mapping[str, BaseModel],
    signals: Sequence[DailySignal],
    warnings: Sequence[str],
    generated_at: str,
) -> dict[str, Any]:
    ready = list(models.keys())
    missing = [k for k in MODEL_ORDER if k not in models]
    return {
        "schema_version": 1,
        "title": str(get(cfg, "report.title", "白糖（SR）多模型信号日报")),
        "symbol": str(cfg.get("symbol", "SR0")),
        "name": str(cfg.get("name", "白糖")),
        "exchange": str(cfg.get("exchange", "DCE")),
        "signal_date": prepared.session_date,
        "generated_at": generated_at,
        "data_cutoff": prepared.data_cutoff,
        "provisional": bool(prepared.provisional),
        "data_mode": prepared.data_mode,
        "data_mode_cn": prepared.data_mode_cn,
        "decision_time": str(get(cfg, "signal.decision_time", "14:45")),
        "history_days": int(get(cfg, "signal.history_days", 10)),
        "model_count": len(signals),
        "models_ready": ready,
        "models_missing": missing,
        "warnings": list(warnings),
    }


def build_data_quality(
    data: Mapping[str, Any],
    prepared: PreparedMarket,
    warnings: Sequence[str],
) -> dict[str, Any]:
    daily = data.get("daily")
    intraday = data.get("intraday")
    status = data.get("status") or {}
    if not status and daily is not None and len(daily):
        status = D.data_status(daily, str(data.get("cfg", {}).get("symbol", "M0")) if data.get("cfg") else "SR0")
    intraday_last = None
    if intraday is not None and len(intraday):
        intraday_last = str(intraday["datetime"].iloc[-1])
    return {
        "daily": {
            "rows": status.get("rows"),
            "start": status.get("start"),
            "end": status.get("end"),
        },
        "intraday": {
            "rows": int(len(intraday)) if intraday is not None else 0,
            "last": intraday_last,
            "session": prepared.intraday.get("session_date"),
            "bars": prepared.intraday.get("bars"),
            "volume_estimated": bool(prepared.intraday.get("volume_estimated")),
        },
        "refresh": _json_safe(data.get("refresh") or {}),
        "warnings": list(warnings),
    }


def build_payload(
    *,
    meta: Mapping[str, Any],
    market: Mapping[str, Any],
    signals: Sequence[DailySignal],
    composite: Mapping[str, Any],
    history: Sequence[Mapping[str, Any]],
    data_quality: Mapping[str, Any],
    charts: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": 1,
        "meta": dict(meta),
        "market": dict(market),
        "signals": [sig.to_dict() for sig in signals],
        "composite": dict(composite),
        "history": [dict(row) for row in history],
        "data_quality": dict(data_quality),
        "disclaimer": list(DISCLAIMER),
    }
    if charts is not None:
        payload["charts"] = dict(charts)
    return _json_safe(payload)


# ======================================================================
# 10. 主流程
# ======================================================================
def run_daily(
    cfg: Mapping[str, Any] | None = None,
    *,
    data: Mapping[str, Any] | None = None,
    session_date: Any | None = None,
    at: str | None = None,
    refresh: bool | None = None,
    refresh_intraday: bool | None = None,
    use_intraday: bool | None = None,
    models: Mapping[str, BaseModel] | None = None,
    model_keys: Sequence[str] | None = None,
    include_ensemble: bool = True,
    generate_report: bool = True,
    with_metrics: bool = True,
    output_dir: str | Path | None = None,
    chart_days: int = CHART_DAYS,
    now: datetime | None = None,
) -> dict[str, Any]:
    """执行一次完整的每日信号流水线，返回结果字典（含 payload / paths）。"""
    cfg = cfg or load_config()
    started = datetime.now()
    generated_at = _now_iso(now)
    dirs = resolve_output_dirs(cfg, output_dir)
    warnings: list[str] = []

    # 1) 取数
    data = data if data is not None else load_market_data(cfg, refresh=refresh, refresh_intraday=refresh_intraday)
    daily = data.get("daily")
    if daily is None or len(daily) == 0:
        raise RuntimeError("日线数据为空：请先运行 scripts/refresh_data.py 或 build_continuous.py")
    refresh_info = data.get("refresh") or {}
    if isinstance(refresh_info, Mapping):
        daily_info = refresh_info.get("daily") or {}
        if isinstance(daily_info, Mapping) and daily_info.get("error"):
            warnings.append(f"行情刷新失败，使用本地缓存：{daily_info.get('error')}")

    # 2) 盘中合成（必要时降级日线）
    prepared = prepare_market_data(data, cfg, session_date=session_date, at=at, use_intraday=use_intraday, now=now)
    warnings += prepared.warnings

    # 3) 市场概览指标
    market = compute_market(prepared.df, cfg)

    # 4) 模型（容错）
    models, model_warnings = build_pipeline_models(
        cfg, models=models, include_ensemble=include_ensemble, model_keys=model_keys
    )
    warnings += model_warnings
    if not models:
        warnings.append(
            "没有可用模型：模型模块可能尚未就绪（registry 未找到实现），日报将只有市场概览"
        )
    if _REGISTRY_IMPORT_ERROR and models:
        warnings.append(f"模型注册表导入异常，已使用注入/降级模型：{_REGISTRY_IMPORT_ERROR}")

    # 5) 逐模型信号 + 图表数据 + 最近 N 日信号历史（由各模型逐日 target 推导）
    metrics_cache = load_metrics_cache(dirs)
    signals, chart_data, signal_warnings, model_history = build_signals(
        models,
        prepared.df,
        cfg,
        eval_df=daily,
        generated_at=generated_at,
        provisional=prepared.provisional,
        data_cutoff=prepared.data_cutoff,
        metrics_cache=metrics_cache,
        with_metrics=with_metrics,
        need_charts=generate_report,
        chart_days=chart_days,
        history_days=int(get(cfg, "signal.history_days", 10)),
    )
    warnings += signal_warnings

    # 6) 综合信号
    composite = build_composite(signals, market, cfg)

    # 7) meta / 数据质量 / payload
    meta = build_meta(cfg, prepared, models, signals, warnings, generated_at)
    if _REGISTRY_IMPORT_ERROR:
        meta["warnings"] = list(dict.fromkeys(meta["warnings"]))
    data_quality = build_data_quality(data, prepared, warnings)

    # 8) 落盘信号（history.csv 仍按 日期+模型 追加去重；报告历史优先用逐日序列）
    persisted = persist_signals(signals, meta, dirs, model_history=model_history)
    signal_payload = build_payload(
        meta=meta,
        market=market,
        signals=signals,
        composite=composite,
        history=persisted["history_rows"],
        data_quality=data_quality,
    )
    latest_json = write_latest_json(signal_payload, dirs)

    result: dict[str, Any] = {
        "signal_date": prepared.session_date,
        "generated_at": generated_at,
        "provisional": prepared.provisional,
        "data_cutoff": prepared.data_cutoff,
        "data_mode": prepared.data_mode,
        "signals": signals,
        "composite": composite,
        "market": market,
        "warnings": warnings,
        "payload": signal_payload,
        "paths": {
            "date_csv": persisted["date_csv"],
            "history_csv": persisted["history_csv"],
            "latest_json": str(latest_json),
            "reports": {},
        },
    }

    # 9) 日报 + 图表
    if generate_report:
        window = int(min(max(chart_days, 20), len(prepared.df)))
        price_dates = prepared.df["date"].astype(str).tolist()[-window:]
        price_close = pd.to_numeric(prepared.df["close"], errors="coerce").round(3).tolist()[-window:]
        charts = {
            "price": {"dates": price_dates, "close": price_close},
            "states": chart_data.get("states", []),
            "equity": chart_data.get("equity", []),
            "window": {
                "days": window,
                "start": price_dates[0] if price_dates else None,
                "end": price_dates[-1] if price_dates else None,
            },
        }
        report_payload = dict(signal_payload)
        report_payload["charts"] = charts
        try:
            report_paths = render_report(report_payload, cfg, output_dir=dirs["root"], figure_dir=dirs["figures"])
            result["paths"]["reports"] = report_paths
        except Exception as exc:  # noqa: BLE001 - 日报失败时至少保留信号文件
            warnings.append(f"日报生成失败：{type(exc).__name__}: {exc}")
            LOG.exception("日报生成失败")
            result["report_error"] = f"{type(exc).__name__}: {exc}"

    result["elapsed_sec"] = round((datetime.now() - started).total_seconds(), 2)
    return result


# ======================================================================
# 11. CLI
# ======================================================================
def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="白糖（SR）多模型每日信号流水线：取数 → 盘中合成 → 模型信号 → 综合信号 → 信号落盘 → 中文日报",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  python scripts/run_daily.py --no-refresh\n"
            "  python scripts/run_daily.py --date 2026-11-05 --no-refresh\n"
            "  python scripts/run_daily.py --at 14:30 --intraday --no-refresh\n"
            "  python scripts/run_daily.py --no-refresh --no-report"
        ),
    )
    parser.add_argument("--date", default=None, help="信号交易日 YYYY-MM-DD（默认今天 / 最近交易日）")
    parser.add_argument("--at", default=None, help="盘中 5 分钟线截断时点 HH:MM（默认 config.signal.decision_time=14:45）")
    parser.add_argument("--no-refresh", action="store_true", help="不刷新远程行情，只用本地缓存（离线 / 复盘）")
    parser.add_argument("--intraday", action="store_true", help="强制使用 5 分钟线做盘中预览（即使当日日线已存在，用于历史回放）")
    parser.add_argument("--no-report", action="store_true", help="只生成信号文件，不生成 Markdown/HTML/Excel 日报与图表")
    parser.add_argument("--no-metrics", action="store_true", help="跳过模型回测指标计算（更快，latest.json 的 metrics 可能为空）")
    parser.add_argument("--models", default=None, help="只运行指定模型，逗号分隔（如 trend,swing,ensemble）")
    parser.add_argument("--output-dir", default=None, help="输出根目录（默认 config.report.output_dir=output）")
    parser.add_argument("--quiet", action="store_true", help="只输出 warning 及以上日志")
    parser.add_argument("--debug", action="store_true", help="异常时打印完整堆栈")
    return parser


def _print_summary(result: Mapping[str, Any]) -> None:
    provisional = "是（盘中预览）" if result.get("provisional") else "否（日线收盘）"
    print("")
    print("=" * 78)
    print(f"白糖多模型信号日报  {result.get('signal_date', '—')}")
    print(f"生成时间：{result.get('generated_at', '—')}  数据截止：{result.get('data_cutoff', '—')}  盘中预览：{provisional}")
    market = result.get("market") or {}
    print(
        f"主连价格：{format_num(market.get('last_price'))} 元/吨  "
        f"ATR%：{format_pct(market.get('atr_pct'), 2)}  ADX：{format_num(market.get('adx'), 1)}  "
        f"行情状态：{market.get('regime_label', '—')}"
    )
    print("-" * 78)
    signals = result.get("signals") or []
    if signals:
        print(f"{'模型':<14}{'上期':<8}{'目标':<8}{'信号':<16}{'得分':>8}")
        for sig in signals:
            print(
                f"{str(sig.display_name):<14}{sig.current_position_cn:<8}{sig.target_position_cn:<8}"
                f"{sig.action_cn:<16}{sig.score:>+8.2f}"
            )
    else:
        print("（无可用模型信号）")
    comp = result.get("composite") or {}
    print("-" * 78)
    print(
        f"综合信号：目标仓位 {comp.get('target_position', 0):+d}（{comp.get('lots_cn', '—')}）  "
        f"加权得分 {format_num(comp.get('weighted_score'), 2)}  "
        f"同向模型 {comp.get('same_direction', 0)}/{comp.get('model_count', 0)}  "
        f"行情状态 {comp.get('regime_label', '—')}"
    )
    for warning in result.get("warnings") or []:
        print(f"[warning] {warning}")
    paths = result.get("paths") or {}
    print("-" * 78)
    print(f"信号：{paths.get('latest_json')}")
    print(f"历史：{paths.get('history_csv')}")
    report_paths = paths.get("reports") or {}
    if report_paths:
        print(f"日报：{report_paths.get('markdown')}")
        print(f"      {report_paths.get('html')}")
        print(f"      {report_paths.get('xlsx')}")
        for figure in report_paths.get("figures") or []:
            print(f"图表：{figure}")
    print(f"耗时：{result.get('elapsed_sec', 0)} 秒")
    print("=" * 78)


def main(argv: Sequence[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING if args.quiet else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    cfg = load_config()
    refresh = False if args.no_refresh else None
    model_keys = [k.strip() for k in args.models.split(",") if k.strip()] if args.models else None
    try:
        result = run_daily(
            cfg,
            session_date=args.date,
            at=args.at,
            refresh=refresh,
            use_intraday=True if args.intraday else None,
            model_keys=model_keys,
            generate_report=not args.no_report,
            with_metrics=not args.no_metrics,
            output_dir=args.output_dir,
        )
    except Exception as exc:  # noqa: BLE001 - CLI 层给出可读错误
        if args.debug:
            raise
        print(f"[error] 每日信号流水线失败：{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    _print_summary(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
