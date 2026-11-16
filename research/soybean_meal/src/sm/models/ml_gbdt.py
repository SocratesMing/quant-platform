"""GBDT 模型（XGBoost 三分类，walk-forward）。

思路：45 个因果特征输入 XGBClassifier（multi:softprob），标签为 ATR 归一化的
10 日方向（-1/0/+1）；score = P(涨) - P(跌)，经最小持有期状态机生成目标仓位。
梯度提升树对特征单调变换不敏感，无需标准化。
"""

from __future__ import annotations

import numpy as np
from xgboost import XGBClassifier

from ..ml_features import ML_DEFAULT_PARAMS, MOMENTUM_FEATURES, ml_targets
from .base import BaseModel


class GBDTModel(BaseModel):
    key = "ml_gbdt"
    display_name = "机器学习-XGBoost"
    family = "机器学习"
    description = "XGBoost 三分类预测 ATR 归一化 10 日方向，walk-forward 滚动重训"
    DEFAULT_PARAMS = {
        **ML_DEFAULT_PARAMS,
        # 配置里的树深/树数在 __init__ 中再做保守化上限（见 _conservative），
        # 防止 5 日方向噪声上过拟合；以下参数 config.yaml 未覆盖，直接生效。
        "min_child_weight": 10.0,
        "reg_lambda": 2.0,
        "reg_alpha": 0.5,
        "max_depth_cap": 3,
        "n_estimators_cap": 200,
        "n_jobs": 2,
        "enter_score": 0.30,
        "exit_score": 0.05,
        "min_hold": 6,
        "force_score": 0.45,
        "prob_min": 0.46,
        "train_window": 500,
        "feature_subset": MOMENTUM_FEATURES,
    }

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.cross = None
        # 过拟合防护：在 config 参数基础上加保守上限（只降不升）
        self.params["max_depth"] = min(int(self.params.get("max_depth", 4)), int(self.params["max_depth_cap"]))
        self.params["n_estimators"] = min(
            int(self.params.get("n_estimators", 240)), int(self.params["n_estimators_cap"])
        )
        self.params["min_child_weight"] = max(
            float(self.params.get("min_child_weight", 5.0)), 10.0
        )
        self.params["learning_rate"] = min(float(self.params.get("learning_rate", 0.04)), 0.04)
        self.params["subsample"] = min(float(self.params.get("subsample", 0.85)), 0.85)
        self.params["colsample_bytree"] = min(
            float(self.params.get("colsample_bytree", 0.85)), 0.85
        )

    def _fit_predict(self, X: np.ndarray, y: np.ndarray, train_idx: np.ndarray, pred_idx: np.ndarray) -> np.ndarray:
        p = self.params
        y_cls = np.rint(y[train_idx]).astype(int) + 1  # -1/0/1 -> 0/1/2
        model = XGBClassifier(
            objective="multi:softprob",
            n_estimators=int(p["n_estimators"]),
            max_depth=int(p["max_depth"]),
            learning_rate=float(p["learning_rate"]),
            subsample=float(p["subsample"]),
            colsample_bytree=float(p["colsample_bytree"]),
            min_child_weight=float(p.get("min_child_weight", 5.0)),
            random_state=42,
            n_jobs=int(p.get("n_jobs", 2)),
            tree_method="hist",
            verbosity=0,
            eval_metric="mlogloss",
        )
        model.fit(X[train_idx], y_cls)
        raw = np.asarray(model.predict_proba(X[pred_idx]), dtype="float64")
        probs = np.zeros((len(pred_idx), 3), dtype="float64")
        for k, cls in enumerate(model.classes_):
            probs[:, int(cls)] = raw[:, k]
        return probs

    def targets(self, df):
        return ml_targets(
            self.key,
            self.display_name,
            df,
            self._fit_predict,
            params=self.params,
            cross=self.cross,
        )
