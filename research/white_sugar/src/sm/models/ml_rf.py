"""RandomForest 模型（sklearn 三分类，walk-forward）。

思路：45 个因果特征输入随机森林，标签为 ATR 归一化的 10 日方向（-1/0/+1）；
score = P(涨) - P(跌)，经最小持有期状态机生成目标仓位。
"""

from __future__ import annotations

import numpy as np
from sklearn.ensemble import RandomForestClassifier

from ..ml_features import ML_DEFAULT_PARAMS, MOMENTUM_FEATURES, ml_targets
from .base import BaseModel


class RFModel(BaseModel):
    key = "ml_rf"
    display_name = "机器学习-RandomForest"
    family = "机器学习"
    description = "随机森林三分类预测 ATR 归一化 10 日方向，walk-forward 滚动重训"
    DEFAULT_PARAMS = {
        **ML_DEFAULT_PARAMS,
        # 配置里的树深/叶子在 __init__ 中再做保守化上限（见下方），抑制过拟合。
        "max_depth_cap": 4,
        "min_samples_leaf_cap": 50,
        "max_features": "sqrt",
        "n_jobs": 2,
        "enter_score": 0.17,
        "exit_score": 0.05,
        "min_hold": 5,
        "force_score": 0.45,
        "prob_min": 0.36,
        "train_window": 500,
        "feature_subset": MOMENTUM_FEATURES,
    }

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.cross = None
        self.params["max_depth"] = min(
            int(self.params.get("max_depth", 6)), int(self.params["max_depth_cap"])
        )
        self.params["min_samples_leaf"] = max(
            int(self.params.get("min_samples_leaf", 20)), int(self.params["min_samples_leaf_cap"])
        )

    def _fit_predict(self, X: np.ndarray, y: np.ndarray, train_idx: np.ndarray, pred_idx: np.ndarray) -> np.ndarray:
        p = self.params
        y_cls = np.rint(y[train_idx]).astype(int) + 1  # -1/0/1 -> 0/1/2
        model = RandomForestClassifier(
            n_estimators=int(p["n_estimators"]),
            max_depth=int(p["max_depth"]),
            min_samples_leaf=int(p["min_samples_leaf"]),
            random_state=42,
            n_jobs=int(p.get("n_jobs", 2)),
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
