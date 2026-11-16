# -*- coding: utf-8 -*-
"""生成《豆粕基本面因子地图》自包含 HTML 看板。

内容:
- 传导图（docs/豆粕产业链与因子传导图.png，base64 内嵌）
- 最新基本面仪表盘（output/tuning/fundamentals_snapshot.json，若存在）
- 输入→输出映射表（docs/fundamentals_feature_map.csv）
- 数据源可得性 / 防未来函数规则 / P0-P1-P2 路线图

输出: output/reports/豆粕基本面因子地图.html
运行: python scripts/build_fundamentals_html.py
"""
from __future__ import annotations

import base64
import json
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
REPORTS = ROOT / "output" / "reports"
CSV_MAP = DOCS / "fundamentals_feature_map.csv"
DIAGRAM = DOCS / "豆粕产业链与因子传导图.png"
SNAPSHOT = ROOT / "output" / "tuning" / "fundamentals_snapshot.json"
OUT = REPORTS / "豆粕基本面因子地图.html"

CAT_COLORS = {
    "成本端": "#2f6fed",
    "供给端": "#e8743b",
    "需求端": "#19a974",
    "外盘政策": "#9b51e0",
    "宏观金融": "#0e9aa7",
    "市场结构": "#d64545",
}


def _b64(path: Path) -> str:
    return base64.b64encode(path.read_bytes()).decode("ascii")


def _badge(text: str, color: str = "#2f6fed") -> str:
    return (f'<span style="display:inline-block;background:{color}18;color:{color};'
            f'border:1px solid {color}44;border-radius:999px;padding:1px 8px;'
            f'font-size:11px;white-space:nowrap">{text}</span>')


def _pct_bar(pct: float | None) -> str:
    if pct is None:
        return '<span style="color:#9ca3af">N/A</span>'
    p = max(0.0, min(100.0, float(pct)))
    color = "#d64545" if p >= 85 or p <= 15 else "#2f6fed"
    return (
        f'<div style="display:flex;align-items:center;gap:6px">'
        f'<div style="flex:1;height:6px;background:#eef2f7;border-radius:4px;overflow:hidden">'
        f'<div style="width:{p:.1f}%;height:100%;background:{color};border-radius:4px"></div></div>'
        f'<span style="font-size:11px;color:#6b7280;min-width:38px;text-align:right">{p:.0f}%</span></div>'
    )


def _fmt(v, nd=2) -> str:
    if v is None:
        return "N/A"
    try:
        return f"{float(v):,.{nd}f}"
    except Exception:
        return str(v)


def render_factor_table(df: pd.DataFrame) -> str:
    rows = []
    for _, r in df.iterrows():
        cat = str(r.get("category", ""))
        color = CAT_COLORS.get(cat, "#2f6fed")
        prio = str(r.get("priority", ""))
        status = str(r.get("status", ""))
        status_color = "#19a974" if status.startswith("已可接入") else ("#e8743b" if status.startswith("部分") else "#6b7280")
        rows.append(
            f'<tr data-cat="{cat}">'
            f'<td style="white-space:nowrap">{_badge(cat, color)}</td>'
            f'<td style="white-space:nowrap;font-weight:600;color:#1e3a8a">{r.get("factor_id", "")}</td>'
            f'<td style="min-width:150px;font-weight:600">{r.get("factor_name", "")}</td>'
            f'<td style="min-width:180px;color:#4b5563">{r.get("inputs", "")}</td>'
            f'<td style="white-space:nowrap">{r.get("frequency", "")}</td>'
            f'<td style="white-space:nowrap;color:#6b7280">{r.get("publish_lag", "")}</td>'
            f'<td style="min-width:220px;color:#4b5563">{r.get("direction", "")}</td>'
            f'<td style="min-width:120px">{r.get("usage_layer", "")}</td>'
            f'<td>{_badge(status, status_color)}</td>'
            f'<td style="white-space:nowrap">{_badge(prio, "#9b51e0" if prio == "P0" else "#6b7280")}</td>'
            f'</tr>'
        )
    cats = list(dict.fromkeys(df["category"].tolist()))
    buttons = "".join(
        f'<button class="filter-btn{" active" if i == 0 else ""}" data-cat="{c}">{c}</button>'
        for i, c in enumerate(cats)
    )
    return f"""
    <div class="filters">
      <button class="filter-btn active" data-cat="all">全部</button>
      {buttons}
    </div>
    <div style="overflow-x:auto">
      <table id="factor-table">
        <thead><tr>
          <th>类别</th><th>ID</th><th>因子</th><th>输入变量</th><th>频率</th>
          <th>发布滞后</th><th>方向含义</th><th>使用层</th><th>接入状态</th><th>优先级</th>
        </tr></thead>
        <tbody>{''.join(rows)}</tbody>
      </table>
    </div>
    """


