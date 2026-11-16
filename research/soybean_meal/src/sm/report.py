"""中文日报渲染：Markdown / HTML / Excel + matplotlib 图表。

本模块只负责「把已经算好的信号渲染成报告」，不负责取数、不负责跑模型。
每日流水线 :mod:`sm.daily` 会构造一个 render payload（见下），然后调用
:func:`render_report` 生成::

    output/reports/豆粕多模型信号日报_YYYY-MM-DD.md
    output/reports/豆粕多模型信号日报_YYYY-MM-DD.html   # base64 内嵌 PNG，自包含
    output/reports/豆粕多模型信号日报_YYYY-MM-DD.xlsx
    output/figures/price_signals_YYYY-MM-DD.png
    output/figures/equity_YYYY-MM-DD.png
    output/figures/drawdown_YYYY-MM-DD.png

render payload（dict，sm.daily.build_payload 生成）主要字段::

    meta      : signal_date / generated_at / data_cutoff / provisional / data_mode /
                data_mode_cn / decision_time / history_days / model_count /
                models_ready / models_missing / warnings
    market    : last_date / last_price / prev_close / change_pct / atr / atr_pct /
                adx / di_plus / di_minus / er20 / bw_rank / regime / regime_label
    signals   : [DailySignal.to_dict(), ...]（含 metrics 子的 OOS 指标）
    composite : target_position / weighted_score / same_direction / model_count /
                regime_label / comment / components
    history   : [{signal_date, model_key, display_name, target_position,
                  action, action_cn, score}, ...]（最近 N 个交易日）
    charts    : {price: {dates, close}, states: [{model_key, display_name, targets}],
                 equity: [{model_key, display_name, dates, net_value, drawdown, ...}]}
    data_quality : 数据行数 / 起止 / 5 分钟线状态 / 告警

对外只暴露 :func:`render_report` 与三个绘图函数，方便独立调试。
"""

from __future__ import annotations

import base64
import html as html_lib
import logging
import math
import os
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from .config import get, load_config, project_path

LOG = logging.getLogger(__name__)

DEFAULT_TITLE = "豆粕（M）多模型信号日报"
DEFAULT_REPORTS_DIR = "reports"
DEFAULT_FIGURES_DIR = "figures"

POS_CN = {1: "多头", 0: "空仓", -1: "空头"}
POS_SHORT_CN = {1: "多", 0: "空仓", -1: "空"}
TARGET_LOTS_CN = {1: "1 手多", -1: "1 手空", 0: "0 手（空仓）"}

ACTION_CN = {
    "long": "做多信号",
    "short": "做空信号",
    "flat": "空仓信号",
    "hold": "持仓不动信号",
}
ACTION_CLASS = {"long": "long", "short": "short", "flat": "flat", "hold": "hold"}

DISCLAIMER: list[str] = [
    "价格为**后复权主连**：当前价真实、历史价格按换月比率缩放，收益率连续；"
    "1 手固定手数回测下早期年份每手盈亏会被等比缩小（约 2019 年的 0.55 倍），"
    "跨年 / 跨模型比较请看收益率、回撤与夏普，不要看绝对盈亏。",
    "成交口径：T 日收盘前（默认 14:45）生成信号，**T+1 开盘成交**；"
    "回测不模拟盘中触价止损，风控全部通过收盘信号表达，保证信号、回测、日报口径一致。",
    "账户口径：**1 手固定手数、初始本金 5 万元**；手续费 1e-6/边、滑点 0.5 跳、保证金率 7%，"
    "保证金不足时回测会拒绝开仓。",
    "盘中预览：信号基于当日 14:45 前最后一根 5 分钟线合成，成交量按近 20 日中位数 × 时段进度估算；"
    "收盘前行情仍会变化，最终信号以收盘数据为准。",
    "样本外（OOS）区间：2023-01-02 至最新，只用于报告展示，未参与任何参数标定；"
    "样本内（IS）区间：2019-01-02 ~ 2022-12-31。",
    "本报告由程序自动生成，**仅供研究参考，不构成任何投资建议**；期货为杠杆交易，请自行评估风险。",
]


