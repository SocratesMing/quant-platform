"""白糖（SR）多模型日频交易信号系统。

模块结构::

    sm.data        行情读取 / 刷新（日线、5 分钟线、跨品种）
    sm.indicators  技术指标（无未来函数）
    sm.signals     信号语义（空仓 / 做多 / 做空 / 持仓不动）
    sm.backtest    期货逐日事件回测
    sm.evaluate    绩效指标
    sm.models      各模型：趋势 / 波段 / 震荡 / 机器学习
    sm.ensemble    综合信号（行情状态路由 + 加权投票）
    sm.report      日报渲染（Markdown / HTML / Excel）
    sm.daily       每日信号流水线
"""

from __future__ import annotations

__version__ = "1.0.0"