def render_snapshot(snap: dict | None) -> str:
    if not snap:
        return """
        <section class="card">
          <h2>2. 最新基本面仪表盘 <span class="badge">P0 观察层</span></h2>
          <div class="note">尚未生成快照。运行 <code>python scripts/fetch_fundamentals.py</code>
          后，这里会展示最新基本面读数、历史分位与风险提示。</div>
        </section>
        """
    comp = snap.get("composite", {}) or {}
    score = comp.get("score")
    stance = comp.get("stance", "")
    stance_color = "#d64545" if (score is not None and score <= -0.3) else ("#19a974" if (score is not None and score >= 0.3) else "#6b7280")

    factor_cards = []
    order = [
        ("basis", "豆粕基差", "元/吨"),
        ("basis_rate_pct", None, None),
        ("inventory", "交易所库存/仓单", ""),
        ("crush_revenue", "压榨综合价值（收入端）", "元/吨大豆"),
        ("oil_meal_ratio", "油粕比", "倍"),
        ("meal_rm_spread", "豆粕-菜粕价差", "元/吨"),
        ("meal_corn_ratio", "豆粕/玉米比价", "倍"),
        ("hog_price", "生猪均价", "元/kg"),
        ("hog_cost", "生猪养殖成本", "元/头"),
        ("hog_profit", "生猪养殖利润（估算）", "元/头"),
    ]
    f = snap.get("factors", {}) or {}
    for key, label, unit in order:
        item = f.get(key)
        if not item:
            continue
        val = item.get("value")
        pct = item.get("pct")
        factor_cards.append(f"""
        <div class="factor-card">
          <div class="fc-title">{label}<span class="fc-unit">{item.get('unit') or unit or ''}</span></div>
          <div class="fc-value">{_fmt(val)}</div>
          <div class="fc-bar-label">历史分位</div>
          {_pct_bar(pct)}
          <div class="fc-note">{item.get('note', '')}</div>
          <div class="fc-date">截止 {item.get('as_of') or 'N/A'}</div>
        </div>""")

    risk_items = "".join(f"<li>{r}</li>" for r in snap.get("risk_flags", []))
    quality_rows = "".join(
        f"<tr><td>{q.get('dataset')}</td><td>{_badge(q.get('status',''), '#19a974' if q.get('status')=='ok' else '#e8743b')}</td>"
        f"<td>{q.get('latest') or 'N/A'}</td><td>{q.get('rows', 0)}</td>"
        f"<td>{'N/A' if q.get('stale_days') is None else str(q.get('stale_days')) + ' 天'}</td></tr>"
        for q in snap.get("data_quality", [])
    )
    return f"""
    <section class="card">
      <h2>2. 最新基本面仪表盘 <span class="badge">P0 观察层 · 不改变信号</span></h2>
      <div class="desc">数据截止 <b>{snap.get('as_of')}</b>；由 <code>scripts/fetch_fundamentals.py</code> 生成。
        以下读数只用于观察与风险提示，<b>不参与</b>四类信号生成。</div>
      <div class="score-panel">
        <div>
          <div class="score-label">综合基本面评分</div>
          <div class="score-value" style="color:{stance_color}">{_fmt(score, 3)}</div>
          <div class="score-stance" style="color:{stance_color}">{stance}</div>
        </div>
        <div class="score-note">
          评分 = Σ(权重 × 方向 × 历史分位标准化)，范围 −1~+1。<br>
          评分偏低表示基本面偏空，偏高表示偏多；基于未经验证的方向假设，仅供观察。<br>
          <b>该评分不会改变任何模型的交易信号。</b>
        </div>
      </div>
      <div class="factor-grid">{''.join(factor_cards)}</div>
      <div class="grid2" style="margin-top:16px">
        <div>
          <h3 style="margin:8px 0 6px;font-size:14px">风险提示</h3>
          <ul class="risk-list">{risk_items}</ul>
        </div>
        <div>
          <h3 style="margin:8px 0 6px;font-size:14px">数据质量</h3>
          <div style="overflow-x:auto">
            <table><thead><tr><th>数据集</th><th>状态</th><th>最新</th><th>行数</th><th>距截止日</th></tr></thead>
            <tbody>{quality_rows}</tbody></table>
          </div>
        </div>
      </div>
    </section>
    """


