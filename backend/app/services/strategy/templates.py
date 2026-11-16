"""内置 AKQuant 策略模板。

每个模板都是带内联 ``IntParam`` / ``FloatParam`` / ``BoolParam`` 参数的
``akquant.Strategy`` 子类。``evaluate_signals`` / ``evaluate_weights`` /
``evaluate_portfolio_weights`` 是平台用于复用原有国内撮合引擎的兼容入口；
``on_bar`` / ``on_cross_section`` 可在 AKQuant 原生回测和仿真中直接运行。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

AKQUANT_RESOURCE_DIR = Path(__file__).with_name("akquant_resources")


def _load_akquant_source(name: str) -> str:
    return (AKQUANT_RESOURCE_DIR / f"{name}.py").read_text(encoding="utf-8")


STOCK_FOLLOW_CODE = _load_akquant_source("stock_follow")
ETF_FLOW_CODE = _load_akquant_source("etf_flow")
DUAL_MA = _load_akquant_source("dual_ma")
RSI_REVERSION = _load_akquant_source("rsi_reversion")
BREAKOUT = _load_akquant_source("breakout")
MOMENTUM = _load_akquant_source("momentum")

TEMPLATES: dict[str, dict[str, Any]] = {
    "stock_follow": {
        "name": "个股跟随组合",
        "description": "成交放量、突破质量与多周期趋势共振，支持止盈止损和空仓。",
        "market": "a_share",
        "symbol": "沪深300流动池",
        "period": "1d",
        "tags": ["个股跟随", "趋势", "组合"],
        "code": STOCK_FOLLOW_CODE,
    },
    "etf_flow": {
        "name": "ETF资金流轮动",
        "description": "量价资金流、成交扩张和趋势组合筛选 ETF，支持止盈止损和空仓。",
        "market": "a_share",
        "symbol": "ETF资金流池",
        "period": "1d",
        "tags": ["ETF", "资金流", "组合"],
        "code": ETF_FLOW_CODE,
    },
    "dual_ma": {
        "name": "双均线趋势",
        "description": "经典双均线交叉趋势跟随，适合股票与期货日线，回测速度最快。",
        "market": "a_share",
        "symbol": "600519",
        "period": "1d",
        "tags": ["趋势", "均线", "入门"],
        "code": DUAL_MA,
    },
    "rsi_reversion": {
        "name": "RSI 超卖反转",
        "description": "震荡市场均值回归策略，适合外汇与贵金属的小时级别。",
        "market": "forex",
        "symbol": "EURUSD",
        "period": "60m",
        "tags": ["均值回归", "RSI", "外汇"],
        "code": RSI_REVERSION,
    },
    "breakout": {
        "name": "唐奇安通道突破",
        "description": "海龟式通道突破 + ATR 止损，适合期货与贵金属趋势行情。",
        "market": "futures",
        "symbol": "RB0",
        "period": "1d",
        "tags": ["突破", "趋势", "ATR"],
        "code": BREAKOUT,
    },
    "momentum": {
        "name": "动量轮动",
        "description": "基于 N 日动量的择时策略，适合美股/港股等单边行情。",
        "market": "us_stock",
        "symbol": "AAPL",
        "period": "1d",
        "tags": ["动量", "择时"],
        "code": MOMENTUM,
    },
}


def get_template(name: str) -> dict[str, Any] | None:
    return TEMPLATES.get(name)


def build_strategy_code(template: str | None, custom_code: str | None = None) -> str:
    """按模板名或自定义代码生成初始策略代码。"""
    if custom_code and custom_code.strip():
        return custom_code
    template_data = get_template(template or "dual_ma") or get_template("dual_ma")
    assert template_data is not None
    return str(template_data["code"])