# ======================================================================
# 1. 通用格式化工具
# ======================================================================
def _finite(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def fmt_num(v: Any, nd: int = 2, dash: str = "—") -> str:
    f = _finite(v)
    return dash if f is None else f"{f:.{nd}f}"


def fmt_pct(v: Any, nd: int = 1, dash: str = "—") -> str:
    f = _finite(v)
    return dash if f is None else f"{f * 100:.{nd}f}%"


def fmt_score(v: Any, nd: int = 2, dash: str = "—") -> str:
    f = _finite(v)
    return dash if f is None else f"{f:+.{nd}f}"


def _fmt_confidence(v: Any) -> str:
    f = _finite(v)
    return "—" if f is None else f"{f * 100:.0f}%"


def _action_cn(sig: dict[str, Any]) -> str:
    label = sig.get("action_cn")
    if label:
        return str(label)
    return ACTION_CN.get(str(sig.get("action", "")), "—")


def _md_cell(v: Any) -> str:
    if v is None:
        return "—"
    text = str(v).strip()
    if not text:
        return "—"
    return text.replace("|", "\\|").replace("\n", "<br>")


def _md_table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    head = "| " + " | ".join(_md_cell(h) for h in headers) + " |"
    sep = "| " + " | ".join("---" for _ in headers) + " |"
    body = ["| " + " | ".join(_md_cell(c) for c in row) + " |" for row in rows]
    return "\n".join([head, sep, *body])


def _html_escape(v: Any) -> str:
    return html_lib.escape(str(v), quote=True)


def _html_table(
    headers: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    row_classes: Sequence[str] | None = None,
    table_class: str = "data",
) -> str:
    th = "".join(f"<th>{_html_escape(h)}</th>" for h in headers)
    body = []
    for i, row in enumerate(rows):
        cls = f' class="{row_classes[i]}"' if row_classes and i < len(row_classes) and row_classes[i] else ""
        tds = "".join(f"<td>{_html_escape(c) if c not in (None, '') else '—'}</td>" for c in row)
        body.append(f"<tr{cls}>{tds}</tr>")
    return (
        f'<table class="{table_class}"><thead><tr>{th}</tr></thead>'
        f"<tbody>{''.join(body)}</tbody></table>"
    )


def _relpath_for_md(target: Path, base: Path) -> str:
    try:
        rel = os.path.relpath(str(target), str(base))
    except ValueError:  # Windows 跨盘符
        rel = str(target)
    return rel.replace("\\", "/")


# ======================================================================
# 2. 报告内容组装（Markdown / HTML 共用数据）
# ======================================================================
def _header_rows(payload: dict[str, Any]) -> list[tuple[str, str]]:
    meta = payload.get("meta") or {}
    market = payload.get("market") or {}
    provisional = bool(meta.get("provisional"))
    preview = (
        f"是 —— 盘中合成（数据截止 {meta.get('data_cutoff', '—')}），收盘前仍可能变化"
        if provisional
        else "否 —— 使用日线收盘价"
    )
    mode_cn = meta.get("data_mode_cn") or {
        "intraday": "盘中预览（5 分钟线合成）",
        "daily_close": "日线收盘",
        "fallback_daily": "降级：最近交易日日线收盘",
    }.get(str(meta.get("data_mode", "")), "—")
    change = fmt_pct(market.get("change_pct"), 2)
    return [
        ("信号日期", str(meta.get("signal_date") or "—")),
        ("生成时间", str(meta.get("generated_at") or "—")),
        ("数据截止", str(meta.get("data_cutoff") or "—")),
        ("是否盘中预览", preview),
        ("数据模式", str(mode_cn)),
        (
            "主连价格",
            f"{fmt_num(market.get('last_price'))} 元/吨（日涨跌 {change}，"
            f"开 {fmt_num(market.get('open'))} / 高 {fmt_num(market.get('high'))} / 低 {fmt_num(market.get('low'))}）",
        ),
        (
            "ATR / ATR%",
            f"{fmt_num(market.get('atr'))} 元/吨 / {fmt_pct(market.get('atr_pct'), 2)}",
        ),
        (
            "ADX(14)",
            f"{fmt_num(market.get('adx'), 1)}（+DI {fmt_num(market.get('di_plus'), 1)} / "
            f"-DI {fmt_num(market.get('di_minus'), 1)}）",
        ),
        ("行情状态", f"{market.get('regime_label', '—')} —— {_regime_note(market)}"),
        (
            "覆盖模型",
            f"{int(meta.get('model_count') or 0)} 个"
            f"（就绪 {len(meta.get('models_ready') or [])} / 缺失 {len(meta.get('models_missing') or [])}）",
        ),
    ]


def _regime_note(market: dict[str, Any]) -> str:
    label = str(market.get("regime_label") or "—")
    adx = fmt_num(market.get("adx"), 1)
    er = fmt_num(market.get("er20"), 3)
    if label == "趋势":
        return (
            f"ADX(14)={adx}、ER20={er}，方向性较强：综合信号按「趋势权重」加权，"
            "趋势 / 波段模型权重更高，顺势信号可信度相对更高。"
        )
    if label == "震荡":
        return (
            f"ADX(14)={adx}、ER20={er}，方向性弱、均值回归特征明显：综合信号按「震荡权重」加权，"
            "震荡模型权重更高，单边行情的持续性需谨慎。"
        )
    return (
        f"ADX(14)={adx}、ER20={er}，处于趋势 / 震荡过渡区："
        "综合信号权重接近均衡，建议降低仓位或观望。"
    )


def _main_table_rows(payload: dict[str, Any]) -> list[list[str]]:
    rows: list[list[str]] = []
    for sig in payload.get("signals") or []:
        metrics = sig.get("metrics") or {}
        extras = sig.get("extras") or {}
        conf = extras.get("confidence")
        score = fmt_score(sig.get("score"))
        strength = f"{score}（置信 {_fmt_confidence(conf)}）" if _finite(conf) is not None else score
        reason = str(sig.get("reason") or "").strip() or "—"
        rows.append(
            [
                str(sig.get("display_name") or sig.get("model_key") or "—"),
                str(sig.get("family") or "—"),
                POS_CN.get(int(sig.get("current_position") or 0), "—"),
                POS_CN.get(int(sig.get("target_position") or 0), "—"),
                _action_cn(sig),
                strength,
                reason,
                fmt_pct(metrics.get("oos_ann")),
                fmt_pct(metrics.get("oos_mdd")),
                fmt_num(metrics.get("oos_sharpe")),
            ]
        )
    return rows


MAIN_TABLE_HEADERS = [
    "模型",
    "类型",
    "上期持仓",
    "目标持仓",
    "信号",
    "强度 / 置信",
    "决策理由",
    "样本外年化",
    "样本外最大回撤",
    "样本外夏普",
]


def _composite_lines(payload: dict[str, Any], *, markdown: bool = True) -> list[str]:
    comp = payload.get("composite") or {}
    market = payload.get("market") or {}
    target = int(comp.get("target_position") or 0)
    weighted = fmt_score(comp.get("weighted_score"))
    threshold = fmt_num(comp.get("threshold"), 2)
    same = int(comp.get("same_direction") or 0)
    total = int(comp.get("model_count") or 0)
    regime = str(comp.get("regime_label") or market.get("regime_label") or "—")
    comment = str(comp.get("comment") or "").strip() or _regime_note(market)
    bold = (lambda s: f"**{s}**") if markdown else (lambda s: f"<b>{s}</b>")
    observed = len([s for s in (payload.get("signals") or []) if s.get("model_key") != "ensemble"])
    lines = [
        f"- 目标仓位建议：{bold(TARGET_LOTS_CN.get(target, '—'))}（目标仓位 {target:+d}，1 手 = 10 吨）",
        f"- 加权方向得分：{bold(weighted)}（开仓阈值 {threshold}，得分范围 [-1, +1]）",
        f"- 同向模型数：{bold(f'{same} / {total}')}（仅统计纳入综合加权的模型）",
        f"- 行情状态：{bold(regime)}（{_regime_note(market)}）",
        f"- 综合解读：{comment}",
    ]
    if observed > total:
        lines.append(
            f"- 观察模型数：{observed - total} 个（当前权重为 0，仅展示独立信号，不参与综合投票）"
        )
    return lines


def _component_rows(payload: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    headers = ["子模型", "类型", "上期持仓", "目标持仓", "观点", "方向得分", "决策理由"]
    rows: list[list[str]] = []
    comp = payload.get("composite") or {}
    components = comp.get("components") or []
    if not components:
        signals = [s for s in (payload.get("signals") or []) if s.get("model_key") != "ensemble"]
        components = [
            {
                "display_name": s.get("display_name"),
                "family": s.get("family"),
                "current_position": s.get("current_position"),
                "target_position": s.get("target_position"),
                "action_cn": _action_cn(s),
                "score": s.get("score"),
                "reason": s.get("reason"),
            }
            for s in signals
        ]
    for c in components:
        rows.append(
            [
                str(c.get("display_name") or c.get("model_key") or "—"),
                str(c.get("family") or "—"),
                POS_CN.get(int(c.get("current_position") or 0), "—"),
                POS_CN.get(int(c.get("target_position") or 0), "—"),
                str(c.get("action_cn") or ACTION_CN.get(str(c.get("action", "")), "—")),
                fmt_score(c.get("score")),
                str(c.get("reason") or "").strip() or "—",
            ]
        )
    return headers, rows


def _history_headers_rows(payload: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    signals = payload.get("signals") or []
    order = [str(s.get("model_key")) for s in signals]
    names = {str(s.get("model_key")): str(s.get("display_name") or s.get("model_key")) for s in signals}
    if not order:
        return ["日期"], []
    cells: dict[tuple[str, str], str] = {}
    for row in payload.get("history") or []:
        key = str(row.get("model_key") or "")
        if key not in names:
            continue
        date = str(row.get("signal_date") or "")
        target = int(row.get("target_position") or 0)
        action_cn = str(row.get("action_cn") or ACTION_CN.get(str(row.get("action") or ""), "—"))
        cells[(date, key)] = f"{action_cn}（{target:+d}）" if target else "空仓信号（0）"
    dates = sorted({str(r.get("signal_date")) for r in payload.get("history") or [] if str(r.get("model_key")) in names}, reverse=True)
    headers = ["日期"] + [names[k] for k in order]
    rows = [[d] + [cells.get((d, k), "—") for k in order] for d in dates]
    return headers, rows


def _performance_rows(payload: dict[str, Any]) -> list[list[str]]:
    equity = {str(e.get("model_key")): e for e in ((payload.get("charts") or {}).get("equity") or [])}
    rows: list[list[str]] = []
    for sig in payload.get("signals") or []:
        key = str(sig.get("model_key"))
        m = sig.get("metrics") or {}
        e = equity.get(key) or {}
        rows.append(
            [
                str(sig.get("display_name") or key),
                str(sig.get("family") or "—"),
                fmt_pct(m.get("oos_ret") if _finite(m.get("oos_ret")) is not None else e.get("total_return")),
                fmt_pct(m.get("oos_ann") if _finite(m.get("oos_ann")) is not None else e.get("ann")),
                fmt_pct(m.get("oos_mdd") if _finite(m.get("oos_mdd")) is not None else e.get("mdd")),
                fmt_num(m.get("oos_sharpe") if _finite(m.get("oos_sharpe")) is not None else e.get("sharpe")),
                fmt_num(m.get("oos_calmar") if _finite(m.get("oos_calmar")) is not None else e.get("calmar")),
                fmt_pct(m.get("oos_win_rate")),
                fmt_num(m.get("oos_profit_factor")),
                str(int(m.get("oos_trades") or 0)) if _finite(m.get("oos_trades")) is not None else "—",
                fmt_pct(m.get("oos_exposure")),
            ]
        )
    return rows


PERFORMANCE_HEADERS = [
    "模型",
    "类型",
    "样本外收益",
    "样本外年化",
    "最大回撤",
    "夏普",
    "卡玛",
    "胜率",
    "盈亏比",
    "交易次数",
    "持仓占比",
]


def _data_quality_rows(payload: dict[str, Any]) -> list[tuple[str, str]]:
    dq = payload.get("data_quality") or {}
    daily = dq.get("daily") or {}
    intraday = dq.get("intraday") or {}
    rows = [
        ("日线行数", str(daily.get("rows", "—"))),
        ("日线区间", f"{daily.get('start', '—')} ~ {daily.get('end', '—')}"),
        ("5 分钟线行数", str(intraday.get("rows", "—")) if intraday.get("rows") is not None else "—"),
        ("5 分钟线最后时间", str(intraday.get("last") or "—")),
        ("成交量口径", "盘中为近期中位数 × 时段进度估算；日线为原始成交量"),
    ]
    # meta.warnings 与 data_quality.warnings 通常来自同一列表，去重后再展示
    warnings = list(
        dict.fromkeys(
            list(payload.get("meta", {}).get("warnings") or [])
            + [str(w) for w in (dq.get("warnings") or [])]
        )
    )
    return rows, warnings


# ======================================================================
# 3. 图表（matplotlib + 中文字体）
# ======================================================================
def _pyplot():
    """初始化 matplotlib（Agg 后端 + 中文字体）。返回 (plt, 字体名)。"""
    import matplotlib

    matplotlib.use("Agg", force=True)
    from matplotlib import font_manager, pyplot as plt

    available = {f.name for f in font_manager.fontManager.ttflist}
    candidates = [
        "Microsoft YaHei",
        "微软雅黑",
        "SimHei",
        "Noto Sans CJK SC",
        "Source Han Sans SC",
        "WenQuanYi Zen Hei",
        "Arial Unicode MS",
    ]
    chosen = next((c for c in candidates if c in available), "DejaVu Sans")
    if chosen == "DejaVu Sans":
        LOG.warning("未找到中文字体（Microsoft YaHei/SimHei），图表中文可能显示为方块")
    plt.rcParams["font.sans-serif"] = [chosen, "SimHei", "DejaVu Sans"]
    plt.rcParams["axes.unicode_minus"] = False
    plt.rcParams["figure.max_open_warning"] = 0
    return plt, chosen


def _save_fig(fig, path: Path | str) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(p, dpi=130, bbox_inches="tight", facecolor="white")
    import matplotlib.pyplot as plt

    plt.close(fig)
    return p


def _xtick_positions(n: int, count: int = 10) -> list[int]:
    if n <= 0:
        return []
    step = max(1, n // count)
    return list(range(0, n, step))


def plot_price_signals(payload: dict[str, Any], path: Path | str) -> Path | None:
    """近 N 个交易日的价格曲线 + 每个模型的多空状态条带。"""
    charts = payload.get("charts") or {}
    price = charts.get("price") or {}
    dates = [str(d) for d in (price.get("dates") or [])]
    close = [float(x) for x in (price.get("close") or [])]
    if not dates or not close:
        return None
    states = [s for s in (charts.get("states") or []) if s.get("targets")]
    plt, _ = _pyplot()
    nrow = 1 + len(states)
    height_ratios = [2.6] + [0.32] * len(states)
    fig = plt.figure(figsize=(13.5, 5.0 + 0.30 * len(states)))
    gs = fig.add_gridspec(nrow, 1, height_ratios=height_ratios, hspace=0.06)
    x = np.arange(len(dates))
    ax0 = fig.add_subplot(gs[0])
    ax0.plot(x, close, color="#1f4e79", lw=1.3, label="主连收盘价（后复权）")
    ax0.set_title(f"近 {len(dates)} 个交易日豆粕主连价格与各模型多空状态", fontsize=12, pad=10)
    ax0.set_ylabel("价格（元/吨）", fontsize=9)
    ax0.grid(alpha=0.25, ls="--", lw=0.5)
    ax0.set_xlim(-1, max(len(dates), 1))
    ax0.tick_params(labelbottom=False)
    for spine in ("top", "right"):
        ax0.spines[spine].set_visible(False)
    if dates:
        ax0.set_xticks([])
    long_color, short_color, flat_color = "#c0392b", "#1e8449", "#bdc3c7"
    highlight_color = "#e67e22"
    last_x = float(max(len(dates) - 1, 0))
    ax0.axvline(last_x, color=highlight_color, lw=1.2, ls="--", alpha=0.85, zorder=5)
    comp = payload.get("composite") or {}
    if comp:
        tag = (
            f"最新交易日综合信号：{comp.get('action_cn') or '—'}"
            f"（目标 {int(comp.get('target_position') or 0):+d}，{comp.get('lots_cn') or '—'}）"
        )
        ax0.annotate(
            tag,
            xy=(last_x, close[-1]),
            xytext=(-10, 14),
            textcoords="offset points",
            ha="right",
            fontsize=8.5,
            color="#a04000",
            bbox=dict(boxstyle="round,pad=0.32", fc="#fff4e6", ec=highlight_color, lw=0.9),
            zorder=6,
        )
    last_ax = ax0
    for i, st in enumerate(states):
        ax = fig.add_subplot(gs[i + 1], sharex=ax0)
        ax.tick_params(labelbottom=False)
        ax.axvline(last_x, color=highlight_color, lw=0.9, ls="--", alpha=0.6, zorder=5)
        arr = np.asarray(st.get("targets") or [], dtype=float)
        m = min(len(arr), len(x))
        if m <= 0:
            continue
        xv = x[:m]
        arr = arr[:m]
        ax.step(xv, arr, where="post", color="#34495e", lw=0.7)
        if str(st.get("model_key")) == "ensemble" and m > 0:
            ax.plot(
                [xv[-1]],
                [arr[-1]],
                marker="*",
                ms=12,
                color=highlight_color,
                markeredgecolor="#7e5109",
                zorder=7,
                clip_on=False,
            )
        ax.fill_between(xv, 0, arr, step="post", where=(arr > 0), color=long_color, alpha=0.45, lw=0)
        ax.fill_between(xv, 0, arr, step="post", where=(arr < 0), color=short_color, alpha=0.45, lw=0)
        ax.axhline(0, color=flat_color, lw=0.5)
        ax.set_ylim(-1.4, 1.4)
        ax.set_yticks([-1, 0, 1])
        ax.set_yticklabels(["空", "", "多"], fontsize=6)
        ax.tick_params(axis="y", length=0, pad=8)
        ax.grid(axis="x", alpha=0.12, lw=0.4)
        for spine in ("top", "right", "left"):
            ax.spines[spine].set_visible(False)
        name = str(st.get("display_name") or st.get("model_key") or "")
        name = (
            name.replace("机器学习-", "ML-")
            .replace("RandomForest", "RF")
            .replace("XGBoost", "XGB")
            .replace("SVM", "SVM")
        )
        if len(name) > 12:
            name = name[:11] + "…"
        ax.set_ylabel(name, rotation=0, ha="right", va="center", fontsize=7.5, labelpad=6)
        ax.tick_params(labelleft=False)
        last_ax = ax
    positions = _xtick_positions(len(dates))
    last_ax.set_xticks(positions)
    last_ax.set_xticklabels([dates[i] for i in positions], rotation=30, ha="right", fontsize=7)
    last_ax.tick_params(labelbottom=True, pad=2)
    last_ax.set_xlim(-1, max(len(dates), 1))
    fig.subplots_adjust(left=0.185, right=0.985, top=0.93, bottom=0.12)
    return _save_fig(fig, path)


def _equity_curves(payload: dict[str, Any]) -> list[dict[str, Any]]:
    curves = []
    for e in (payload.get("charts") or {}).get("equity") or []:
        vals = np.asarray(e.get("net_value") or [], dtype=float)
        if len(vals) < 2:
            continue
        curves.append({**e, "x": vals, "display_name": e.get("display_name") or e.get("model_key")})
    return curves


def plot_equity(payload: dict[str, Any], path: Path | str) -> Path | None:
    """各模型样本外净值曲线（起点 = 1.0）。"""
    curves = _equity_curves(payload)
    if not curves:
        return None
    plt, _ = _pyplot()
    fig, ax = plt.subplots(figsize=(12.5, 5.0))
    n = max(len(c["x"]) for c in curves)
    for c in curves:
        ax.plot(np.arange(len(c["x"])), c["x"], lw=1.15, label=str(c["display_name"]))
    ax.axhline(1.0, color="#7f8c8d", lw=0.8, ls="--")
    ax.set_title("各模型样本外净值曲线（OOS 起点 = 1.0）", fontsize=12, pad=10)
    ax.set_ylabel("净值（初始 1.0）", fontsize=9)
    ax.grid(alpha=0.25, ls="--", lw=0.5)
    ax.legend(ncol=2, fontsize=8, loc="upper left", framealpha=0.9)
    dates = [str(d) for d in (curves[0].get("dates") or [])]
    if dates and len(dates) == n:
        pos = _xtick_positions(n)
        ax.set_xticks(pos)
        ax.set_xticklabels([dates[i] for i in pos], rotation=30, ha="right", fontsize=7)
    else:
        ax.set_xlabel("交易日序号", fontsize=9)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    fig.subplots_adjust(left=0.08, right=0.985, top=0.9, bottom=0.16)
    return _save_fig(fig, path)


def plot_drawdown(payload: dict[str, Any], path: Path | str) -> Path | None:
    """各模型样本外回撤曲线（%）。"""
    curves = _equity_curves(payload)
    if not curves:
        return None
    plt, _ = _pyplot()
    fig, ax = plt.subplots(figsize=(12.5, 4.6))
    for c in curves:
        dd = np.asarray(c.get("drawdown") or [], dtype=float)
        if len(dd) >= 2:
            ax.plot(np.arange(len(dd)), dd * 100.0, lw=1.0, label=str(c["display_name"]))
    ax.axhline(0.0, color="#7f8c8d", lw=0.8)
    ax.set_title("各模型样本外回撤曲线", fontsize=12, pad=10)
    ax.set_ylabel("回撤（%）", fontsize=9)
    ax.grid(alpha=0.25, ls="--", lw=0.5)
    ax.legend(ncol=2, fontsize=8, loc="lower left", framealpha=0.9)
    dates = [str(d) for d in (curves[0].get("dates") or [])]
    n = max(len(c["x"]) for c in curves)
    if dates and len(dates) == n:
        pos = _xtick_positions(n)
        ax.set_xticks(pos)
        ax.set_xticklabels([dates[i] for i in pos], rotation=30, ha="right", fontsize=7)
    for spine in ("top", "right"):
        ax.spines[spine].set_visible(False)
    fig.subplots_adjust(left=0.08, right=0.985, top=0.9, bottom=0.17)
    return _save_fig(fig, path)


# ======================================================================
# 4. Markdown 渲染
# ======================================================================
def _render_markdown(
    payload: dict[str, Any],
    figures: dict[str, Path | None],
    reports_dir: Path,
    title: str,
) -> str:
    meta = payload.get("meta") or {}
    lines: list[str] = [f"# {title}（{meta.get('signal_date', '—')}）", ""]

    provisional = bool(meta.get("provisional"))
    badge = "🟡 盘中预览" if provisional else "🟢 收盘信号"
    lines.append(
        f"> {badge} ｜ 数据截止：{meta.get('data_cutoff', '—')} ｜ 生成时间：{meta.get('generated_at', '—')}"
    )
    lines.append("")

    # ---- 一、核心结论
    comp = payload.get("composite") or {}
    lines += ["## 一、核心结论", ""]
    lines += _composite_lines(payload, markdown=True)
    lines.append("")

    # ---- 二、市场概览
    lines += ["## 二、市场概览", ""]
    lines.append(_md_table(["项目", "数值"], _header_rows(payload)))
    lines.append("")

    # ---- 三、各模型信号明细
    lines += ["## 三、各模型信号明细", ""]
    if payload.get("signals"):
        lines.append(_md_table(MAIN_TABLE_HEADERS, _main_table_rows(payload)))
    else:
        lines.append("> ⚠️ 当前没有可用模型（可能模型模块尚未就绪），请先实现模型或检查 config.yaml。")
    lines.append("")

    # ---- 四、综合信号
    lines += ["## 四、综合信号", ""]
    lines += _composite_lines(payload, markdown=True)
    lines.append("")
    comp_headers, comp_rows = _component_rows(payload)
    if comp_rows:
        lines += ["**各子模型观点**", "", _md_table(comp_headers, comp_rows), ""]

    # ---- 五、信号历史
    hist_headers, hist_rows = _history_headers_rows(payload)
    lines += [f"## 五、最近 {meta.get('history_days', len(hist_rows))} 个交易日信号历史", ""]
    if hist_rows:
        lines += [_md_table(hist_headers, hist_rows), ""]
    else:
        lines += ["> 暂无历史信号记录（首次运行会从本次开始累积）。", ""]

    # ---- 六、图表
    lines += ["## 六、图表", ""]
    fig_titles = [
        ("price", "价格与各模型多空状态（近 250 个交易日）"),
        ("equity", "各模型样本外净值曲线"),
        ("drawdown", "各模型样本外回撤曲线"),
    ]
    has_fig = False
    for key, caption in fig_titles:
        p = figures.get(key)
        if not p:
            continue
        has_fig = True
        rel = _relpath_for_md(p, reports_dir)
        lines += [f"### {caption}", "", f"![{caption}]({rel})", ""]
    if not has_fig:
        lines += ["> 暂无可用图表数据。", ""]

    # ---- 七、绩效明细
    lines += ["## 七、绩效明细（样本外）", ""]
    if payload.get("signals"):
        lines += [_md_table(PERFORMANCE_HEADERS, _performance_rows(payload)), ""]
    else:
        lines += ["—", ""]

    # ---- 八、数据质量与降级说明
    lines += ["## 八、数据质量与降级说明", ""]
    dq_rows, warnings = _data_quality_rows(payload)
    lines.append(_md_table(["项目", "数值"], dq_rows))
    lines.append("")
    if warnings:
        lines.append("**告警 / 降级**：")
        lines.append("")
        lines += [f"- ⚠️ {w}" for w in warnings]
        lines.append("")
    else:
        lines += ["- ✅ 数据完整，无降级告警。", ""]

    # ---- 九、口径与风险提示
    lines += ["## 九、口径与风险提示", ""]
    lines += [f"{i}. {t}" for i, t in enumerate(DISCLAIMER, 1)]
    lines += ["", f"> 报告文件：Markdown / HTML（图表 base64 自包含）/ Excel 三种格式同源生成。", ""]
    return "\n".join(lines)


# ======================================================================
# 5. HTML 渲染（自包含）
# ======================================================================
_HTML_CSS = """
:root { --ink:#1d2733; --muted:#5b6b7c; --line:#d9e1e8; --brand:#1f4e79; --bg:#f7f9fb; }
* { box-sizing: border-box; }
body { margin:0; padding:24px; background:var(--bg); color:var(--ink);
       font-family:"Microsoft YaHei","微软雅黑","PingFang SC","Hiragino Sans GB","Source Han Sans SC",sans-serif;
       font-size:14px; line-height:1.65; }
.wrap { max-width:1180px; margin:0 auto; background:#fff; border:1px solid var(--line);
        border-radius:10px; padding:28px 34px 36px; box-shadow:0 2px 14px rgba(31,78,121,.06); }
h1 { color:var(--brand); font-size:24px; margin:0 0 6px; }
h2 { color:var(--brand); font-size:18px; margin:30px 0 10px; padding-bottom:6px;
     border-bottom:2px solid var(--line); }
h3 { color:#2c3e50; font-size:15px; margin:18px 0 8px; }
.badge { display:inline-block; padding:3px 12px; border-radius:20px; font-size:13px; font-weight:600; }
.badge.intraday { background:#fff3cd; color:#8a6d3b; border:1px solid #ffe8a1; }
.badge.close { background:#e7f6ec; color:#1e7b3c; border:1px solid #b7e4c7; }
.meta { color:var(--muted); font-size:13px; margin:6px 0 18px; }
table.data { width:100%; border-collapse:collapse; margin:10px 0 18px; font-size:13px; }
table.data th { background:var(--brand); color:#fff; font-weight:600; padding:8px 9px;
                border:1px solid #2f6690; white-space:nowrap; }
table.data td { padding:7px 9px; border:1px solid var(--line); vertical-align:top; }
table.data tbody tr:nth-child(even) { background:#f6f9fc; }
table.data td:first-child { white-space:nowrap; }
tr.long td:nth-child(5) { color:#c0392b; font-weight:700; }
tr.short td:nth-child(5) { color:#1e8449; font-weight:700; }
tr.flat td:nth-child(5) { color:#7f8c8d; font-weight:700; }
tr.hold td:nth-child(5) { color:#2471a3; font-weight:700; }
ul.comp { list-style:none; padding:0; margin:8px 0 14px; }
ul.comp li { padding:7px 12px; margin:6px 0; background:#eef4f9; border-left:4px solid var(--brand);
             border-radius:4px; }
.warn { background:#fff8e6; border:1px solid #f3d68b; border-radius:6px; padding:10px 14px; margin:10px 0; }
.warn li { margin:4px 0; }
.fig { margin:14px 0 26px; text-align:center; }
.fig img { max-width:100%; border:1px solid var(--line); border-radius:6px; background:#fff; }
.cap { color:var(--muted); font-size:12.5px; margin-top:6px; }
ol.notes li { margin:7px 0; }
.footer { margin-top:28px; padding-top:12px; border-top:1px dashed var(--line);
          color:var(--muted); font-size:12px; }
"""


def _render_html(
    payload: dict[str, Any],
    figures: dict[str, Path | None],
    title: str,
) -> str:
    meta = payload.get("meta") or {}
    provisional = bool(meta.get("provisional"))
    badge_cls = "intraday" if provisional else "close"
    badge_txt = "盘中预览（14:45 合成）" if provisional else "收盘信号"

    parts: list[str] = []
    parts.append(f"<h1>{_html_escape(title)}（{_html_escape(meta.get('signal_date', '—'))}）</h1>")
    parts.append(
        f'<div class="meta"><span class="badge {badge_cls}">{badge_txt}</span>'
        f"　数据截止：{_html_escape(meta.get('data_cutoff', '—'))}"
        f"　生成时间：{_html_escape(meta.get('generated_at', '—'))}</div>"
    )

    # 一、核心结论
    parts.append("<h2>一、核心结论</h2>")
    parts.append('<ul class="comp">')
    for line in _composite_lines(payload, markdown=False):
        text = line.lstrip("- ").strip()
        parts.append(f"<li>{text}</li>")
    parts.append("</ul>")

    # 二、市场概览
    parts.append("<h2>二、市场概览</h2>")
    parts.append(_html_table(["项目", "数值"], _header_rows(payload)))

    # 三、各模型信号明细
    parts.append("<h2>三、各模型信号明细</h2>")
    if payload.get("signals"):
        sig_rows = _main_table_rows(payload)
        classes = [ACTION_CLASS.get(str(s.get("action")), "") for s in payload.get("signals") or []]
        parts.append(_html_table(MAIN_TABLE_HEADERS, sig_rows, row_classes=classes))
    else:
        parts.append('<div class="warn">⚠️ 当前没有可用模型（模型模块尚未就绪），请检查 registry 与 config.yaml。</div>')

    # 四、综合信号
    parts.append("<h2>四、综合信号</h2>")
    parts.append('<ul class="comp">')
    for line in _composite_lines(payload, markdown=False):
        text = line.lstrip("- ").strip()
        parts.append(f"<li>{text}</li>")
    parts.append("</ul>")
    comp_headers, comp_rows = _component_rows(payload)
    if comp_rows:
        parts.append("<h3>各子模型观点</h3>")
        parts.append(_html_table(comp_headers, comp_rows))

    # 五、信号历史
    hist_headers, hist_rows = _history_headers_rows(payload)
    parts.append(f"<h2>五、最近 {int(meta.get('history_days') or len(hist_rows))} 个交易日信号历史</h2>")
    if hist_rows:
        parts.append(_html_table(hist_headers, hist_rows))
    else:
        parts.append("<p>暂无历史信号记录（首次运行会从本次开始累积）。</p>")

    # 六、图表
    parts.append("<h2>六、图表</h2>")
    fig_titles = [
        ("price", "价格与各模型多空状态（近 250 个交易日）"),
        ("equity", "各模型样本外净值曲线"),
        ("drawdown", "各模型样本外回撤曲线"),
    ]
    has_fig = False
    for key, caption in fig_titles:
        p = figures.get(key)
        if not p or not Path(p).exists():
            continue
        has_fig = True
        data_uri = _png_data_uri(Path(p))
        parts.append(
            f'<div class="fig"><img alt="{_html_escape(caption)}" src="{data_uri}">'
            f'<div class="cap">{_html_escape(caption)}</div></div>'
        )
    if not has_fig:
        parts.append("<p>暂无可用图表数据。</p>")

    # 七、绩效明细
    parts.append("<h2>七、绩效明细（样本外）</h2>")
    if payload.get("signals"):
        parts.append(_html_table(PERFORMANCE_HEADERS, _performance_rows(payload)))
    else:
        parts.append("<p>—</p>")

    # 八、数据质量
    parts.append("<h2>八、数据质量与降级说明</h2>")
    dq_rows, warnings = _data_quality_rows(payload)
    parts.append(_html_table(["项目", "数值"], dq_rows))
    if warnings:
        parts.append('<div class="warn"><b>告警 / 降级</b><ul>')
        parts += [f"<li>⚠️ {_html_escape(w)}</li>" for w in warnings]
        parts.append("</ul></div>")
    else:
        parts.append("<p>✅ 数据完整，无降级告警。</p>")

    # 九、口径与风险
    parts.append("<h2>九、口径与风险提示</h2><ol class='notes'>")
    for text in DISCLAIMER:
        parts.append(f"<li>{_html_escape(text.replace('**', ''))}</li>")
    parts.append("</ol>")
    parts.append(
        '<div class="footer">本报告由 quant-platform / soybean_meal 多模型日频信号系统自动生成；'
        "Markdown / HTML / Excel 三种格式同源。仅供研究参考，不构成投资建议。</div>"
    )

    return (
        "<!DOCTYPE html>\n<html lang=\"zh-CN\">\n<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>{_html_escape(title)}（{_html_escape(meta.get('signal_date', '—'))}）</title>\n"
        f"<style>{_HTML_CSS}</style>\n</head>\n<body><div class=\"wrap\">\n"
        + "\n".join(parts)
        + "\n</div></body>\n</html>\n"
    )


def _png_data_uri(path: Path) -> str:
    data = base64.b64encode(path.read_bytes()).decode("ascii")
    return f"data:image/png;base64,{data}"


# ======================================================================
# 6. Excel 渲染
# ======================================================================
def _render_excel(
    payload: dict[str, Any],
    figures: dict[str, Path | None],
    path: Path,
    title: str,
) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter

    meta = payload.get("meta") or {}
    brand = "1F4E79"
    header_fill = PatternFill("solid", fgColor=brand)
    header_font = Font(name="微软雅黑", bold=True, color="FFFFFF", size=10)
    title_font = Font(name="微软雅黑", bold=True, size=15, color=brand)
    subtitle_font = Font(name="微软雅黑", bold=True, size=11, color=brand)
    body_font = Font(name="微软雅黑", size=10)
    muted_font = Font(name="微软雅黑", size=9, color="5B6B7C")
    thin = Side(style="thin", color="D9E1E8")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    wrap = Alignment(wrap_text=True, vertical="top")
    center = Alignment(horizontal="center", vertical="center", wrap_text=True)

    wb = Workbook()

    def _write_header(ws, row: int, headers: Sequence[str]) -> None:
        for col, text in enumerate(headers, 1):
            cell = ws.cell(row=row, column=col, value=text)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = center
            cell.border = border

    def _write_rows(ws, start_row: int, rows: Iterable[Sequence[Any]], center_cols: Sequence[int] = ()) -> int:
        r = start_row
        for row in rows:
            for col, value in enumerate(row, 1):
                cell = ws.cell(row=r, column=col, value=value)
                cell.font = body_font
                cell.border = border
                cell.alignment = center if col in center_cols else wrap
            r += 1
        return r

    def _autosize(ws, widths: dict[int, float] | None = None, default: float = 14) -> None:
        widths = widths or {}
        for col in range(1, ws.max_column + 1):
            letter = get_column_letter(col)
            if col in widths:
                ws.column_dimensions[letter].width = widths[col]
            else:
                longest = 0
                for cell in ws[letter]:
                    if cell.value is not None:
                        longest = max(longest, len(str(cell.value)))
                ws.column_dimensions[letter].width = max(default, min(48, longest * 1.15 + 2))

    # ---------------------------------------------------------- 概览
    ws = wb.active
    ws.title = "概览"
    ws.merge_cells("A1:D1")
    ws["A1"] = f"{title}（{meta.get('signal_date', '—')}）"
    ws["A1"].font = title_font
    ws["A1"].alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 30
    ws["A2"] = (
        ("盘中预览" if meta.get("provisional") else "收盘信号")
        + f" ｜ 数据截止：{meta.get('data_cutoff', '—')} ｜ 生成时间：{meta.get('generated_at', '—')}"
    )
    ws["A2"].font = muted_font
    ws.merge_cells("A2:D2")

    row = 4
    ws.cell(row=row, column=1, value="一、报告信息").font = subtitle_font
    row += 1
    _write_header(ws, row, ["项目", "数值"])
    row += 1
    row = _write_rows(ws, row, _header_rows(payload))

    row += 1
    ws.cell(row=row, column=1, value="二、综合信号").font = subtitle_font
    row += 1
    _write_header(ws, row, ["项目", "数值"])
    row += 1
    comp_rows = []
    for line in _composite_lines(payload, markdown=False):
        text = line.lstrip("- ").strip()
        if "：" in text:
            k, v = text.split("：", 1)
            comp_rows.append((k.strip(), v.strip()))
        else:
            comp_rows.append(("综合解读", text))
    row = _write_rows(ws, row, comp_rows)

    row += 1
    ws.cell(row=row, column=1, value="三、数据质量").font = subtitle_font
    row += 1
    _write_header(ws, row, ["项目", "数值"])
    row += 1
    dq_rows, warnings = _data_quality_rows(payload)
    row = _write_rows(ws, row, dq_rows)
    if warnings:
        row += 1
        ws.cell(row=row, column=1, value="告警 / 降级").font = subtitle_font
        row += 1
        for w in warnings:
            ws.cell(row=row, column=1, value=f"⚠️ {w}").font = body_font
            ws.merge_cells(start_row=row, start_column=1, end_row=row, end_column=4)
            ws.cell(row=row, column=1).alignment = wrap
            row += 1
    _autosize(ws, widths={1: 18, 2: 78, 3: 28, 4: 28})

    # ---------------------------------------------------------- 信号明细
    ws = wb.create_sheet("信号明细")
    ws.freeze_panes = "A2"
    _write_header(ws, 1, MAIN_TABLE_HEADERS)
    sig_rows = _main_table_rows(payload)
    classes = [ACTION_CLASS.get(str(s.get("action")), "") for s in payload.get("signals") or []]
    r = _write_rows(ws, 2, sig_rows, center_cols=(3, 4, 5, 6, 8, 9, 10))
    fill_map = {
        "long": PatternFill("solid", fgColor="FDEDEC"),
        "short": PatternFill("solid", fgColor="EAF7EF"),
        "flat": PatternFill("solid", fgColor="F2F3F4"),
        "hold": PatternFill("solid", fgColor="EBF5FB"),
    }
    for i, cls in enumerate(classes):
        fill = fill_map.get(cls)
        if fill:
            for col in range(1, len(MAIN_TABLE_HEADERS) + 1):
                ws.cell(row=2 + i, column=col).fill = fill
    _autosize(ws, widths={1: 14, 2: 9, 3: 9, 4: 9, 5: 18, 6: 18, 7: 52, 8: 12, 9: 14, 10: 11})

    # ---------------------------------------------------------- 信号历史
    ws = wb.create_sheet("信号历史")
    ws.freeze_panes = "B2"
    hist_headers, hist_rows = _history_headers_rows(payload)
    _write_header(ws, 1, hist_headers)
    if hist_rows:
        _write_rows(ws, 2, hist_rows, center_cols=tuple(range(2, len(hist_headers) + 1)))
    else:
        ws.cell(row=2, column=1, value="暂无历史信号记录").font = body_font
    _autosize(ws, widths={1: 13}, default=22)

    # ---------------------------------------------------------- 绩效
    ws = wb.create_sheet("绩效")
    ws.freeze_panes = "B2"
    _write_header(ws, 1, PERFORMANCE_HEADERS)
    if sig_rows:
        _write_rows(ws, 2, _performance_rows(payload), center_cols=tuple(range(3, len(PERFORMANCE_HEADERS) + 1)))
    _autosize(ws, widths={1: 14, 2: 9, 10: 10}, default=12)

    # ---------------------------------------------------------- 图表
    ws = wb.create_sheet("图表")
    ws["A1"] = "本报告图表（与 Markdown / HTML 同源）"
    ws["A1"].font = subtitle_font
    try:
        from openpyxl.drawing.image import Image as XLImage

        row_img = 3
        for key, caption in (
            ("price", "价格与各模型多空状态"),
            ("equity", "各模型样本外净值曲线"),
            ("drawdown", "各模型样本外回撤曲线"),
        ):
            fig_path = figures.get(key)
            if not fig_path or not Path(fig_path).exists():
                continue
            image = XLImage(str(fig_path))
            scale = min(0.62, 920.0 / max(image.width, 1.0))
            image.width = int(image.width * scale)
            image.height = int(image.height * scale)
            ws.add_image(image, f"A{row_img}")
            ws.cell(row=row_img + 1 + int(image.height / 20), column=1, value=caption).font = muted_font
            row_img += int(image.height / 20) + 4
        if row_img == 3:
            ws["A3"] = "暂无图表数据"
    except Exception as exc:  # noqa: BLE001 - 图片写入失败不影响数据表
        LOG.warning("Excel 图表写入失败（忽略）：%s", exc)
        ws["A3"] = f"图表写入失败：{exc}"

    # ---------------------------------------------------------- 口径说明
    ws = wb.create_sheet("口径说明")
    ws["A1"] = "口径与风险提示"
    ws["A1"].font = subtitle_font
    for i, text in enumerate(DISCLAIMER, 1):
        ws.cell(row=i + 2, column=1, value=f"{i}. {text.replace('**', '')}").alignment = wrap
        ws.merge_cells(start_row=i + 2, start_column=1, end_row=i + 2, end_column=8)
        ws.row_dimensions[i + 2].height = 34
    _autosize(ws, widths={1: 120})

    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# ======================================================================
# 7. 对外入口
# ======================================================================
def render_report(
    payload: dict[str, Any],
    cfg: dict[str, Any] | None = None,
    *,
    output_dir: str | Path | None = None,
    figure_dir: str | Path | None = None,
    title: str | None = None,
    make_figures: bool = True,
) -> dict[str, Any]:
    """把 render payload 渲染成 Markdown / HTML / Excel 三种报告 + 图表。

    参数
    ----
    payload : sm.daily.build_payload 生成的 dict
    cfg : 配置 dict（缺省读取 config.yaml）
    output_dir : 输出根目录（默认 config.report.output_dir = output），
                 报告写 ``<output>/reports``、图表写 ``<output>/figures``
    figure_dir : 单独指定图表目录
    title : 报告标题（默认 config.report.title）
    make_figures : False 时跳过 matplotlib（用于纯数据测试）

    返回
    ----
    dict: report_date / markdown / html / xlsx / figures / payload
    """
    cfg = cfg or load_config()
    meta = payload.get("meta") or {}
    date = str(meta.get("signal_date") or "unknown")

    base = Path(output_dir) if output_dir else project_path(get(cfg, "report.output_dir", "output"))
    reports_dir = base / DEFAULT_REPORTS_DIR
    figures_dir = Path(figure_dir) if figure_dir else base / DEFAULT_FIGURES_DIR
    reports_dir.mkdir(parents=True, exist_ok=True)
    figures_dir.mkdir(parents=True, exist_ok=True)

    title = title or str(meta.get("title") or get(cfg, "report.title", DEFAULT_TITLE))
    # 文件名按任务规范固定为「豆粕多模型信号日报_YYYY-MM-DD」，可通过 config.report.filename_prefix 覆盖
    filename_base = str(get(cfg, "report.filename_prefix", "豆粕多模型信号日报")).strip() or "豆粕多模型信号日报"
    file_stem = f"{filename_base}_{date}"

    # ---- 图表
    figures: dict[str, Path | None] = {"price": None, "equity": None, "drawdown": None}
    if make_figures:
        try:
            figures["price"] = plot_price_signals(payload, figures_dir / f"price_signals_{date}.png")
        except Exception as exc:  # noqa: BLE001 - 单张图失败不阻塞报告
            LOG.warning("价格 / 信号图生成失败：%s", exc)
        try:
            figures["equity"] = plot_equity(payload, figures_dir / f"equity_{date}.png")
        except Exception as exc:  # noqa: BLE001
            LOG.warning("净值曲线图生成失败：%s", exc)
        try:
            figures["drawdown"] = plot_drawdown(payload, figures_dir / f"drawdown_{date}.png")
        except Exception as exc:  # noqa: BLE001
            LOG.warning("回撤曲线图生成失败：%s", exc)

    # ---- Markdown
    md_path = reports_dir / f"{file_stem}.md"
    md_text = _render_markdown(payload, figures, reports_dir, title)
    md_path.write_text(md_text, encoding="utf-8")

    # ---- HTML（base64 内嵌，自包含）
    html_path = reports_dir / f"{file_stem}.html"
    html_text = _render_html(payload, figures, title)
    html_path.write_text(html_text, encoding="utf-8")

    # ---- Excel
    xlsx_path = reports_dir / f"{file_stem}.xlsx"
    try:
        _render_excel(payload, figures, xlsx_path, title)
    except Exception as exc:  # noqa: BLE001 - Excel 失败降级为缺省文件说明
        LOG.error("Excel 报告生成失败：%s", exc)
        raise

    figure_list = [str(p) for p in figures.values() if p]
    return {
        "report_date": date,
        "title": title,
        "markdown": str(md_path),
        "html": str(html_path),
        "xlsx": str(xlsx_path),
        "figures": figure_list,
    }


__all__ = [
    "DISCLAIMER",
    "render_report",
    "plot_price_signals",
    "plot_equity",
    "plot_drawdown",
]