DATA_SOURCES = """
<table>
  <thead><tr><th>数据类别</th><th>具体数据</th><th>来源 / 接口</th><th>频率</th><th>免费可得性</th><th>备注</th></tr></thead>
  <tbody>
    <tr><td>现货 / 基差</td><td>豆粕、菜粕、豆油、玉米、豆一现货与基差</td><td><code>akshare.futures_spot_price_daily</code></td><td>日</td><td>✅ 已验证</td><td>含主力/近月基差率，可回溯 1.5 年+</td></tr>
    <tr><td>库存 / 仓单</td><td>豆粕期货库存与增减</td><td><code>akshare.futures_inventory_em("豆粕")</code></td><td>日</td><td>✅ 已验证</td><td>交易所口径，约近 3 个月，需持续积累</td></tr>
    <tr><td>养殖</td><td>生猪均价、养殖成本、生猪供给指标</td><td><code>futures_hog_core / hog_cost / hog_supply</code></td><td>日</td><td>✅ 已验证</td><td>供给指标口径待确认且疑似停更</td></tr>
    <tr><td>现货（短序列）</td><td>大豆、育肥猪配合料、玉米现货</td><td><code>spot_*_soozhu</code></td><td>日</td><td>✅ 已验证</td><td>仅约 2 周历史，作成本/替代观察</td></tr>
    <tr><td>生猪指数</td><td>生猪现货价格指数（周频）</td><td><code>akshare.index_hog_spot_price</code></td><td>周</td><td>✅ 已验证</td><td>2015 年起长历史，可交叉验证</td></tr>
    <tr><td>外盘成本</td><td>CBOT 大豆、CNF 升贴水、海运费</td><td>行情源 / 经纪商 / BDI</td><td>日/周</td><td>⚠️ 部分免费</td><td>akshare 外盘接口需换 symbol；升贴水多需付费</td></tr>
    <tr><td>压榨 / 商业库存</td><td>油厂开机率、周度压榨量、豆粕商业库存、合同未执行</td><td>Mysteel / 我的农产品网 / 卓创</td><td>周</td><td>❌ 付费</td><td>基本面研究最关键的周频数据</td></tr>
    <tr><td>USDA</td><td>WASDE、优良率、出口销售</td><td>USDA / NASS</td><td>月/周</td><td>✅ 免费</td><td>需自行解析报告并记录发布时点</td></tr>
    <tr><td>CFTC</td><td>基金净持仓</td><td><code>akshare.macro_usa_cftc_*</code> / CFTC</td><td>周</td><td>✅ 免费</td><td>周五发布，注意滞后</td></tr>
    <tr><td>天气 / ENSO</td><td>南美/美豆产区降水、干旱、ONI</td><td>NOAA / CPC</td><td>日/月</td><td>✅ 免费</td><td>需加工成产区指数（P2）</td></tr>
    <tr><td>宏观 / 海关</td><td>汇率、美元、原油、进口量、饲料产量</td><td>行情 / 海关总署 / 饲料工业协会</td><td>日/月</td><td>✅ 免费</td><td>月频数据有 1 个月左右发布滞后</td></tr>
  </tbody>
</table>
"""

