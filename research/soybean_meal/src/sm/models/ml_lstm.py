"""LSTM 模型（PyTorch 小网络，CPU，walk-forward）。

思路：把 12 个趋势/动量特征（feature_subset）的最近 ``window`` 根组成输入序列，
经单层 LSTM 编码后用全连接层输出 3 分类（跌/平/涨）logits，softmax 得概率；
score = P(涨) - P(跌)。
训练用交叉熵（按类别频率加权）、Adam、早停（patience），每次重训都重新初始化
网络并从固定随机种子开始，保证可复现且无未来函数。

耗时控制：
    - 小网络（hidden 由配置，默认 32）+ 早停（patience=3，最多 epochs 轮）；
    - retrain_days 由配置（LSTM 默认 126），全量 walk-forward 通常 10~20 秒级；
    - 已训练模型的预测结果会缓存到 data/cache/preds_ml_lstm.parquet，daily 复用。
"""

from __future__ import annotations

import numpy as np
import torch
from sklearn.preprocessing import StandardScaler
from torch import nn

from ..ml_features import ML_DEFAULT_PARAMS, MOMENTUM_FEATURES, ml_targets
from .base import BaseModel


class _LSTMNet(nn.Module):
    """单层 LSTM + 全连接三分类头。"""

    def __init__(self, n_features: int, hidden: int, dropout: float):
        super().__init__()
        self.lstm = nn.LSTM(n_features, hidden, batch_first=True)
        self.drop = nn.Dropout(dropout)
        self.fc = nn.Linear(hidden, 3)

    def forward(self, x: torch.Tensor) -> torch.Tensor:  # (B, T, F)
        out, _ = self.lstm(x)
        return self.fc(self.drop(out[:, -1]))


class LSTMModel(BaseModel):
    key = "ml_lstm"
    display_name = "机器学习-LSTM"
    family = "机器学习"
    description = "小 LSTM 对 12 个因果特征的 20 日序列做 10 日方向三分类，walk-forward"
    DEFAULT_PARAMS = {
        **ML_DEFAULT_PARAMS,
        "window": 20,
        "hidden": 32,
        "dropout": 0.3,
        "epochs": 20,
        "batch_size": 64,
        "lr": 0.001,
        "patience": 3,          # 早停轮数（连续多少轮验证损失不降就停）
        "seed": 20240101,
        "train_window": 500,
        "retrain_days": 126,
        "train_min": 700,
        "enter_score": 0.12,
        "exit_score": 0.05,
        "min_hold": 3,
        "force_score": 0.45,
        "prob_min": 0.32,
        "feature_subset": MOMENTUM_FEATURES,
    }

    def __init__(self, params: dict | None = None):
        super().__init__(params)
        self.cross = None
        # 耗时/容量控制上限：小的序列模型在噪声标签上更稳，也保证全量运行时间可控
        self.params["hidden"] = min(int(self.params.get("hidden", 32)), 32)
        self.params["epochs"] = min(int(self.params.get("epochs", 25)), 25)

    # ------------------------------------------------------------ 内部工具
    @staticmethod
    def _sequences(Xs: np.ndarray, row_ok: np.ndarray, end_idx: np.ndarray, window: int) -> np.ndarray:
        """把「以 end_idx 结尾的 window 根特征」拼成 (N, window, F) 张量。"""
        n, nf = Xs.shape
        sw = np.lib.stride_tricks.sliding_window_view(Xs, window, axis=0)  # (n-window+1, F, window)
        out = np.empty((len(end_idx), window, nf), dtype="float32")
        for j, i in enumerate(end_idx):
            out[j] = sw[int(i) - window + 1].T
        return out

    def _fit_predict(self, X: np.ndarray, y: np.ndarray, train_idx: np.ndarray, pred_idx: np.ndarray) -> np.ndarray:
        p = self.params
        window = int(p["window"])
        hidden = int(p["hidden"])
        dropout = float(p["dropout"])
        max_epochs = max(1, int(p["epochs"]))
        batch = max(8, int(p["batch_size"]))
        lr = float(p["lr"])
        patience = max(1, int(p.get("patience", 3)))
        seed = int(p.get("seed", 20240101))
        n, nf = X.shape
        row_ok = np.isfinite(X).all(axis=1)
        y_int = np.rint(np.nan_to_num(y, nan=0.0)).astype(int)

        # 标准化器只用训练集拟合
        scaler = StandardScaler().fit(X[train_idx])
        Xs = scaler.transform(X)
        Xs = np.nan_to_num(Xs, nan=0.0, posinf=0.0, neginf=0.0)

        def _seq_ok(idx: np.ndarray) -> np.ndarray:
            idx = np.asarray(idx, dtype=int)
            idx = idx[idx >= window - 1]
            if len(idx) == 0:
                return idx
            bad = (~row_ok).astype(int)
            csum = np.concatenate([[0], np.cumsum(bad)])
            ok = (csum[idx + 1] - csum[idx - window + 1]) == 0
            return idx[ok]

        tr_end = _seq_ok(train_idx)
        pr_end = _seq_ok(pred_idx)
        probs = np.zeros((len(pred_idx), 3), dtype="float64")
        if len(tr_end) < 50 or len(pr_end) == 0:
            probs[:, 1] = 1.0  # 数据不足 → 全平
            return probs

        torch.manual_seed(seed)
        np.random.seed(seed % (2**31 - 1))
        net = _LSTMNet(nf, hidden, dropout)
        opt = torch.optim.Adam(net.parameters(), lr=lr)
        counts = np.bincount(y_int[tr_end] + 1, minlength=3).astype("float64")
        w = counts.sum() / (3.0 * np.maximum(counts, 1.0))
        w = w / w.mean()
        lossf = nn.CrossEntropyLoss(weight=torch.tensor(w, dtype=torch.float32))

        Xtr = torch.from_numpy(self._sequences(Xs, row_ok, tr_end, window))
        ytr = torch.from_numpy(y_int[tr_end].astype("int64") + 1)
        nt = len(tr_end)
        best = np.inf
        best_state = None
        bad_epochs = 0
        for _epoch in range(max_epochs):
            net.train()
            perm = torch.randperm(nt)
            total = 0.0
            for b in range(0, nt, batch):
                idx = perm[b: b + batch]
                opt.zero_grad()
                logits = net(Xtr[idx])
                loss = lossf(logits, ytr[idx])
                loss.backward()
                opt.step()
                total += float(loss.item()) * len(idx)
            avg = total / max(nt, 1)
            if avg < best - 1e-5:
                best = avg
                best_state = {k: v.detach().clone() for k, v in net.state_dict().items()}
                bad_epochs = 0
            else:
                bad_epochs += 1
                if bad_epochs >= patience:
                    break
        if best_state is not None:
            net.load_state_dict(best_state)
        net.eval()
        with torch.no_grad():
            Xpr = torch.from_numpy(self._sequences(Xs, row_ok, pr_end, window))
            logits = net(Xpr)
            proba = torch.softmax(logits, dim=1).numpy().astype("float64")
        mapped = np.zeros((len(pred_idx), 3), dtype="float64")
        end_pos = {int(e): k for k, e in enumerate(pr_end)}
        for j, e in enumerate(pred_idx):
            k = end_pos.get(int(e))
            if k is not None:
                mapped[j] = proba[k]
        return mapped

    def targets(self, df):
        return ml_targets(
            self.key,
            self.display_name,
            df,
            self._fit_predict,
            params=self.params,
            cross=self.cross,
        )
