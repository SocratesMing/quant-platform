"""规则模型测试：接口契约 / 取值 / 无未来函数 / IS 交易次数 / 标定 JSON 一致性。

覆盖 SPEC 质量红线：
    1. targets 输出长度与 df 一致，target ∈ {-1, 0, 1} 且无 NaN；
    2. 截断未来数据后重算，历史 target / score / reason 完全不变（无未来函数）；
    3. 样本内 IS（2019-01-02~2022-12-31）交易次数 >= 10；
    4. output/tuning/rule_models.json 的最终参数与模型 DEFAULT_PARAMS 一致。
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from sm.backtest import FuturesSpec, run_backtest
from sm.config import load_config, project_path
from sm.continuous import load_continuous
from sm.evaluate import equity_metrics
from sm.models.oscillation import OscillationModel
from sm.models.swing import SwingModel
from sm.models.trend import TrendModel

ROOT = Path(__file__).resolve().parents[1]

MODELS = [TrendModel, SwingModel, OscillationModel]
MODEL_IDS = ["trend", "swing", "oscillation"]
EXPECTED_KEYS = {"trend": "trend", "swing": "swing", "oscillation": "oscillation"}
EXPECTED_FAMILY = {"trend": "趋势", "swing": "波段", "oscillation": "震荡"}


# ---------------------------------------------------------------- 公共数据
@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def daily(cfg):
    df = load_continuous(project_path(cfg["data"]["continuous_csv"]))
    assert len(df) > 1000, "缺少主连行情数据"
    return df


@pytest.fixture(scope="session")
def outputs(daily):
    """用各模型 DEFAULT_PARAMS（标定后的最终参数）跑一遍全样本。"""
    return {cls.key: cls().run(daily) for cls in MODELS}


# ---------------------------------------------------------------- 元信息 / 参数
@pytest.mark.parametrize("cls", MODELS, ids=MODEL_IDS)
def test_model_metadata(cls):
    assert cls.key == EXPECTED_KEYS[cls.key]
    assert cls.family == EXPECTED_FAMILY[cls.key]
    assert cls.display_name
    assert cls.description
    assert issubclass(cls, __import__("sm.models.base", fromlist=["BaseModel"]).BaseModel)


@pytest.mark.parametrize("cls", MODELS, ids=MODEL_IDS)
def test_default_params_match_config(cls, cfg):
    """DEFAULT_PARAMS 的键必须与 config.yaml models.<key>.params 完全对应，便于集成回填。"""
    cfg_params = set(cfg["models"][cls.key]["params"])
    assert set(cls.DEFAULT_PARAMS) == cfg_params
    model = cls()
    for key, value in cls.DEFAULT_PARAMS.items():
        assert key in model.params
        assert isinstance(value, (int, float)) and not isinstance(value, bool)


# ---------------------------------------------------------------- 接口 / 取值
@pytest.mark.parametrize("cls", MODELS, ids=MODEL_IDS)
def test_targets_contract(cls, daily, outputs):
    out = outputs[cls.key]
    model = cls()
    assert isinstance(out, __import__("pandas").DataFrame)
    assert len(out) == len(daily)
    assert list(out.columns) == ["date", "target", "score", "confidence", "reason"]
    assert (out["date"].to_numpy() == daily["date"].to_numpy()).all()

    target = out["target"].to_numpy()
    assert target.dtype.kind == "i"
    assert set(np.unique(target).tolist()) <= {-1, 0, 1}
    assert not np.isnan(target.astype(float)).any()

    score = out["score"].to_numpy(float)
    conf = out["confidence"].to_numpy(float)
    assert np.isfinite(score).all()
    assert (np.abs(score) <= 1.0 + 1e-12).all()
    assert np.isfinite(conf).all()
    assert (conf >= 0).all() and (conf <= 1.0 + 1e-12).all()

    # 持仓时 score 方向必须与 target 一致（空仓时 score 为 0）
    pos_mask = target != 0
    assert (np.sign(score[pos_mask]) == target[pos_mask]).all()
    assert np.allclose(score[~pos_mask], 0.0)

    # 预热之后 reason 不得为空，且为中文决策理由（含数字）
    reason = out["reason"].astype(str)
    assert reason.iloc[-1].strip() != ""
    assert reason.iloc[-1] != "nan"
    tail = reason.iloc[300:]
    assert (tail.str.len() > 0).all()
    assert sum(ch.isdigit() for ch in tail.str.cat()) > 0

    # signals() 的仓位/动作语义与 target 对齐
    sig = model.signals(daily)
    assert len(sig) == len(daily)
    assert set(sig["action"].unique()).issubset({"flat", "long", "short", "hold"})
    expected_cur = np.concatenate([[0], target[:-1]])
    assert np.array_equal(sig["current_position"].to_numpy(), expected_cur)


@pytest.mark.parametrize("cls", MODELS, ids=MODEL_IDS)
def test_latest_signal(cls, daily, outputs):
    model = cls()
    out = outputs[cls.key]
    sig = model.latest_signal(daily)
    assert sig.model_key == cls.key
    assert sig.display_name == cls.display_name
    assert sig.family == cls.family
    assert sig.signal_date == str(daily["date"].iloc[-1])
    assert sig.target_position == int(out["target"].iloc[-1])
    assert -1.0 <= sig.score <= 1.0
    assert sig.reason.strip() != ""
    assert set(sig.extras["params"]) == set(cls.DEFAULT_PARAMS)


# ---------------------------------------------------------------- 无未来函数
@pytest.mark.parametrize("cut", [500, 900, 1300, 1700])
@pytest.mark.parametrize("cls", MODELS, ids=MODEL_IDS)
def test_no_lookahead_truncation(cls, daily, outputs, cut):
    """截断未来数据后重算，历史逐日 target / score / reason 必须完全不变。"""
    full = outputs[cls.key]
    model = cls()
    sub = model.run(daily.iloc[:cut].copy())
    assert len(sub) == cut

    np.testing.assert_array_equal(
        sub["target"].to_numpy(), full["target"].to_numpy()[:cut],
        err_msg=f"{cls.key}: 截断 {cut} 根后历史 target 发生变化（疑似未来函数）",
    )
    np.testing.assert_allclose(
        sub["score"].to_numpy(float), full["score"].to_numpy(float)[:cut],
        rtol=0, atol=1e-12,
        err_msg=f"{cls.key}: 截断 {cut} 根后历史 score 发生变化",
    )
    assert sub["reason"].astype(str).tolist() == full["reason"].astype(str).tolist()[:cut]


# ---------------------------------------------------------------- IS 交易次数
@pytest.mark.parametrize("cls", MODELS, ids=MODEL_IDS)
def test_is_trade_count_and_metrics(cls, cfg, daily, outputs):
    spec = FuturesSpec.from_config(cfg)
    res = run_backtest(daily, outputs[cls.key]["target"].to_numpy(), spec, name=cls.key)
    is_start = cfg["evaluation"]["start"]
    is_end = cfg["evaluation"]["is_end"]
    is_m = equity_metrics(res, start=is_start, end=is_end)
    assert is_m["bars"] > 900
    assert is_m["trades"] >= 10, (
        f"{cls.key}: IS 交易次数 {is_m['trades']} < 10，参数不可信"
    )
    # 基础指标字段齐全
    for key in ("ret", "ann", "mdd", "sharpe", "calmar", "win_rate", "profit_factor"):
        assert key in is_m
        assert np.isfinite(float(is_m[key]))
    assert is_m["mdd"] <= 0.0
    # 样本外只能报告、不能用于选参：这里只验证能算出 OOS 指标
    oos_m = equity_metrics(res, start=cfg["evaluation"]["oos_start"], end=None)
    assert oos_m["bars"] > 300
    assert oos_m["trades"] >= 1


# ---------------------------------------------------------------- 标定结果一致性
def test_tuning_json_matches_models(daily):
    path = ROOT / "output" / "tuning" / "rule_models.json"
    assert path.exists(), "缺少 output/tuning/rule_models.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert set(data["models"]) == set(MODEL_IDS)
    for cls in MODELS:
        rec = data["models"][cls.key]
        assert rec["final_params"] == cls.DEFAULT_PARAMS, (
            f"{cls.key}: JSON 最终参数与 DEFAULT_PARAMS 不一致"
        )
        assert "is" in rec and "oos" in rec
        for tag in ("is", "oos"):
            m = rec[tag]
            for key in ("ann", "mdd", "sharpe", "win_rate", "trades", "profit_factor"):
                assert key in m, f"{cls.key}.{tag} 缺少指标 {key}"
        assert rec["is"]["trades"] >= 10
        assert len(rec.get("top", [])) >= 3
        # 用 DEFAULT_PARAMS 复算 IS 指标，应与 JSON 中记录一致
        cfg = load_config()
        spec = FuturesSpec.from_config(cfg)
        out = cls().run(daily)
        res = run_backtest(daily, out["target"].to_numpy(), spec, name=cls.key)
        m = equity_metrics(res, start=cfg["evaluation"]["start"], end=cfg["evaluation"]["is_end"])
        assert m["trades"] == rec["is"]["trades"]
        # 容差 1e-3：标定 JSON 生成于「入场手续费重复扣减」修复之前，指标差 < 1e-4
        assert abs(float(m["sharpe"]) - float(rec["is"]["sharpe"])) < 1e-3
        assert abs(float(m["ann"]) - float(rec["is"]["ann"])) < 1e-3
