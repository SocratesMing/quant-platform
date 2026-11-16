"""每日信号流水线 + 中文日报测试（使用测试文件内定义的 DummyModel）。

覆盖任务要求：
1. Markdown / HTML / Excel 三种日报 + 三张图生成；
2. ``output/signals/latest.json`` 字段完整（meta / market / signals / composite / history）；
3. 信号语义映射（做多 / 做空 / 空仓 / 持仓不动 四类信号）；
4. Excel 可读（openpyxl + pandas 都能打开、关键表存在）；
5. ``history.csv`` 同一天重复运行按「日期 + 模型」追加去重；
6. 盘中 14:45 合成 / 5 分钟线缺失降级 / 无 ensemble / 无模型 等兼容路径。

测试全部使用本地缓存数据（不刷新远程行情），DummyModel 输出固定 target 序列，
因此可离线、稳定复现。
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from sm import daily as daily_mod
from sm import data as D
from sm.config import load_config, project_path
from sm.continuous import load_continuous
from sm.models.base import BaseModel
from sm.signals import Action, action_from_positions

ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo("Asia/Shanghai")
FIXED_NOW = datetime(2026, 11, 6, 14, 45, 0, tzinfo=TZ)
SIGNAL_DATE = "2026-11-05"  # 有完整日线（也有 5 分钟线）的交易日，离线可复现


def frame_contains(frame: pd.DataFrame, text: str) -> bool:
    """Excel 读取后的 DataFrame 任一单元格是否包含指定文本。"""
    for col in frame.columns:
        if frame[col].astype(str).str.contains(text, regex=False).any():
            return True
    return False



# ======================================================================
# DummyModel：输出固定 target 序列，最后两根可指定以覆盖四类信号
# ======================================================================
class DummyModel(BaseModel):
    """测试用假模型：40 根多 / 40 根空 / 40 根空仓循环，最后两根强制指定。"""

    key = "dummy"
    display_name = "假模型"
    family = "测试"
    DEFAULT_PARAMS = {"period": 40}

    def __init__(
        self,
        key: str,
        display_name: str = "假模型",
        family: str = "测试",
        *,
        prev: int = 0,
        last: int = 1,
        period: int = 40,
    ):
        super().__init__({"period": period})
        self.key = key
        self.display_name = display_name
        self.family = family
        self.prev = int(prev)
        self.last = int(last)
        self.period = int(period)

    def targets(self, df: pd.DataFrame) -> pd.DataFrame:
        n = len(df)
        phase = (np.arange(n) // self.period) % 3
        target = np.where(phase == 0, 1, np.where(phase == 1, -1, 0)).astype(int)
        if n >= 2:
            target[-2] = self.prev
            target[-1] = self.last
        score = target.astype(float) * 0.5
        if n:
            score[-1] = 0.6 * self.last
        reason = np.empty(n, dtype=object)
        reason[:] = f"测试理由：目标={self.last}，pattern=40/40/40"
        return pd.DataFrame(
            {
                "date": df["date"].to_numpy(),
                "target": target,
                "score": score,
                "confidence": np.abs(score),
                "reason": reason,
            }
        )


def make_dummies() -> dict[str, DummyModel]:
    """4 个假模型，最新一根分别覆盖 做多 / 持仓不动 / 做空 / 空仓 四类信号。"""
    return {
        "trend": DummyModel("trend", "虚拟趋势", "趋势", prev=0, last=1),
        "swing": DummyModel("swing", "虚拟波段", "波段", prev=1, last=1),
        "oscillation": DummyModel("oscillation", "虚拟震荡", "震荡", prev=0, last=-1),
        "ml_svm": DummyModel("ml_svm", "虚拟SVM", "机器学习", prev=1, last=0),
    }


# ======================================================================
# 公共 fixture
# ======================================================================
@pytest.fixture(scope="session")
def cfg():
    return load_config()


@pytest.fixture(scope="session")
def data_dict(cfg):
    """构造与 sm.data.load_all 同结构的本地行情字典（不触发任何网络刷新）。"""
    daily = load_continuous(project_path(cfg["data"]["continuous_csv"]))
    if len(daily) == 0:
        daily = D.load_daily_csv(project_path(cfg["data"]["daily_csv"]))
    assert len(daily) > 300, "缺少行情数据，请先运行 scripts/refresh_data.py 或 build_continuous.py"
    # 离线复现固定信号日：只用 <= SIGNAL_DATE 的日线（避免与回测行情长度不一致）
    daily = daily[daily["date"].astype(str) <= SIGNAL_DATE].reset_index(drop=True)
    intraday = D.load_5m_cache(project_path(cfg["data"]["intraday_5m_csv"]))
    return {
        "daily": daily,
        "intraday": intraday,
        "cross": {},
        "refresh": {"daily": {"ok": False, "skipped": True}},
        "cross_refresh": {},
        "intraday_refresh": {"ok": len(intraday) > 0, "rows": int(len(intraday))},
        "status": D.data_status(daily, "SR0"),
        "cfg": cfg,
    }


@pytest.fixture(scope="module")
def pipeline(tmp_path_factory, cfg, data_dict):
    """完整跑一次（4 个 DummyModel + ensemble），产出三格式日报。"""
    out_dir = tmp_path_factory.mktemp("sm_report")
    result = daily_mod.run_daily(
        cfg,
        data=data_dict,
        session_date=SIGNAL_DATE,
        models=make_dummies(),
        generate_report=True,
        with_metrics=True,
        output_dir=out_dir,
        now=FIXED_NOW,
    )
    return result, out_dir


def _load_latest(result) -> dict:
    path = Path(result["paths"]["latest_json"])
    return json.loads(path.read_text(encoding="utf-8"))


# ======================================================================
# 1. 三格式日报 + 图表 + 信号文件
# ======================================================================
def test_pipeline_writes_all_outputs(pipeline):
    result, _ = pipeline
    rep = result["paths"]["reports"]
    for key in ("markdown", "html", "xlsx"):
        path = Path(rep[key])
        assert path.exists(), f"缺少 {key} 日报：{path}"
        assert path.stat().st_size > 2000
    assert Path(rep["markdown"]).name == f"白糖多模型信号日报_{SIGNAL_DATE}.md"
    assert Path(rep["html"]).name == f"白糖多模型信号日报_{SIGNAL_DATE}.html"
    assert Path(rep["xlsx"]).name == f"白糖多模型信号日报_{SIGNAL_DATE}.xlsx"

    figure_names = {Path(p).name for p in rep["figures"]}
    assert figure_names == {
        f"price_signals_{SIGNAL_DATE}.png",
        f"equity_{SIGNAL_DATE}.png",
        f"drawdown_{SIGNAL_DATE}.png",
    }
    for figure in rep["figures"]:
        assert Path(figure).stat().st_size > 2000, f"图表过小：{figure}"

    assert Path(result["paths"]["latest_json"]).name == "latest.json"
    assert Path(result["paths"]["date_csv"]).name == f"{SIGNAL_DATE}.csv"
    assert Path(result["paths"]["history_csv"]).name == "history.csv"
    assert result["signal_date"] == SIGNAL_DATE
    assert result["provisional"] is False  # 已收盘交易日 → 日线收盘信号


# ======================================================================
# 2. latest.json 字段完整
# ======================================================================
def test_latest_json_fields_complete(pipeline):
    result, _ = pipeline
    payload = _load_latest(result)
    assert payload["schema_version"] == 1

    meta = payload["meta"]
    for field in (
        "title",
        "signal_date",
        "generated_at",
        "data_cutoff",
        "provisional",
        "data_mode",
        "decision_time",
        "history_days",
        "model_count",
        "models_ready",
        "models_missing",
        "warnings",
    ):
        assert field in meta, f"meta 缺少字段 {field}"
    assert meta["signal_date"] == SIGNAL_DATE
    assert meta["generated_at"] == FIXED_NOW.isoformat(timespec="seconds")
    assert meta["model_count"] == len(payload["signals"])

    market = payload["market"]
    for field in ("last_date", "last_price", "atr", "atr_pct", "adx", "regime_label", "change_pct"):
        assert field in market, f"market 缺少字段 {field}"
    assert market["last_date"] == SIGNAL_DATE
    assert isinstance(market["last_price"], float) and market["last_price"] > 0
    assert 0 < market["atr_pct"] < 0.2
    assert market["adx"] is not None

    signals = payload["signals"]
    assert len(signals) == len(make_dummies()) + 1, "4 个假模型 + ensemble 应有 5 行"
    required = {
        "model_key",
        "display_name",
        "family",
        "signal_date",
        "generated_at",
        "current_position",
        "target_position",
        "action",
        "action_cn",
        "action_en",
        "score",
        "reason",
        "last_price",
        "provisional",
        "data_cutoff",
        "extras",
        "metrics",
    }
    for sig in signals:
        assert required <= set(sig), f"{sig.get('model_key')} 字段不完整"
        assert sig["target_position"] in (-1, 0, 1)
        assert sig["current_position"] in (-1, 0, 1)
        assert sig["action"] in {"long", "short", "flat", "hold"}
        assert -1.0 <= sig["score"] <= 1.0
        assert 0.0 <= sig["extras"]["confidence"] <= 1.0
        # 回测指标（样本外年化 / 最大回撤 / 夏普）应写入 metrics
        assert {"oos_ann", "oos_mdd", "oos_sharpe", "oos_trades"} <= set(sig["metrics"])

    composite = payload["composite"]
    for field in (
        "target_position",
        "target_position_cn",
        "weighted_score",
        "same_direction",
        "model_count",
        "regime_label",
        "comment",
        "components",
    ):
        assert field in composite, f"composite 缺少字段 {field}"
    assert composite["target_position"] in (-1, 0, 1)
    weighted_models = composite.get("weighted_models") or []
    assert composite["model_count"] == len(weighted_models)
    assert composite["model_count"] <= len(make_dummies())
    assert len(composite["components"]) == len(make_dummies())

    # 最近 N 日历史：10 个交易日 × 5 个模型（首份报告即可展示，不依赖 history.csv 累积）
    history = payload["history"]
    assert len(history) == int(meta["history_days"]) * len(signals)
    assert {row["signal_date"] for row in history} >= {"2026-11-05", "2026-11-04", "2026-11-03"}
    for row in history:
        assert {"signal_date", "model_key", "target_position", "action", "action_cn"} <= set(row)

    assert payload["data_quality"]["daily"]["rows"] > 300


# ======================================================================
# 3. 信号语义映射（做多 / 空仓 / 做空 / 持仓不动）
# ======================================================================
def test_signal_semantics_mapping(pipeline):
    result, _ = pipeline
    payload = _load_latest(result)
    sig_map = {sig["model_key"]: sig for sig in payload["signals"]}

    assert sig_map["trend"]["action"] == "long"
    assert sig_map["trend"]["action_cn"] == "做多信号"
    assert sig_map["trend"]["target_position"] == 1

    assert sig_map["swing"]["action"] == "hold"
    assert sig_map["swing"]["action_cn"] == "持仓不动信号"
    assert sig_map["swing"]["target_position"] == sig_map["swing"]["current_position"] == 1

    assert sig_map["oscillation"]["action"] == "short"
    assert sig_map["oscillation"]["action_cn"] == "做空信号"
    assert sig_map["oscillation"]["target_position"] == -1

    assert sig_map["ml_svm"]["action"] == "flat"
    assert sig_map["ml_svm"]["action_cn"] == "空仓信号"
    assert sig_map["ml_svm"]["target_position"] == 0

    # 与核心语义函数保持一致
    assert action_from_positions(0, 1) is Action.LONG
    assert action_from_positions(0, -1) is Action.SHORT
    assert action_from_positions(1, 1) is Action.HOLD
    assert action_from_positions(1, 0) is Action.FLAT

    md = Path(result["paths"]["reports"]["markdown"]).read_text(encoding="utf-8")
    for label in ("空仓信号", "做多信号", "做空信号", "持仓不动信号"):
        assert label in md, f"Markdown 日报缺少信号标签：{label}"


# ======================================================================
# 4. Markdown 内容完整性
# ======================================================================
def test_markdown_report_content(pipeline):
    result, _ = pipeline
    md = Path(result["paths"]["reports"]["markdown"]).read_text(encoding="utf-8")

    # 头部
    for text in ("信号日期", "生成时间", "数据截止", "是否盘中预览", "主连价格", "ATR", "ADX", "行情状态"):
        assert text in md
    # 主表列
    for header in ("模型", "类型", "上期持仓", "目标持仓", "信号", "强度 / 置信", "决策理由", "样本外年化", "样本外最大回撤", "样本外夏普"):
        assert header in md
    # 章节
    for section in ("核心结论", "市场概览", "各模型信号明细", "综合信号", "信号历史", "图表", "绩效明细", "口径与风险提示"):
        assert section in md, f"Markdown 缺少章节：{section}"
    assert "🟢 收盘信号" in md

    # 最近 N 个交易日历史表：应出现 10 个日期行
    history_dates = {
        line.split("|")[1].strip()
        for line in md.splitlines()
        if line.startswith("| 20") and len(line.split("|")) > 3
    }
    assert len(history_dates) == 10, f"历史表日期行数异常：{len(history_dates)}"

    # 口径与风险提示（后复权 / T+1 / 1 手 5 万 / 无盘中触价止损 / 仅供研究）
    for wording in ("后复权", "T+1 开盘成交", "1 手", "5 万元", "触价止损", "仅供研究参考"):
        assert wording in md, f"口径说明缺少：{wording}"


# ======================================================================
# 5. HTML 自包含（base64 内嵌 PNG、无外部资源）
# ======================================================================
def test_html_self_contained(pipeline):
    result, _ = pipeline
    html = Path(result["paths"]["reports"]["html"]).read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    assert 'charset="utf-8"' in html
    assert html.count("data:image/png;base64,") == 3, "三张图应全部 base64 内嵌"
    assert 'src="http' not in html and 'href="http' not in html, "HTML 不应依赖外部资源"
    assert "多模型信号日报" in html
    assert "Microsoft YaHei" in html  # 中文字体栈


# ======================================================================
# 6. Excel 可读
# ======================================================================
def test_excel_readable(pipeline):
    result, _ = pipeline
    xlsx = Path(result["paths"]["reports"]["xlsx"])
    from openpyxl import load_workbook

    wb = load_workbook(xlsx, read_only=True)
    assert wb.sheetnames == ["概览", "信号明细", "信号历史", "绩效", "图表", "口径说明"]

    sheets = pd.read_excel(xlsx, sheet_name=None, engine="openpyxl")
    assert set(sheets) == set(wb.sheetnames)
    detail = sheets["信号明细"]
    assert len(detail) == len(make_dummies()) + 1
    assert list(detail.columns[:6]) == ["模型", "类型", "上期持仓", "目标持仓", "信号", "强度 / 置信"]
    for header in ("决策理由", "样本外年化", "样本外最大回撤", "样本外夏普"):
        assert header in detail.columns

    overview = sheets["概览"]
    assert frame_contains(overview, "信号日期")
    assert frame_contains(overview, SIGNAL_DATE)

    performance = sheets["绩效"]
    assert len(performance) == len(make_dummies()) + 1
    assert "样本外年化" in performance.columns

    history = sheets["信号历史"]
    assert len(history) >= 10
    assert "日期" in history.columns


# ======================================================================
# 7. history.csv 追加去重（同日重复运行）
# ======================================================================
def test_history_csv_append_and_dedupe(tmp_path, cfg, data_dict):
    out_dir = tmp_path / "out"
    now2 = datetime(2026, 11, 6, 15, 5, 0, tzinfo=TZ)

    first = daily_mod.run_daily(
        cfg,
        data=data_dict,
        session_date=SIGNAL_DATE,
        models=make_dummies(),
        generate_report=False,
        with_metrics=False,
        output_dir=out_dir,
        now=FIXED_NOW,
    )
    hist_path = Path(first["paths"]["history_csv"])
    n_models = len(first["signals"])
    df1 = pd.read_csv(hist_path, encoding="utf-8-sig")
    assert n_models == len(make_dummies()) + 1
    assert len(df1) == n_models
    assert df1["signal_date"].unique().tolist() == [SIGNAL_DATE]

    second = daily_mod.run_daily(
        cfg,
        data=data_dict,
        session_date=SIGNAL_DATE,
        models=make_dummies(),
        generate_report=False,
        with_metrics=False,
        output_dir=out_dir,
        now=now2,
    )
    df2 = pd.read_csv(hist_path, encoding="utf-8-sig")
    assert len(df2) == n_models, "同一天重复运行不应追加重复行"
    assert df2.duplicated(subset=["signal_date", "model_key"]).sum() == 0
    assert set(df2["generated_at"]) == {now2.isoformat(timespec="seconds")}, "去重应保留最新一次记录"
    assert len(pd.read_csv(second["paths"]["date_csv"], encoding="utf-8-sig")) == n_models

    latest = _load_latest(second)
    assert latest["meta"]["generated_at"] == now2.isoformat(timespec="seconds")
    assert latest["meta"]["signal_date"] == SIGNAL_DATE


# ======================================================================
# 8. 盘中 14:45 合成（provisional / data_cutoff / 价格）
# ======================================================================
def test_intraday_provisional_synthesis(tmp_path, cfg, data_dict):
    if len(data_dict["intraday"]) == 0:
        pytest.skip("无 5 分钟线缓存")
    out_dir = tmp_path / "out"
    result = daily_mod.run_daily(
        cfg,
        data=data_dict,
        session_date=SIGNAL_DATE,
        at="14:45",
        use_intraday=True,
        models={"trend": DummyModel("trend", prev=0, last=1)},
        include_ensemble=False,
        generate_report=False,
        with_metrics=False,
        output_dir=out_dir,
        now=FIXED_NOW,
    )
    payload = _load_latest(result)
    meta = payload["meta"]
    assert meta["provisional"] is True
    assert meta["data_mode"] == "intraday"

    assigned = D.assign_session_date(data_dict["intraday"], data_dict["daily"])
    cutoff = pd.Timestamp(f"{SIGNAL_DATE} 14:45")
    bars = assigned[
        (assigned["session_date"] == SIGNAL_DATE) & (assigned["datetime"] <= cutoff)
    ].sort_values("datetime")
    assert len(bars) > 0
    expected_cutoff = bars["datetime"].iloc[-1].strftime("%Y-%m-%d %H:%M")
    assert meta["data_cutoff"] == expected_cutoff
    expected_close = round(float(bars["close"].iloc[-1]), 2)
    assert payload["market"]["last_price"] == expected_close
    assert payload["market"]["last_date"] == SIGNAL_DATE
    assert result["provisional"] is True


# ======================================================================
# 9. 5 分钟线缺失降级 / 指定日无行情回退
# ======================================================================
def test_fallback_to_daily_close(tmp_path, cfg, data_dict):
    data = dict(data_dict)
    data["intraday"] = pd.DataFrame(
        columns=["datetime", "open", "high", "low", "close", "volume", "hold"]
    )
    result = daily_mod.run_daily(
        cfg,
        data=data,
        session_date=SIGNAL_DATE,
        models={"trend": DummyModel("trend", prev=0, last=1)},
        include_ensemble=False,
        generate_report=False,
        with_metrics=False,
        output_dir=tmp_path / "fallback",
        now=FIXED_NOW,
    )
    payload = _load_latest(result)
    meta = payload["meta"]
    assert meta["provisional"] is False
    assert meta["data_mode"] == "daily_close"
    assert meta["data_cutoff"] == f"{SIGNAL_DATE} 15:00"
    assert any("5 分钟线" in warning for warning in meta["warnings"])


def test_requested_date_without_bar_falls_back(tmp_path, cfg, data_dict):
    """请求一个无行情的日期（如周日）→ 回退到该日之前最近交易日，不引入未来数据。"""
    result = daily_mod.run_daily(
        cfg,
        data=data_dict,
        session_date="2026-11-01",  # 周日，无日线也无 5 分钟线
        models={"trend": DummyModel("trend", prev=0, last=1)},
        include_ensemble=False,
        generate_report=False,
        with_metrics=False,
        output_dir=tmp_path / "nodata",
        now=FIXED_NOW,
    )
    payload = _load_latest(result)
    meta = payload["meta"]
    assert meta["signal_date"] == "2026-10-30"
    assert meta["data_mode"] == "fallback_daily"
    assert meta["provisional"] is False
    assert payload["market"]["last_date"] == "2026-10-30"
    assert any("降级" in warning for warning in meta["warnings"])


# ======================================================================
# 10. 任意模型组合兼容（无 ensemble / 无模型）
# ======================================================================
def test_no_ensemble_still_renders(tmp_path, cfg, data_dict):
    result = daily_mod.run_daily(
        cfg,
        data=data_dict,
        session_date=SIGNAL_DATE,
        models=make_dummies(),
        include_ensemble=False,
        generate_report=True,
        with_metrics=True,
        output_dir=tmp_path / "no_ensemble",
        now=FIXED_NOW,
    )
    payload = _load_latest(result)
    assert len(payload["signals"]) == len(make_dummies())
    composite = payload["composite"]
    assert composite["ensemble_present"] is False
    assert composite["target_position"] in (-1, 0, 1)
    assert composite["model_count"] == len(make_dummies())
    rep = result["paths"]["reports"]
    assert Path(rep["markdown"]).exists() and Path(rep["xlsx"]).exists()
    md = Path(rep["markdown"]).read_text(encoding="utf-8")
    assert "综合信号" in md


def test_no_models_still_renders(tmp_path, cfg, data_dict):
    result = daily_mod.run_daily(
        cfg,
        data=data_dict,
        session_date=SIGNAL_DATE,
        models={},
        include_ensemble=False,
        generate_report=True,
        with_metrics=False,
        output_dir=tmp_path / "empty_models",
        now=FIXED_NOW,
    )
    payload = _load_latest(result)
    assert payload["signals"] == []
    assert payload["composite"]["target_position"] == 0
    assert payload["meta"]["model_count"] == 0
    assert any("没有可用模型" in warning for warning in payload["meta"]["warnings"])
    md = Path(result["paths"]["reports"]["markdown"]).read_text(encoding="utf-8")
    assert "没有可用模型" in md