ROADMAP = """
<table>
  <thead><tr><th>阶段</th><th>时间</th><th>接入内容</th><th>对信号的影响</th><th>验收标准</th></tr></thead>
  <tbody>
    <tr><td><b>P0 观察</b></td><td>1~2 周</td><td>基差、交易所库存/仓单、生猪价格/成本、饲料/大豆/玉米现货 → 日报基本面仪表盘 + JSON 快照</td><td>不改信号，只展示</td><td>连续 3~6 个月记录评分与未来 5/10 日收益，计算 IC</td></tr>
    <tr><td><b>P1 过滤/特征</b></td><td>1~2 月</td><td>补齐周度压榨/商业库存、USDA/CFTC、汇率/运费；构造 F1~F20 因子</td><td>规则模型 regime 过滤；综合信号风险 overlay；ML 新增 6~10 个基本面特征</td><td>OOS 方向命中率提升 ≥0.5pp 或最大回撤下降 ≥1pp，否则不上线</td></tr>
    <tr><td><b>P2 深度</b></td><td>3~6 月</td><td>南美/美豆天气指数、船期/到港、替代品平衡表、卫星/遥感</td><td>事件窗口降仓/跟随；改善极端行情回撤</td><td>尾部风险（最大回撤/单日损失）下降，且不显著劣化收益</td></tr>
  </tbody>
</table>
"""

RULES = """
<ol class="rules">
  <li><b>按发布日对齐</b>：日频数据 +1 天、周频 +7 天、月频 +35 天生效；禁止用统计期结束日直接对齐。</li>
  <li><b>外盘时差</b>：CBOT 收盘（北京时间凌晨）→ 国内夜盘/次日日盘；进口成本用“前一交易日 CBOT + 当日汇率”。</li>
  <li><b>修订值</b>：保存 <code>publish_date</code> 与 <code>last_updated</code>，回测用首次发布值，避免“修订后的完美数据”。</li>
  <li><b>缺失与停更</b>：<code>ffill(limit=N)</code>，超过 N 天视为缺失；禁止向前填充未来值。</li>
  <li><b>频率统一</b>：周/月频因子对齐到日频时保留“最近发布值 + 发布天数”，或只进入周度 regime 层。</li>
  <li><b>样本外纪律</b>：因子方向/阈值只允许在 IS（2021-02-18 ~ 2022-12-31）选择，OOS（2023-01-02 起）只报告。</li>
</ol>
"""


