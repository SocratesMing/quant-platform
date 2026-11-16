"""未配置大模型时的规则兜底：按关键词映射到内置策略模板。

它保证问答页在离线 / 未配置 API Key 时依然可用，只是不做「自然语言推理」，
而是用确定性的关键词匹配选模板，再走完全相同的校验 + 回测流程。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.schemas.market import MarketKey, Period
from app.services.strategy.templates import TEMPLATES

KEYWORDS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("rsi_reversion", ("rsi", "超卖", "超买", "反转", "均值回归", "回归", "震荡")),
    ("breakout", ("突破", "通道", "海龟", "唐奇安", "新高", "breakout", "atr")),
    ("momentum", ("动量", "轮动", "momentum", "趋势跟踪", "强者恒强")),
    ("dual_ma", ("均线", "金叉", "死叉", "双均线", "ma", "趋势", "moving average")),
)


@dataclass(slots=True)
class FallbackPlan:
    template: str
    name: str
    description: str
    code: str
    market: MarketKey
    symbol: str
    period: Period
    summary: str


def match_template(message: str) -> str:
    text = (message or "").lower()
    for template, keywords in KEYWORDS:
        if any(keyword.lower() in text for keyword in keywords):
            return template
    return "dual_ma"


def build_fallback_plan(message: str) -> FallbackPlan:
    template_key = match_template(message)
    template = TEMPLATES.get(template_key) or TEMPLATES["dual_ma"]
    label = str(template["name"])
    summary = (
        f"当前未配置大模型，已按关键词匹配到内置模板「{label}」。\n\n"
        f"{template['description']}\n\n"
        "如需真正的自然语言策略生成（自动选标的、调参、解释），"
        "请点击左下角「设置」填写大模型 URL 与 API Key 后再试。"
    )
    return FallbackPlan(
        template=template_key,
        name=label,
        description=str(template["description"]),
        code=str(template["code"]),
        market=MarketKey(str(template["market"])),
        symbol=str(template["symbol"]),
        period=Period(str(template["period"])),
        summary=summary,
    )
