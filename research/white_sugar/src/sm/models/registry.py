"""模型注册表：按配置构建所有启用的模型（含综合信号）。

模型模块由不同成员并行开发，这里用延迟导入 + 容错，缺少某个模型时只跳过它并在
``warnings`` 中记录，方便单模块调试；正式运行前应保证全部模块就绪。
"""

from __future__ import annotations

import importlib
from typing import Any

from ..config import get
from .base import BaseModel

MODEL_ORDER = ["trend", "swing", "oscillation", "ml_svm", "ml_lstm", "ml_gbdt", "ml_rf"]

MODEL_CLASSES: dict[str, tuple[str, str]] = {
    "trend": ("sm.models.trend", "TrendModel"),
    "swing": ("sm.models.swing", "SwingModel"),
    "oscillation": ("sm.models.oscillation", "OscillationModel"),
    "ml_svm": ("sm.models.ml_svm", "SVMModel"),
    "ml_lstm": ("sm.models.ml_lstm", "LSTMModel"),
    "ml_gbdt": ("sm.models.ml_gbdt", "GBDTModel"),
    "ml_rf": ("sm.models.ml_rf", "RFModel"),
}


def _load_model(key: str, cfg: dict[str, Any]) -> BaseModel | None:
    module_name, class_name = MODEL_CLASSES[key]
    try:
        module = importlib.import_module(module_name)
        cls = getattr(module, class_name)
    except Exception:  # noqa: BLE001 - 模块尚未就绪时跳过，由集成阶段统一报错
        return None
    params = get(cfg, f"models.{key}.params", {}) or {}
    return cls(params=params)


def build_models(
    cfg: dict[str, Any],
    *,
    include_ensemble: bool = True,
    strict: bool = False,
) -> tuple[dict[str, BaseModel], list[str]]:
    """构建模型字典。返回 (models, warnings)。"""
    models: dict[str, BaseModel] = {}
    warnings: list[str] = []
    for key in MODEL_ORDER:
        if not get(cfg, f"models.{key}.enabled", True):
            continue
        model = _load_model(key, cfg)
        if model is None:
            warnings.append(f"模型 {key} 未就绪，已跳过")
            continue
        models[key] = model
    if strict and warnings:
        raise RuntimeError("；".join(warnings))
    if include_ensemble and models and get(cfg, "ensemble.enabled", True):
        from ..ensemble import EnsembleModel

        ens_params = {
            "enter_threshold": get(cfg, "ensemble.enter_threshold", 0.35),
            "min_agree": get(cfg, "ensemble.min_agree", 2),
            "adx_trend": get(cfg, "ensemble.adx_trend", 23.0),
        }
        models["ensemble"] = EnsembleModel(
            models={k: v for k, v in models.items() if k != "ensemble"},
            trend_weights=get(cfg, "ensemble.trend_weights", {}) or {},
            range_weights=get(cfg, "ensemble.range_weights", {}) or {},
            params=ens_params,
        )
    return models, warnings


def model_metric_periods(cfg: dict[str, Any]) -> dict[str, tuple[str | None, str | None]]:
    """评估区间：样本内 / 样本外 / 全样本。"""
    start = get(cfg, "evaluation.start")
    is_end = get(cfg, "evaluation.is_end")
    oos_start = get(cfg, "evaluation.oos_start")
    return {
        "全样本": (start, None),
        "样本内": (start, is_end),
        "样本外": (oos_start, None),
    }
