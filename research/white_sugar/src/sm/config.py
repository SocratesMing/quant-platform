"""配置加载：config.yaml → 深度合并默认值的 dict。"""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.yaml"

# 配置缺失时的兜底（保证独立调用也能跑）
_DEFAULTS: dict[str, Any] = {
    "symbol": "SR0",
    "name": "白糖",
    "exchange": "CZCE",
    "timezone": "Asia/Shanghai",
    "data": {
        "mode": "self_built_continuous",
        "daily_csv": "data/raw/SR0_daily.csv",
        "continuous_csv": "data/raw/SR_continuous.csv",
        "contract_cache_dir": "data/raw/contracts",
        "rolls_csv": "data/raw/SR_rolls.csv",
        "intraday_5m_csv": "data/raw/SR0_5m_cache.csv",
        "cross_daily": {},
        "refresh_on_daily_run": True,
        "refresh_lookback_days": 15,
        "intraday_refresh": True,
        "source": "akshare.futures_main_sina",
    },
    "contract": {
        "multiplier": 10,
        "tick_size": 1.0,
        "fee_rate_side": 0.000001,
        "fee_fixed_side": 0.0,
        "margin_rate": 0.07,
        "slippage_ticks": 0.5,
    },
    "account": {"capital": 50000.0, "lots": 1},
    "evaluation": {
        "start": "2010-01-04",
        "is_end": "2020-12-31",
        "oos_start": "2021-01-01",
        "risk_free": 0.0,
    },
    "signal": {"decision_time": "14:45", "history_days": 10, "min_score": 0.35},
    "models": {},
    "ensemble": {"enabled": True},
    "report": {"output_dir": "output", "title": "白糖（SR）多模型信号日报", "top_n_history": 10},
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    cfg_path = Path(path) if path else DEFAULT_CONFIG_PATH
    if cfg_path.exists():
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    else:
        raw = {}
    cfg = deep_merge(_DEFAULTS, raw)
    return cfg


def project_path(rel: str | Path) -> Path:
    """把配置中的相对路径解析到项目根目录。"""
    p = Path(rel)
    return p if p.is_absolute() else PROJECT_ROOT / p


def get(cfg: dict[str, Any], dotted: str, default: Any = None) -> Any:
    cur: Any = cfg
    for part in dotted.split("."):
        if not isinstance(cur, dict) or part not in cur:
            return default
        cur = cur[part]
    return cur