def build_html(snap: dict | None, df_map: pd.DataFrame) -> str:
    gen = datetime.now().strftime("%Y-%m-%d %H:%M")
    n_factors = len(df_map)
    n_p0 = int((df_map["priority"] == "P0").sum())
    n_ready = int(df_map["status"].astype(str).str.startswith("已可接入").sum())

    diagram_tag = ""
    if DIAGRAM.exists():
        diagram_tag = f'<img class="diagram" src="data:image/png;base64,{_b64(DIAGRAM)}" alt="豆粕基本面传导图"/>'
    else:
        diagram_tag = '<div class="note">未找到传导图，请先运行 <code>python scripts/build_fundamentals_diagram.py</code>。</div>'

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>豆粕基本面因子地图 · 从输入到输出</title>
<style>
  :root {{
    --blue:#2f6fed; --orange:#e8743b; --green:#19a974; --purple:#9b51e0;
    --ink:#1f2937; --muted:#6b7280; --line:#e5e7eb; --bg:#f6f8fb; --card:#ffffff;
  }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--ink);
         font-family:"Microsoft YaHei","PingFang SC","Noto Sans CJK SC",Arial,sans-serif; }}
  .wrap {{ max-width:1300px; margin:0 auto; padding:28px 20px 60px; }}
  header.hero {{ background:linear-gradient(135deg,#0f2b66 0%,#2f6fed 55%,#5b8def 100%);
                 color:#fff; border-radius:16px; padding:26px 30px; box-shadow:0 10px 30px rgba(47,111,237,.22); }}
  header.hero h1 {{ margin:0 0 8px; font-size:25px; letter-spacing:.5px; }}
  header.hero .sub {{ opacity:.92; font-size:13px; line-height:1.75; }}
  .chips {{ display:flex; flex-wrap:wrap; gap:8px; margin-top:14px; }}
  .chip {{ background:rgba(255,255,255,.16); border:1px solid rgba(255,255,255,.3);
           padding:4px 10px; border-radius:999px; font-size:12px; }}
  .kpi-grid {{ display:grid; grid-template-columns:repeat(4,1fr); gap:14px; margin:20px 0 8px; }}
  .kpi-card {{ background:var(--card); border:1px solid var(--line); border-radius:14px;
               padding:16px 18px; box-shadow:0 3px 10px rgba(15,23,42,.05); }}
  .kpi-icon {{ font-size:20px; margin-bottom:6px; }}
  .kpi-title {{ color:var(--muted); font-size:12.5px; }}
  .kpi-value {{ font-size:26px; font-weight:700; margin:4px 0 2px; color:var(--blue); }}
  .kpi-sub {{ font-size:12px; color:var(--muted); line-height:1.6; }}
  section.card {{ background:var(--card); border:1px solid var(--line); border-radius:14px;
                  padding:20px 22px; margin-top:18px; box-shadow:0 3px 10px rgba(15,23,42,.04); }}
  section.card h2 {{ margin:0 0 4px; font-size:18px; }}
  section.card .desc {{ color:var(--muted); font-size:12.5px; margin-bottom:12px; line-height:1.75; }}
  .badge {{ display:inline-block; background:#e8f0ff; color:#1d4ed8; border-radius:999px;
            padding:2px 9px; font-size:11.5px; margin-left:6px; }}
  .diagram {{ width:100%; border:1px solid #eef1f6; border-radius:10px; background:#fff; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.6px; }}
  th, td {{ padding:8px 10px; border-bottom:1px solid var(--line); text-align:left; vertical-align:top; }}
  th {{ background:#f3f6fb; color:#374151; font-weight:600; white-space:nowrap; position:sticky; top:0; }}
  tr:hover td {{ background:#fafcff; }}
  code {{ background:#f3f4f6; border-radius:5px; padding:1px 5px; font-size:11.5px; }}
  .note {{ border-left:3px solid var(--orange); background:#fff8f1; padding:9px 12px;
           border-radius:0 8px 8px 0; color:#7c4a1e; font-size:12.5px; line-height:1.7; margin:10px 0; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:8px; margin:6px 0 12px; }}
  .filter-btn {{ border:1px solid var(--line); background:#fff; color:var(--muted);
                 border-radius:999px; padding:5px 12px; font-size:12px; cursor:pointer; }}
  .filter-btn:hover {{ border-color:#c7d2fe; color:var(--blue); }}
  .filter-btn.active {{ background:var(--blue); border-color:var(--blue); color:#fff; }}
  .grid2 {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; }}
  .score-panel {{ display:grid; grid-template-columns:260px 1fr; gap:24px; align-items:center;
                  background:linear-gradient(120deg,#f8fafc 0%,#eef4ff 100%);
                  border:1px solid #e3ebf8; border-radius:14px; padding:18px 22px; margin:6px 0 16px; }}
  .score-label {{ font-size:12.5px; color:var(--muted); }}
  .score-value {{ font-size:44px; font-weight:800; line-height:1.15; }}
  .score-stance {{ font-size:14px; font-weight:700; }}
  .score-note {{ font-size:12.5px; color:#4b5563; line-height:1.85; }}
  .factor-grid {{ display:grid; grid-template-columns:repeat(3,1fr); gap:12px; }}
  .factor-card {{ background:#fbfcfe; border:1px solid #e9eef6; border-radius:12px; padding:12px 14px; }}
  .fc-title {{ font-size:12.5px; color:#374151; font-weight:600; }}
  .fc-unit {{ color:#9ca3af; font-weight:400; font-size:11px; margin-left:6px; }}
  .fc-value {{ font-size:22px; font-weight:700; color:#1e3a8a; margin:4px 0 6px; }}
  .fc-bar-label {{ font-size:11px; color:#9ca3af; margin-bottom:3px; }}
  .fc-note {{ font-size:11px; color:#6b7280; margin-top:8px; line-height:1.55; }}
  .fc-date {{ font-size:10.5px; color:#9ca3af; margin-top:6px; }}
  .risk-list {{ margin:4px 0 0 18px; padding:0; font-size:12.5px; line-height:1.9; color:#7c2d12; }}
  .rules {{ margin:4px 0 0 20px; padding:0; font-size:13px; line-height:1.95; color:#374151; }}
  .links a {{ color:var(--blue); text-decoration:none; margin-right:14px; font-size:12.5px; }}
  .links a:hover {{ text-decoration:underline; }}
  footer {{ margin-top:26px; color:var(--muted); font-size:11.5px; line-height:1.9; }}
  @media (max-width: 1020px) {{
    .kpi-grid {{ grid-template-columns:repeat(2,1fr); }}
    .grid2 {{ grid-template-columns:1fr; }}
    .factor-grid {{ grid-template-columns:repeat(2,1fr); }}
    .score-panel {{ grid-template-columns:1fr; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <header class="hero">
    <h1>豆粕基本面因子地图 · 从输入到输出</h1>
    <div class="sub">
      豆粕 = 进口大豆的压榨副产品：定价核心是<b>进口大豆成本（外盘+汇率+升贴水+运费）</b>，
      国内压榨/库存/养殖需求决定<b>基差与阶段性强弱</b>。
      本页把基本面拆成「输入 → 传导 → 因子 → 使用层 → 四类信号/日报」五段，并给出接入路线图。
    </div>
    <div class="chips">
      <span class="chip">6 大因子类别 · {n_factors} 个因子</span>
      <span class="chip">P0 已可接入 {n_ready} 项 · P0 优先 {n_p0} 项</span>
      <span class="chip">当前系统：价格/量仓/跨品种/日历</span>
      <span class="chip">基本面：P0 观察层（不改信号）</span>
      <span class="chip">生成时间 {gen}</span>
    </div>
  </header>

  <div class="kpi-grid">
    <div class="kpi-card">
      <div class="kpi-icon">🏭</div>
      <div class="kpi-title">产业链环节</div>
      <div class="kpi-value">5 段</div>
      <div class="kpi-sub">进口大豆 → 油厂压榨 → 豆粕/豆油 → 饲料 → 养殖</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-icon">🔗</div>
      <div class="kpi-title">核心传导链</div>
      <div class="kpi-value">4 条</div>
      <div class="kpi-sub">成本链 / 供给链 / 需求链 / 替代比价链</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-icon">📊</div>
      <div class="kpi-title">因子清单</div>
      <div class="kpi-value">{n_factors}</div>
      <div class="kpi-sub">含公式、频率、发布滞后、方向假设与使用层</div>
    </div>
    <div class="kpi-card">
      <div class="kpi-icon">🚦</div>
      <div class="kpi-title">接入阶段</div>
      <div class="kpi-value">P0</div>
      <div class="kpi-sub">先观察 3~6 个月，验证后再进入过滤/特征</div>
    </div>
  </div>

  <section class="card">
    <h2>1. 输入 → 传导 → 输出 全景图</h2>
    <div class="desc">左列是原始数据，中列是中间变量（成本、利润、库存、需求、结构），右列是模型使用层与最终四类信号；
      底部是 P0 日报仪表盘（只读）。<b>基本面只做减法/风控，不凭空产生方向。</b></div>
    {diagram_tag}
  </section>

  {render_snapshot(snap)}

  <section class="card">
    <h2>3. 输入 → 输出映射表 <span class="badge">可筛选</span></h2>
    <div class="desc">每行是一个候选因子：输入变量 → 频率/发布滞后 → 方向假设 → 在系统中的使用层 → 当前接入状态。
      方向假设必须经过 walk-forward 检验，不能直接写死为规则。</div>
    {render_factor_table(df_map)}
  </section>

  <section class="card">
    <h2>4. 数据源与可得性（2026-11-06 实测）</h2>
    <div class="desc">P0 只用“已验证可免费获取”的数据；付费的周度压榨/商业库存是 P1 的关键缺口。</div>
    {DATA_SOURCES}
    <div class="note">已验证项：现货/基差、交易所库存/仓单、生猪价格/成本、饲料/大豆/玉米现货（短序列）、
      生猪现货指数（周频）。CBOT/CNF/海运费、油厂开机率/压榨量/商业库存需要额外数据源。</div>
  </section>

  <section class="card">
    <h2>5. 防未来函数规则 <span class="badge">必须遵守</span></h2>
    <div class="desc">基本面数据最大的风险不是“没用”，而是“用错日期”——月频/周频数据的发布滞后必须显式建模。</div>
    {RULES}
  </section>

  <section class="card">
    <h2>6. 接入路线图 P0 / P1 / P2</h2>
    <div class="desc">先观察、再过滤、最后做深度数据；每一阶段都有明确的验收标准，不通过不进入下一阶段。</div>
    {ROADMAP}
  </section>

  <section class="card">
    <h2>7. 相关文件</h2>
    <div class="links">
      <a href="../../docs/豆粕基本面因子梳理.md">docs/豆粕基本面因子梳理.md（完整设计文档）</a>
      <a href="../../docs/fundamentals_feature_map.csv">docs/fundamentals_feature_map.csv（因子清单）</a>
      <a href="../../docs/豆粕产业链与因子传导图.png">docs/豆粕产业链与因子传导图.png（传导图）</a>
      <a href="豆粕基本面仪表盘_{snap.get('as_of') if snap else 'latest'}.md">豆粕基本面仪表盘.md（最新快照）</a>
    </div>
    <div class="note">本页由 <code>scripts/build_fundamentals_html.py</code> 生成，图片与数据均已内嵌，可离线打开。
      基本面为 P0 观察层，四类信号（空仓/做多/做空/持仓不动）仍由价格类模型给出，未被本页修改。</div>
  </section>

  <footer>
    免责声明：本文档为研究设计与数据观察，不构成投资建议。所有因子/规则在进入信号前必须经过
    IS 选择 + OOS 验证，并遵守发布日对齐与防未来函数规则。<br>
    生成脚本：<code>build_fundamentals_diagram.py</code> / <code>fetch_fundamentals.py</code> /
    <code>build_fundamentals_html.py</code>　|　项目：research/soybean_meal
  </footer>
</div>
<script>
(function() {{
  var btns = document.querySelectorAll('.filter-btn');
  var rows = document.querySelectorAll('#factor-table tbody tr');
  btns.forEach(function(b) {{
    b.addEventListener('click', function() {{
      btns.forEach(function(x) {{ x.classList.remove('active'); }});
      b.classList.add('active');
      var cat = b.getAttribute('data-cat');
      rows.forEach(function(r) {{
        r.style.display = (cat === 'all' || r.getAttribute('data-cat') === cat) ? '' : 'none';
      }});
    }});
  }});
}})();
</script>
</body>
</html>
"""


def main() -> None:
    if not CSV_MAP.exists():
        raise SystemExit(f"missing {CSV_MAP}")
    df = pd.read_csv(CSV_MAP, encoding="utf-8-sig")
    snap = None
    if SNAPSHOT.exists():
        try:
            snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            print(f"warn: snapshot unreadable: {exc}")
    html = build_html(snap, df)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(html, encoding="utf-8")
    print(f"saved: {OUT} ({OUT.stat().st_size/1024:.0f} KB)")


if __name__ == "__main__":
    main()
