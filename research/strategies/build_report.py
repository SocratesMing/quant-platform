"""生成《期货品种策略库》HTML 报告、Markdown 摘要与 Excel 明细。"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

BASE = Path(__file__).resolve().parent
RES = BASE / "results.json"
ECHARTS = Path("D:/Code/quant-platform/frontend/node_modules/echarts/dist/echarts.min.js")
HTML = BASE / "期货品种策略库.html"
MD = BASE / "策略库摘要.md"
XLSX = BASE / "期货品种策略明细.xlsx"

PASS = dict(ret=0.10, mdd=-0.20, win_rate=0.45, trades=5)


def classify(p: dict) -> tuple[str, list[str]]:
    s = p["strategies"][0] if p["strategies"] else None
    if not s or not s.get("oos"):
        return "未回测", []
    o = s["oos"]
    checks = []
    ok = True
    for key, label in [
        ("ret", "收益≥10%"),
        ("mdd", "回撤≤20%"),
        ("win_rate", "胜率≥45%"),
        ("trades", "交易≥5次"),
    ]:
        v = o[key]
        good = v >= PASS[key] if key != "mdd" else v >= PASS[key]
        checks.append((label, good))
        ok = ok and good
    if ok:
        return "达标", checks
    if o["ret"] >= 0.10 and o["mdd"] >= -0.30:
        return "接近", checks
    if o["ret"] >= 0 and o["mdd"] >= -0.30:
        return "观察", checks
    return "不达标", checks


def load() -> tuple[dict, pd.DataFrame]:
    data = json.loads(RES.read_text(encoding="utf-8"))
    macro = pd.read_csv(BASE / "macro.csv")
    macro = macro.dropna(subset=["pmi", "cpi_yoy", "ppi_yoy", "m2_yoy"]).iloc[-1].to_dict()
    rows = []
    for p in data["products"]:
        status, _ = classify(p)
        p["status"] = status
        for si, s in enumerate(p["strategies"]):
            rows.append({
                "品种": p["name"], "代码": p["code"], "板块": p["family"], "交易所": p["exch"],
                "合约": p["contract"], "最新价": p["price"], "每手保证金": p["margin"],
                "所需本金": p["capital"], "1万可执行": "是" if p["affordable"] else "否",
                "策略类型": s["kind"], "策略": s["template_cn"], "宏观过滤": s["filter_cn"],
                "参数": json.dumps(s["params"], ensure_ascii=False), "规则": s["rules"],
                "样本内收益": None if s["is"] is None else round(s["is"]["ret"], 4),
                "样本内回撤": None if s["is"] is None else round(s["is"]["mdd"], 4),
                "样本内胜率": None if s["is"] is None else round(s["is"]["win_rate"], 4),
                "样本外收益": None if s["oos"] is None else round(s["oos"]["ret"], 4),
                "样本外回撤": None if s["oos"] is None else round(s["oos"]["mdd"], 4),
                "样本外胜率": None if s["oos"] is None else round(s["oos"]["win_rate"], 4),
                "样本外交数": None if s["oos"] is None else s["oos"]["trades"],
                "当前信号": p.get("last_signal", "—"), "达标状态": status,
                "是否主策略": "是" if si == 0 else "否",
            })
    return _clean(data), pd.DataFrame(rows), macro


def _clean(obj):
    """把 inf/nan 转成 None，保证内嵌 JSON 合法。"""
    import math

    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_clean(v) for v in obj]
    return obj


def build_html(data: dict, macro: dict) -> None:
    products = data["products"]
    stats = {
        "total": len(products),
        "tradable": sum(1 for p in products if p["affordable"]),
        "backtested": sum(1 for p in products if p["strategies"] and p["strategies"][0].get("oos")),
        "pass": sum(1 for p in products if p["status"] == "达标"),
        "near": sum(1 for p in products if p["status"] == "接近"),
        "watch": sum(1 for p in products if p["status"] == "观察"),
    }
    payload = {
        "macro": {
            "pmi": macro.get("pmi"), "cpi": macro.get("cpi_yoy"),
            "ppi": macro.get("ppi_yoy"), "m2": macro.get("m2_yoy"),
            "date": str(macro.get("date"))[:7],
        },
        "stats": stats,
        "products": products,
    }
    data_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    tpl = TPL.replace("__DATA__", data_json).replace("__ECHARTS__", ECHARTS.read_text(encoding="utf-8"))
    HTML.write_text(tpl, encoding="utf-8")
    print("html:", HTML, f"{HTML.stat().st_size/1048576:.2f} MB")


def build_md(data: dict, df: pd.DataFrame, stats: dict, macro: dict) -> None:
    lines = [
        "# 期货品种策略库（1 万元本金 · 1 手/品种 · 无额外杠杆）",
        "",
        f"> 回测区间：各品种主力连续日线（最多 1600 根，约 2020-2026）｜ 样本内前 70% 选参，样本外后 30% 检验",
        f"> 宏观环境：PMI {macro.get('pmi')}（{str(macro.get('date'))[:7]}）、PPI 同比 {macro.get('ppi_yoy')}%、"
        f"CPI 同比 {macro.get('cpi_yoy')}%、M2 同比 {macro.get('m2_yoy')}%",
        "",
        "## 一、总体情况",
        "",
        f"- 覆盖品种：**{stats['total']}** 个；1 万元本金可执行（保证金 ≤ 1 万）：**{stats['tradable']}** 个",
        f"- 回测通过并被纳入策略库：**{stats['backtested']}** 个",
        f"- 同时满足「样本外收益 ≥10%、最大回撤 ≤20%、胜率 ≥45%、交易 ≥5 次」：**{stats['pass']}** 个"
        f"（其中 1 万元本金可执行 **{stats.get('tradable_pass', 0)}** 个）",
        f"- 接近达标（收益 ≥10%、回撤 ≤30%）：**{stats['near']}** 个（1 万可执行 {stats.get('tradable_near', 0)} 个）；观察：**{stats['watch']}** 个",
        "",
        "## 二、达标与接近达标的品种",
        "",
        "| 品种 | 代码 | 策略 | 样本外收益 | 样本外回撤 | 胜率 | 交易 | 状态 |",
        "|---|---|---|---:|---:|---:|---:|---|",
    ]
    for p in sorted(data["products"], key=lambda x: -(x["strategies"][0]["oos"]["ret"] if x["strategies"] and x["strategies"][0].get("oos") else -9)):
        if p["status"] not in ("达标", "接近"):
            continue
        s = p["strategies"][0]
        o = s["oos"]
        lines.append(
            f"| {p['name']} | {p['code']} | {s['template_cn']}（{s['filter_cn']}） | {o['ret']*100:+.1f}% | "
            f"{o['mdd']*100:.1f}% | {o['win_rate']*100:.0f}% | {o['trades']} | {p['status']} |"
        )
    lines += [
        "",
        "## 三、全部品种一览（主策略）",
        "",
        "| 品种 | 代码 | 板块 | 每手保证金 | 1万可执行 | 策略 | 样本外收益 | 样本外回撤 | 胜率 | 状态 |",
        "|---|---|---|---:|---|---|---:|---:|---:|---|",
    ]
    for p in data["products"]:
        s = p["strategies"][0] if p["strategies"] else None
        if s and s.get("oos"):
            o = s["oos"]
            lines.append(
                f"| {p['name']} | {p['code']} | {p['family']} | {p['margin']:.0f} | {'是' if p['affordable'] else '否'} | "
                f"{s['template_cn']} | {o['ret']*100:+.1f}% | {o['mdd']*100:.1f}% | {o['win_rate']*100:.0f}% | {p['status']} |"
            )
        else:
            lines.append(
                f"| {p['name']} | {p['code']} | {p['family']} | {p['margin']:.0f} | {'是' if p['affordable'] else '否'} | "
                f"{s['template_cn'] if s else '—'} | — | — | — | {p['status']} |"
            )
    lines += [
        "",
        "## 四、各品种策略规则（主策略）",
        "",
        "| 品种 | 策略 | 规则 |",
        "|---|---|---|",
    ]
    for p in data["products"]:
        s = p["strategies"][0]
        lines.append(f"| {p['name']}({p['code']}) | {s['template_cn']}（{s['filter_cn']}） | {s['rules']} |")
    lines += [
        "",
        "## 五、方法与风险提示",
        "",
        "1. **交易假设**：每品种最多 1 手，信号收盘生成、次日开盘成交（含 0.5 跳滑点），手续费按“费率×价格×乘数 + 固定费用/手”双边收取；保证金不足时不加仓、不融资。",
        "2. **不增加杠杆**的含义：仅使用交易所标准保证金，不使用配资/融资、不扩大手数；但期货保证金制度本身会带来名义价值/本金 2~5 倍的杠杆，这是回撤偏大的根源。",
        "3. **防过拟合**：参数只在样本内（前 70%）按“收益回撤比 + 胜率 - 回撤”综合评分选择，样本外（后 30%）仅用于检验，不参与调参。",
        "4. **宏观过滤**：PMI（50 分水岭）、PPI/CPI/M2 同比按月度数据滞后一个月映射到交易日，避免未来函数；是否启用由样本内评分决定。",
        "5. **库存/仓单**：使用东财期货库存（近似仓单）最新值与 20 日变化、近 3 月分位，作为当前状态参考（未参与历史回测），用于辅助确认方向。",
        "6. **风险**：单品种、单策略、样本外交易次数少（多数 5~10 次），统计显著性有限；实盘需叠加账户级风控（如回撤 20% 停机、单笔止损）。",
        "",
        "> 本报告仅为量化研究与策略逻辑展示，不构成投资建议。",
    ]
    MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("md:", MD)


def build_xlsx(df: pd.DataFrame) -> None:
    with pd.ExcelWriter(XLSX, engine="openpyxl") as writer:
        df.to_excel(writer, sheet_name="策略明细", index=False)
        piv = df[df["是否主策略"] == "是"].copy()
        piv.to_excel(writer, sheet_name="主策略", index=False)
        wb = writer.book
        head_fill = PatternFill("solid", fgColor="1F4E79")
        head_font = Font(color="FFFFFF", bold=True, size=10)
        thin = Side(style="thin", color="BFBFBF")
        border = Border(left=thin, right=thin, top=thin, bottom=thin)
        pct_cols = {"样本内收益", "样本内回撤", "样本内胜率", "样本外收益", "样本外回撤", "样本外胜率"}
        for name in wb.sheetnames:
            ws = wb[name]
            ws.freeze_panes = "A2"
            for c in ws[1]:
                c.fill = head_fill
                c.font = head_font
                c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
                c.border = border
            widths = {"策略明细": [10, 7, 8, 7, 9, 9, 10, 10, 8, 7, 14, 12, 22, 10, 10, 10, 10, 10, 10, 9, 7, 8],
                      "主策略": [10, 7, 8, 7, 9, 9, 10, 10, 8, 7, 14, 12, 22, 10, 10, 10, 10, 10, 10, 9, 7, 8]}
            for i, w in enumerate(widths.get(name, []), start=1):
                ws.column_dimensions[get_column_letter(i)].width = w
            for row in ws.iter_rows(min_row=1, max_row=ws.max_row):
                for c in row:
                    head = ws.cell(1, c.column).value
                    c.border = border
                    c.alignment = Alignment(horizontal="center", vertical="center")
                    if head in pct_cols and isinstance(c.value, (int, float)):
                        c.number_format = "+0.0%;-0.0%;0.0%"
    print("xlsx:", XLSX)


TPL = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>期货品种策略库</title>
<style>
  *{box-sizing:border-box}
  html,body{height:100%}
  body{margin:0;background:#0b0f14;color:#e6edf3;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif;overflow:hidden}
  #app{display:flex;height:100vh;overflow:hidden}
  aside{width:330px;min-width:330px;background:#121820;border-right:1px solid #26303b;display:flex;flex-direction:column}
  .brand{padding:14px 16px 2px;font-size:15px;font-weight:700}
  .brand span{color:#58a6ff}
  .sub{padding:0 16px 8px;color:#8b949e;font-size:11px;line-height:1.55}
  .search{margin:0 12px 8px;padding:7px 10px;background:#0b0f14;border:1px solid #26303b;border-radius:6px;color:#e6edf3;font-size:12px;outline:none}
  .search:focus{border-color:#58a6ff}
  .chips{display:flex;flex-wrap:wrap;gap:6px;padding:0 12px 8px}
  .chip{font-size:11px;padding:3px 8px;border:1px solid #26303b;border-radius:10px;color:#8b949e;cursor:pointer;user-select:none;white-space:nowrap}
  .chip.on{background:rgba(31,111,235,.25);border-color:#58a6ff;color:#58a6ff}
  #list{flex:1;overflow-y:auto;padding:0 8px 12px}
  #list::-webkit-scrollbar{width:8px}#list::-webkit-scrollbar-thumb{background:#26303b;border-radius:4px}
  .item{display:grid;grid-template-columns:1fr 66px 58px;gap:6px;align-items:center;padding:7px 8px;border-radius:6px;cursor:pointer;font-size:12px;border-left:2px solid transparent}
  .item:hover{background:#161e27}
  .item.active{background:rgba(31,111,235,.14);border-left-color:#58a6ff}
  .item .nm{display:flex;gap:5px;align-items:baseline;min-width:0}
  .item .nm b{white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .item .code{color:#6e7681;font-size:10px}
  .item .rt{text-align:right;font-variant-numeric:tabular-nums}
  .item .st{text-align:center;font-size:10px;padding:1px 0;border-radius:3px}
  .up{color:#ef5350}.down{color:#26a69a}.flat{color:#8b949e}
  .b-pass{background:rgba(63,185,80,.18);color:#3fb950}.b-near{background:rgba(210,153,34,.18);color:#d29922}
  .b-watch{background:rgba(88,166,255,.15);color:#58a6ff}.b-no{background:rgba(139,148,158,.14);color:#8b949e}
  main{flex:1;display:flex;flex-direction:column;padding:12px 18px 4px;min-width:0;overflow:hidden;height:100%}
  #top{display:flex;flex-wrap:wrap;gap:10px 22px;align-items:flex-end;margin-bottom:6px}
  .h-title{font-size:18px;font-weight:700}
  .h-title span{font-size:12px;color:#8b949e;font-weight:400;margin-left:8px}
  .badge{font-size:11px;padding:2px 8px;border-radius:10px;vertical-align:middle;margin-left:6px}
  .h-sub{font-size:12px;color:#8b949e;margin-top:3px}
  .kpis{display:flex;gap:22px;margin-left:auto}
  .kpi{font-size:10px;color:#8b949e;text-align:right}
  .kpi b{display:block;font-size:16px;color:#e6edf3;margin-top:2px;font-variant-numeric:tabular-nums}
  .toolbar{display:flex;flex-wrap:wrap;gap:14px;align-items:center;padding:7px 0;border-top:1px solid #1b232d;border-bottom:1px solid #1b232d;margin-bottom:8px;font-size:12px;color:#8b949e}
  .seg{display:flex;border:1px solid #26303b;border-radius:6px;overflow:hidden}
  .seg button{background:transparent;border:0;color:#8b949e;padding:4px 10px;cursor:pointer;font-size:12px}
  .seg button.on{background:rgba(31,111,235,.25);color:#58a6ff}
  #body{flex:1;overflow-y:auto;min-height:0;padding-bottom:8px}
  #body::-webkit-scrollbar{width:9px}#body::-webkit-scrollbar-thumb{background:#26303b;border-radius:4px}
  .cards{display:grid;grid-template-columns:repeat(auto-fit,minmax(420px,1fr));gap:12px}
  .card{background:#121820;border:1px solid #26303b;border-radius:8px;padding:12px 14px;cursor:pointer}
  .card.sel{border-color:#58a6ff;box-shadow:0 0 0 1px rgba(88,166,255,.35)}
  .ct{font-size:13px;font-weight:600;display:flex;align-items:center;gap:8px}
  .tag{font-size:10px;color:#8b949e;border:1px solid #26303b;border-radius:8px;padding:1px 6px;font-weight:400}
  .sig{font-size:11px;margin:6px 0 4px;color:#8b949e}
  .rules{font-size:12px;line-height:1.65;color:#c9d1d9;min-height:66px}
  .mgrid{display:grid;grid-template-columns:repeat(3,1fr);gap:6px;margin-top:8px}
  .m{background:#0e141b;border-radius:5px;padding:5px 7px}
  .m span{display:block;font-size:9.5px;color:#6e7681}
  .m b{font-size:13px;font-variant-numeric:tabular-nums}
  .chartbox{background:#121820;border:1px solid #26303b;border-radius:8px;padding:10px 12px;margin-top:12px}
  .chartbox .hd{font-size:12px;color:#8b949e;display:flex;justify-content:space-between;align-items:center}
  #chart{height:300px;margin-top:4px}
  .info{display:grid;grid-template-columns:1.4fr 1fr;gap:12px;margin-top:12px}
  .panel{background:#121820;border:1px solid #26303b;border-radius:8px;padding:10px 14px}
  .panel h4{margin:0 0 8px;font-size:12px;color:#8b949e;font-weight:600}
  .inv{font-size:12px;line-height:1.7;color:#c9d1d9}
  .inv b{font-variant-numeric:tabular-nums}
  .foot{color:#6e7681;font-size:10px;padding:6px 0 2px;line-height:1.5;flex:none}
  .checks{display:flex;gap:8px;flex-wrap:wrap;margin:6px 0 2px}
  .chk{font-size:10.5px;color:#8b949e;border:1px solid #26303b;border-radius:10px;padding:2px 8px}
  .chk.ok{color:#3fb950;border-color:rgba(63,185,80,.45)}
  .chk.no{color:#f85149;border-color:rgba(248,81,73,.35)}
  @media (max-width:1000px){.cards{grid-template-columns:1fr}.info{grid-template-columns:1fr}}
</style>
</head>
<body>
<div id="app">
  <aside>
    <div class="brand">期货品种 · <span>策略库</span></div>
    <div class="sub" id="sumbox"></div>
    <input id="search" class="search" placeholder="搜索：品种 / 代码 / 合约">
    <div class="chips" id="chips"></div>
    <div id="list"></div>
  </aside>
  <main>
    <div id="top"></div>
    <div class="toolbar">
      <span>1 手/品种 · 本金 1 万起（不足按保证金 1.5 倍测算） · 交易所标准保证金 · 含手续费与滑点</span>
      <span id="mdat" style="margin-left:auto"></span>
    </div>
    <div id="body"></div>
    <div class="foot" id="foot"></div>
  </main>
</div>
<script>__ECHARTS__</script>
<script>window.DATA=__DATA__;</script>
<script>
(function(){
  var D=window.DATA, P=D.products, S=D.stats, M=D.macro;
  var UP='#ef5350', DOWN='#26a69a', BLUE='#58a6ff', DIM='#8b949e', GRID='#1b232d';
  var byId={}; P.forEach(function(p){byId[p.id||p.code]=p;});
  var ids=P.map(function(p){return p.code;});
  var state={id:(P.filter(function(p){return p.status==='达标';})[0]||P[0]).code, filter:'all', strat:0};
  var $=function(s){return document.querySelector(s);};
  var chart=null;

  function num(v,d){if(v==null||isNaN(v))return '—';return Number(v).toLocaleString('zh-CN',{minimumFractionDigits:d||0,maximumFractionDigits:d||0});}
  function pct(v){if(v==null||isNaN(v))return '—';return (v>0?'+':'')+(v*100).toFixed(1)+'%';}
  function cls(v){return v>0?'up':(v<0?'down':'flat');}
  function badge(st){return '<span class="badge b-'+({ '达标':'pass','接近':'near','观察':'watch'}[st]||'no')+'">'+st+'</span>';}

  $('#sumbox').innerHTML='覆盖 '+S.total+' 个品种 · 1万可执行 '+S.tradable+' 个<br>回测 '+S.backtested+' 个 · 达标 <b style="color:#3fb950">'+S.pass+'</b> 个 · 接近 '+S.near+' 个';
  $('#mdat').textContent='宏观：PMI '+M.pmi+' · PPI '+M.ppi+'% · CPI '+M.cpi+'% · M2 '+M.m2+'%（'+M.date+'）';
  $('#foot').textContent='方法：主力连续日线、收盘信号次日开盘成交、双边手续费+0.5跳滑点、1手/品种；参数仅用样本内（前70%）选择，样本外（后30%）检验。目标：样本外收益≥10%、回撤≤20%、胜率≥45%、交易≥5次。仅为研究展示，不构成投资建议。';

  var FILTERS=[['all','全部'],['tradable','1万可执行'],['pass','达标'],['near','接近'],['no','未达标']];
  $('#chips').innerHTML=FILTERS.map(function(f){return '<span class="chip'+(f[0]==='all'?' on':'')+'" data-f="'+f[0]+'">'+f[1]+'</span>';}).join('');
  $('#chips').addEventListener('click',function(e){var t=e.target.closest('.chip');if(!t)return;state.filter=t.dataset.f;
    Array.prototype.forEach.call(this.children,function(c){c.classList.toggle('on',c===t);});renderList();});

  function inFilter(p){
    if(state.filter==='tradable')return p.affordable;
    if(state.filter==='pass')return p.status==='达标';
    if(state.filter==='near')return p.status==='接近';
    if(state.filter==='no')return !(p.status==='达标'||p.status==='接近');
    return true;
  }
  function oos(p){return p.strategies&&p.strategies[0]&&p.strategies[0].oos?p.strategies[0].oos:null;}
  function renderList(){
    var q=$('#search').value.trim().toLowerCase();
    var rank={'达标':0,'接近':1,'观察':2,'不达标':3,'未回测':4};
    var rows=P.filter(function(p){if(!inFilter(p))return false;if(!q)return true;
      return (p.name+'|'+p.code+'|'+p.contract+'|'+p.exch).toLowerCase().indexOf(q)>=0;});
    rows.sort(function(a,b){var ra=rank[a.status], rb=rank[b.status];
      if(ra===undefined)ra=9; if(rb===undefined)rb=9;
      if(ra!==rb)return ra-rb;
      var oa=oos(a), ob=oos(b);
      return (ob?ob.ret:-9)-(oa?oa.ret:-9);});
    $('#list').innerHTML=rows.map(function(p){
      var o=oos(p);
      var stmap={'达标':'pass','接近':'near','观察':'watch','不达标':'no','未回测':'no'};
      return '<div class="item'+(p.code===state.id?' active':'')+'" data-id="'+p.code+'">'+
        '<div class="nm"><b>'+p.name+'</b><span class="code">'+p.code+'</span></div>'+
        '<div class="rt '+(o?cls(o.ret):'flat')+'">'+(o?pct(o.ret):'—')+'</div>'+
        '<div class="st b-'+(stmap[p.status]||'no')+'">'+p.status+'</div></div>';
    }).join('');
  }
  $('#list').addEventListener('click',function(e){var t=e.target.closest('.item');if(!t)return;
    state.id=t.dataset.id;state.strat=0;renderList();renderDetail();});
  $('#search').addEventListener('input',renderList);

  function renderTop(p){
    var notional=p.price*p.mult;
    var lev=notional/Math.max(p.capital,1);
    var checks=(p.strategies&&p.strategies[0]&&p.strategies[0].oos)?p.strategies[0].oos:null;
    var chk='';
    if(checks){
      var items=[['收益≥10%',checks.ret>=0.10],['回撤≤20%',checks.mdd>=-0.20],['胜率≥45%',checks.win_rate>=0.45],['交易≥5次',checks.trades>=5]];
      chk='<div class="checks">'+items.map(function(x){return '<span class="chk '+(x[1]?'ok':'no')+'">'+(x[1]?'✓ ':'✗ ')+x[0]+'</span>';}).join('')+'</div>';
    }
    $('#top').innerHTML='<div><div class="h-title">'+p.name+' <span>'+p.code+' · '+p.exch+' · '+p.contract+'</span>'+badge(p.status)+'</div>'+
      '<div class="h-sub">最新价 '+num(p.price,num(p.price<10?3:2))+' · 每手保证金 <b>'+num(p.margin)+'</b> 元 · '+
      (p.affordable?'<span class="up">1万本金可执行</span>':'<span class="down">1万不可执行，需约 '+num(p.capital)+' 元</span>')+
      ' · 名义价值/本金 '+(lev).toFixed(1)+'x</div>'+chk+'</div>'+
      '<div class="kpis">'+
        kpi('样本外收益',checks?pct(checks.ret):'—',checks?cls(checks.ret):'flat')+
        kpi('样本外回撤',checks?(checks.mdd*100).toFixed(1)+'%':'—','down')+
        kpi('样本外胜率',checks?(checks.win_rate*100).toFixed(0)+'%':'—','')+
        kpi('交易次数',checks?checks.trades:'—','')+
      '</div>';
  }
  function kpi(k,v,c){return '<div class="kpi">'+k+'<b class="'+c+'">'+v+'</b></div>';}

  function renderDetail(){
    var p=byId[state.id];
    renderTop(p);
    if(!p.strategies||!p.strategies.length){$('#body').innerHTML='<div class="panel">该品种暂无策略数据</div>';return;}
    var cards=p.strategies.map(function(s,i){
      function om(k){return s.oos?s.oos[k]:null;}
      function im(k){return s.is?s.is[k]:null;}
      var warn=(s.is&&s.oos&&s.is.ret>0.5&&s.oos.ret<0.05)?'<span class="tag" style="color:#f85149;border-color:rgba(248,81,73,.5)">警惕过拟合</span>':'';
      return '<div class="card'+(i===state.strat?' sel':'')+'" data-i="'+i+'">'+
        '<div class="ct">'+s.kind+'策略 · '+s.template_cn+'<span class="tag">'+s.filter_cn+'</span>'+warn+'</div>'+
        '<div class="sig">当前信号：<b>'+p.last_signal+'</b>'+(s.note?' · '+s.note:'')+'</div>'+
        '<div class="rules">'+s.rules+'</div>'+
        '<div class="mgrid">'+
          m('样本外收益',om('ret')==null?'—':pct(om('ret')),om('ret')==null?'':cls(om('ret')))+
          m('样本外回撤',om('mdd')==null?'—':(om('mdd')*100).toFixed(1)+'%','down')+
          m('样本外胜率',om('win_rate')==null?'—':(om('win_rate')*100).toFixed(0)+'%','')+
          m('样本外交易',om('trades')==null?'—':om('trades'),'')+
          m('样本内收益',im('ret')==null?'—':pct(im('ret')),im('ret')==null?'':cls(im('ret')))+
          m('样本内回撤',im('mdd')==null?'—':(im('mdd')*100).toFixed(1)+'%','down')+
        '</div></div>';
    }).join('');
    var inv=p.inventory;
    var invHtml='<h4>库存 / 仓单状态（当前）</h4>';
    if(!inv || inv.inventory<=0){invHtml+='<div class="inv">该品种暂无有效库存/仓单数据（金融期货或新品种）。</div>';}
    else{
      var chg=inv.chg20, q=inv.pct3m;
      var read='中性';
      if(chg!=null){
        if(chg<=-0.03&&q<=0.4)read='去库且库存偏低 → 偏多辅助';
        else if(chg>=0.03&&q>=0.6)read='累库且库存偏高 → 偏空辅助';
        else if(chg<=-0.03)read='库存去化 → 中性偏多';
        else if(chg>=0.03)read='库存累积 → 中性偏空';
      }
      invHtml+='<div class="inv">库存 <b>'+num(inv.inventory)+'</b> ｜ 20日变化 <b class="'+(chg==null?'':cls(-chg))+'">'+(chg==null?'—':(chg*100).toFixed(1)+'%')+'</b> ｜ 近3月分位 <b>'+(q*100).toFixed(0)+'%</b><br>'+
        '读数：<b style="color:#58a6ff">'+read+'</b>（数据 '+inv.date+'）</div>';
    }
    $('#body').innerHTML='<div class="cards">'+cards+'</div>'+
      '<div class="chartbox"><div class="hd"><span>权益曲线（灰=样本内 / 蓝=样本外）</span><span id="chartTip"></span></div><div id="chart" style="height:300px"></div></div>'+
      '<div class="info"><div class="panel">'+invHtml+'</div>'+
      '<div class="panel"><h4>执行与风控</h4><div class="inv">• 1 手/品种，保证金不足不开仓、不补杠杆<br>• 入场后按 '+p.strategies[state.strat].stop_atr+'×ATR(14) 移动止损<br>• 账户回撤 20% 建议停机复核<br>• 手续费按“费率×价格×乘数+固定费用”双边计</div></div></div>';
    if(chart){chart.dispose();}
    chart=echarts.init(document.getElementById('chart'));
    renderChart(p, p.strategies[state.strat]);
    Array.prototype.forEach.call(document.querySelectorAll('.card'),function(c){
      c.addEventListener('click',function(){state.strat=+c.dataset.i;renderDetail();});
    });
  }
  function m(k,v,c){return '<div class="m"><span>'+k+'</span><b class="'+(c||'')+'">'+v+'</b></div>';}

  function renderChart(p,s){
    if(!s.curve||!s.curve.length){chart.clear();chart.setOption({title:{text:'暂无回测曲线',left:'center',top:'middle',textStyle:{color:DIM,fontSize:13}}});return;}
    var dates=s.curve.map(function(x){return x[0];}), eq=s.curve.map(function(x){return x[1];});
    var split=s.oos_start;
    var isData=[],oosData=[];
    for(var i=0;i<dates.length;i++){
      if(split && dates[i]<=split){isData.push([dates[i],eq[i]]);oosData.push([dates[i],null]);}
      else{isData.push([dates[i],null]);oosData.push([dates[i],eq[i]]);}
    }
    chart.setOption({
      backgroundColor:'transparent',animation:false,
      grid:{left:62,right:20,top:16,bottom:28},
      tooltip:{trigger:'axis',backgroundColor:'rgba(18,24,32,.96)',borderColor:'#26303b',textStyle:{color:'#e6edf3',fontSize:12},
        formatter:function(ps){var i=ps[0].dataIndex;var v=eq[i];var base=eq[0];var r=v/base-1;
          return '<div style="font-size:12px;color:#8b949e">'+dates[i]+'</div>权益 <b>'+num(v,0)+'</b> 元<br>累计 <b class="'+cls(r)+'" style="color:'+(r>=0?UP:DOWN)+'">'+pct(r)+'</b>';}},
      xAxis:{type:'category',data:dates,axisLine:{lineStyle:{color:'#26303b'}},axisLabel:{color:DIM,fontSize:10},axisTick:{show:false}},
      yAxis:{type:'value',scale:true,axisLine:{show:false},axisTick:{show:false},axisLabel:{color:DIM,fontSize:10},splitLine:{lineStyle:{color:GRID}}},
      series:[
        {name:'样本内',type:'line',data:isData,showSymbol:false,lineStyle:{width:1.6,color:'#8b949e'},itemStyle:{color:'#8b949e'}},
        {name:'样本外',type:'line',data:oosData,showSymbol:false,lineStyle:{width:1.8,color:BLUE},itemStyle:{color:BLUE},
         markLine:split?{silent:true,symbol:'none',label:{show:false},lineStyle:{color:'#d29922',type:'dashed'},data:[{xAxis:split}]}:undefined}
      ]
    },true);
    if(split){/* markLine 已在样本外系列 */}
  }

  window.addEventListener('resize',function(){if(chart)chart.resize();});
  renderList();renderDetail();
})();
</script>
</body>
</html>
'''


def main() -> None:
    data, df, macro = load()
    stats = {
        "total": len(data["products"]),
        "tradable": sum(1 for p in data["products"] if p["affordable"]),
        "backtested": sum(1 for p in data["products"] if p["strategies"] and p["strategies"][0].get("oos")),
        "pass": sum(1 for p in data["products"] if p["status"] == "达标"),
        "near": sum(1 for p in data["products"] if p["status"] == "接近"),
        "watch": sum(1 for p in data["products"] if p["status"] == "观察"),
        "tradable_pass": sum(1 for p in data["products"] if p["status"] == "达标" and p["affordable"]),
        "tradable_near": sum(1 for p in data["products"] if p["status"] == "接近" and p["affordable"]),
    }
    print(stats)
    build_html(data, macro)
    build_md(data, df, stats, macro)
    build_xlsx(df)


if __name__ == "__main__":
    main()
