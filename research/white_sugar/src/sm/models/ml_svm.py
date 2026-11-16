"""SVM 模型（RBF 核 SVC 三分类，walk-forward）。

思路：12 个趋势/动量特征（45 维全特征在 600~1300 条样本上维度过高）经训练集
标准化后输入 RBF-SVM，标签为 ATR 归一化的 10 日方向（-1/0/+1）。用
``decision_function``（ovr margins）经 softmax 映射为三类概率，
score = P(涨) - P(跌)，再经最小持有期状态机生成目标仓位。
"""

from __future__ import annotations

import numpy as np
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC

from ..ml_features import ML_DEFAULT_PARAMS, MOMENTUM_FEATURES, ml_targets
from .base import BaseModel


def _softmax(z: np.ndarray) -> np.ndarray:
    z = np.asarray(z, dtype="float64")
    z = z - np.nanmax(z, axis=1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(axis=1, keepdims=True)


class SVMModel(BaseModel):
    key = "ml_svm"
    display_name = "机器学习-SVM"
    family = "机器学习"
    description = "RBF 核 SVM 对 ATR 归一化 10 日方向三分类，walk-forward 滚动训练"
    DEFAULT_PARAMS = {
        **ML_DEFAULT_PARAMS,
        "C": 1.0,
        "gamma": 0.01,
        "class_weight": None,     # None=不做类别均衡（概率更接近真实基准率）
        "temperature": 1.0,       # decision_function → softmax 的温度
        "enter_score": 0.22,      # 开仓门槛（IS 校准，见 output/tuning/ml_optimization_v2.json）
        "exit_score": 0.05,
        "min_hold": 4,
        "force_score": 0.45,
        "prob_min": 0.40,
        "train_window": 500,      # 滚动训练窗口（只用最近 500 个样本）
        "feature_subset": MOMENTUM_FEATURES,
    }

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.cross = None  # 可选：外部注入跨品种数据（测试/集成用）
        # 过拟合防护：C 在 config 基础上再限上限（只降不升）
        self.params["C"] = min(float(self.params.get("C", 1.5)), 1.0)

    def _fit_predict(self, X: np.ndarray, y: np.ndarray, train_idx: np.ndarray, pred_idx: np.ndarray) -> np.ndarray:
        p = self.params
        scaler = StandardScaler().fit(X[train_idx])  # 标准化器只用训练集拟合
        y_cls = np.rint(y[train_idx]).astype(int) + 1  # -1/0/1 -> 0/1/2
        model = SVC(
            C=float(p["C"]),
            gamma=p["gamma"],
            kernel="rbf",
            decision_function_shape="ovr",
            class_weight=p.get("class_weight"),
            random_state=42,
        )
        model.fit(scaler.transform(X[train_idx]), y_cls)
        dec = model.decision_function(scaler.transform(X[pred_idx]))
        if dec.ndim == 1:  # 只有两个类别时的兜底
            dec = dec[:, None]
        dec = np.asarray(dec, dtype="float64")
        sm = _softmax(dec / max(float(p.get("temperature", 1.0)), 1e-6))
        probs = np.zeros((len(pred_idx), 3), dtype="float64")
        for k, cls in enumerate(model.classes_):
            probs[:, int(cls)] = sm[:, k]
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
