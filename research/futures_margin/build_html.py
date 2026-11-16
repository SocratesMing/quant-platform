"""生成可交互的 HTML 看板：左侧品种列表（含保证金/涨跌幅），右侧 ECharts K 线 + 常用指标。

输入:
  research/futures_margin/fees.csv         保证金/乘数/持仓
  research/futures_margin/changes.csv      当日/5/20/60 日涨跌幅
  research/futures_margin/hist_cont/*.csv  主力连续日线
输出:
  research/futures_margin/期货保证金K线看板.html（单文件，内联 ECharts 与数据）
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pandas as pd

BASE = Path(__file__).resolve().parent
ECHARTS = Path("D:/Code/quant-platform/frontend/node_modules/echarts/dist/echarts.min.js")
OUT = BASE / "期货保证金K线看板.html"
BARS = 480

from build_report import ALIAS, EXCH  # noqa: E402  复用名称映射

TPL = r'''<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>期货保证金 · K线看板</title>
<style>
  *{box-sizing:border-box}
  html,body{height:100%}
  body{margin:0;background:#0d1117;color:#e6edf3;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif;overflow:hidden}
  #app{display:flex;height:100vh;overflow:hidden}
  aside{width:318px;min-width:318px;background:#161b22;border-right:1px solid #30363d;display:flex;flex-direction:column}
  .brand{padding:15px 16px 2px;font-size:15px;font-weight:700;letter-spacing:.3px}
  .brand span{color:#58a6ff}
  .sub{padding:0 16px 10px;color:#8b949e;font-size:11px;line-height:1.6}
  .search{margin:0 12px 8px;padding:7px 10px;background:#0d1117;border:1px solid #30363d;border-radius:6px;color:#e6edf3;font-size:12px;outline:none}
  .search:focus{border-color:#58a6ff}
  .chips{display:flex;flex-wrap:wrap;gap:6px;padding:0 12px 8px}
  .chip{font-size:11px;padding:3px 8px;border:1px solid #30363d;border-radius:10px;color:#8b949e;cursor:pointer;user-select:none;white-space:nowrap}
  .chip:hover{border-color:#58a6ff}
  .chip.on{background:rgba(31,111,235,.25);border-color:#58a6ff;color:#58a6ff}
  #list{flex:1;overflow-y:auto;padding:0 8px 12px}
  #list::-webkit-scrollbar{width:8px}
  #list::-webkit-scrollbar-thumb{background:#30363d;border-radius:4px}
  .item{display:grid;grid-template-columns:1fr 78px 62px;gap:6px;align-items:center;padding:7px 8px;border-radius:6px;cursor:pointer;font-size:12px}
  .item:hover{background:#1c2430}
  .item.active{background:rgba(31,111,235,.15);box-shadow:inset 2px 0 0 #58a6ff}
  .item .nm{display:flex;gap:6px;align-items:baseline;min-width:0}
  .item .nm b{font-weight:600;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
  .item .code{color:#6e7681;font-size:10px}
  .item .mg{text-align:right;font-variant-numeric:tabular-nums}
  .item .ch{text-align:right;font-variant-numeric:tabular-nums}
  .up{color:#ef5350}.down{color:#26a69a}.flat{color:#8b949e}
  main{flex:1;display:flex;flex-direction:column;padding:12px 16px 4px;min-width:0;overflow:hidden;height:100%}
  #head{display:flex;flex-wrap:wrap;gap:10px 24px;align-items:flex-end;margin-bottom:6px}
  .h-title{font-size:18px;font-weight:700}
  .h-title span{font-size:12px;color:#8b949e;font-weight:400;margin-left:8px}
  .h-price{font-size:22px;font-weight:700;font-variant-numeric:tabular-nums;line-height:1.2}
  .h-price small{font-size:12px;margin-left:6px;font-weight:500}
  .stats{display:flex;flex-wrap:wrap;gap:6px 20px;margin-left:auto;justify-content:flex-end}
  .stat{font-size:10px;color:#8b949e;white-space:nowrap}
  .stat b{display:block;color:#e6edf3;font-size:13px;font-weight:600;margin-top:2px;font-variant-numeric:tabular-nums}
  .toolbar{display:flex;flex-wrap:wrap;gap:16px;align-items:center;padding:7px 0;border-top:1px solid #21262d;border-bottom:1px solid #21262d;margin-bottom:4px;font-size:12px;color:#8b949e}
  .seg{display:flex;border:1px solid #30363d;border-radius:6px;overflow:hidden}
  .seg button{background:transparent;border:0;color:#8b949e;padding:4px 11px;cursor:pointer;font-size:12px}
  .seg button.on{background:rgba(31,111,235,.25);color:#58a6ff}
  label.cb{display:flex;gap:5px;align-items:center;cursor:pointer;user-select:none}
  label.cb input{accent-color:#58a6ff}
  select{background:#0d1117;color:#e6edf3;border:1px solid #30363d;border-radius:6px;padding:4px 8px;font-size:12px;outline:none}
  #chart{flex:1 1 auto;min-height:0;min-width:0}
  .foot{flex:none;color:#6e7681;font-size:10px;padding:3px 0 0;line-height:1.35}
  @media (max-width:900px){
    #app{flex-direction:column}
    aside{width:auto;min-width:0;height:40vh;border-right:0;border-bottom:1px solid #30363d}
    main{height:60vh}
    .stats{display:none}
  }
</style>
</head>
<body>
<div id="app">
  <aside>
    <div class="brand">期货保证金 · <span>K线看板</span></div>
    <div class="sub">2026-10-30 收盘 ｜ 主力合约 · 交易所保证金<br>共 <span id="cnt"></span> 个在交易品种，点击查看K线<br><span style="color:#6e7681">3 个月均价期货无连续行情，未展示</span></div>
    <input id="search" class="search" placeholder="搜索：品种名称 / 代码 / 合约">
    <div class="chips" id="chips"></div>
    <div id="list"></div>
  </aside>
  <main>
    <div id="head"></div>
    <div class="toolbar">
      <div class="seg" id="period">
        <button data-p="D" class="on">日线</button>
        <button data-p="W">周线</button>
        <button data-p="M">月线</button>
      </div>
      <label class="cb"><input type="checkbox" id="cbMA" checked> 均线 MA5/10/20/60</label>
      <label class="cb"><input type="checkbox" id="cbBOLL"> BOLL(20,2)</label>
      <label class="cb" style="gap:7px">副图
        <select id="subSel">
          <option value="MACD">MACD(12,26,9)</option>
          <option value="KDJ">KDJ(9,3,3)</option>
          <option value="RSI">RSI(6/12/24)</option>
        </select>
      </label>
      <span id="srcNote" style="margin-left:auto"></span>
    </div>
    <div id="chart"></div>
    <div class="foot">保证金为交易所标准（主力合约 × 最新价 × 乘数），期货公司实收通常再加 2~5 个百分点；K线为主力连续日线（未复权，换月处可能跳空），指标参数：MA5/10/20/60、BOLL(20,2)、MACD(12,26,9)、KDJ(9,3,3)、RSI(6/12/24)。</div>
  </main>
</div>

<script>__ECHARTS__</script>
<script>window.DATA = __DATA__;</script>
<script>
/* ---------------- 纯计算部分（可在 Node 中单测） ---------------- */
var Core = (function () {
  function MA(a, n) {
    var r = new Array(a.length).fill(null), s = 0;
    for (var i = 0; i < a.length; i++) {
      s += a[i];
      if (i >= n) s -= a[i - n];
      if (i >= n - 1) r[i] = s / n;
    }
    return r;
  }
  function EMA(a, n) {
    var k = 2 / (n + 1), r = [], prev = null;
    for (var i = 0; i < a.length; i++) {
      prev = prev === null ? a[i] : a[i] * k + prev * (1 - k);
      r.push(prev);
    }
    return r;
  }
  function MACD(c, fast, slow, sig) {
    fast = fast || 12; slow = slow || 26; sig = sig || 9;
    var e1 = EMA(c, fast), e2 = EMA(c, slow);
    var dif = c.map(function (_, i) { return e1[i] - e2[i]; });
    var dea = EMA(dif, sig);
    var hist = dif.map(function (d, i) { return 2 * (d - dea[i]); });
    return { dif: dif, dea: dea, hist: hist };
  }
  function KDJ(h, l, c, n, m1, m2) {
    n = n || 9; m1 = m1 || 3; m2 = m2 || 3;
    var K = [], D = [], J = [], k = 50, d = 50;
    for (var i = 0; i < c.length; i++) {
      var s = Math.max(0, i - n + 1), hh = -Infinity, ll = Infinity;
      for (var j = s; j <= i; j++) { hh = Math.max(hh, h[j]); ll = Math.min(ll, l[j]); }
      var rsv = hh === ll ? 0 : (c[i] - ll) / (hh - ll) * 100;
      k = (m1 - 1) / m1 * k + 1 / m1 * rsv;
      d = (m2 - 1) / m2 * d + 1 / m2 * k;
      K.push(k); D.push(d); J.push(3 * k - 2 * d);
    }
    return { K: K, D: D, J: J };
  }
  function RSI(c, n) {
    n = n || 14;
    var r = new Array(c.length).fill(null), ag = 0, al = 0;
    for (var i = 1; i < c.length; i++) {
      var ch = c[i] - c[i - 1], g = ch > 0 ? ch : 0, ls = ch < 0 ? -ch : 0;
      if (i <= n) {
        ag += g / n; al += ls / n;
        if (i === n) r[i] = 100 - 100 / (1 + ag / (al || 1e-9));
      } else {
        ag = (ag * (n - 1) + g) / n; al = (al * (n - 1) + ls) / n;
        r[i] = 100 - 100 / (1 + ag / (al || 1e-9));
      }
    }
    return r;
  }
  function BOLL(c, n, k) {
    n = n || 20; k = k || 2;
    var mid = MA(c, n), up = new Array(c.length).fill(null), low = new Array(c.length).fill(null);
    for (var i = 0; i < c.length; i++) {
      if (mid[i] === null) continue;
      var s = 0;
      for (var j = i - n + 1; j <= i; j++) s += Math.pow(c[j] - mid[i], 2);
      var sd = Math.sqrt(s / n);
      up[i] = mid[i] + k * sd; low[i] = mid[i] - k * sd;
    }
    return { mid: mid, up: up, low: low };
  }
  function weekKey(d) {
    var dt = new Date(d + 'T00:00:00Z');
    var day = (dt.getUTCDay() + 6) % 7;
    dt.setUTCDate(dt.getUTCDate() - day);
    return dt.toISOString().slice(0, 10);
  }
  function aggregate(p, period) {
    if (period === 'D') return { t: p.t.slice(), o: p.o.slice(), h: p.h.slice(), l: p.l.slice(), c: p.c.slice(), v: p.v.slice() };
    var out = { t: [], o: [], h: [], l: [], c: [], v: [] }, last = null;
    for (var i = 0; i < p.t.length; i++) {
      var key = period === 'W' ? weekKey(p.t[i]) : p.t[i].slice(0, 7);
      if (key !== last) {
        out.t.push(p.t[i]); out.o.push(p.o[i]); out.h.push(p.h[i]); out.l.push(p.l[i]); out.c.push(p.c[i]); out.v.push(p.v[i]);
        last = key;
      } else {
        var n = out.t.length - 1;
        out.t[n] = p.t[i];
        out.h[n] = Math.max(out.h[n], p.h[i]);
        out.l[n] = Math.min(out.l[n], p.l[i]);
        out.c[n] = p.c[i];
        out.v[n] += p.v[i];
      }
    }
    return out;
  }
  return { MA: MA, EMA: EMA, MACD: MACD, KDJ: KDJ, RSI: RSI, BOLL: BOLL, aggregate: aggregate };
})();
if (typeof module !== 'undefined') module.exports = Core;
</script>
<script>
/* ---------------- 图表与交互 ---------------- */
(function () {
  var D = window.DATA, P = D.products;
  var UP = '#ef5350', DOWN = '#26a69a', DIM = '#8b949e', GRID = '#21262d', AXIS = '#30363d';
  var MA_COLOR = { 5: '#f6c85f', 10: '#6cc4a1', 20: '#c792ea', 60: '#79b8ff' };
  var byId = {}, ids = [];
  P.forEach(function (p) { byId[p.id] = p; ids.push(p.id); });
  var state = { id: ids[0], period: 'D', ma: true, boll: false, sub: 'MACD' };
  var cur = null;

  var $ = function (s) { return document.querySelector(s); };
  var chart = echarts.init($('#chart'));
  var listEl = $('#list'), headEl = $('#head'), cntEl = $('#cnt');
  cntEl.textContent = P.length;

  function fmt(v, d) {
    if (v === null || v === undefined || isNaN(v)) return '—';
    d = d === undefined ? 2 : d;
    return Number(v).toLocaleString('zh-CN', { minimumFractionDigits: d, maximumFractionDigits: d });
  }
  function pct(v) {
    if (v === null || v === undefined || isNaN(v)) return '—';
    return (v > 0 ? '+' : '') + (v * 100).toFixed(2) + '%';
  }
  function cls(v) { return v > 0 ? 'up' : (v < 0 ? 'down' : 'flat'); }
  function vol(v) {
    if (v === null || v === undefined || isNaN(v)) return '—';
    if (v >= 1e8) return (v / 1e8).toFixed(2) + '亿手';
    if (v >= 1e4) return (v / 1e4).toFixed(1) + '万手';
    return fmt(v, 0) + '手';
  }

  /* ---------- 侧边栏 ---------- */
  var FILTERS = [
    ['all', '全部'], ['lt4k', '<4000'], ['4k8k', '4000~8000'],
    ['8k12k', '8000~1.2万'], ['12k20k', '1.2万~2万'], ['gt20k', '≥2万']
  ];
  var filter = 'all';
  var chipsEl = $('#chips');
  chipsEl.innerHTML = FILTERS.map(function (f) {
    return '<span class="chip' + (f[0] === 'all' ? ' on' : '') + '" data-f="' + f[0] + '">' + f[1] + '</span>';
  }).join('');
  chipsEl.addEventListener('click', function (e) {
    var t = e.target.closest('.chip');
    if (!t) return;
    filter = t.dataset.f;
    Array.prototype.forEach.call(chipsEl.children, function (c) { c.classList.toggle('on', c === t); });
    renderList();
  });
  function inFilter(p) {
    var m = p.margin;
    switch (filter) {
      case 'lt4k': return m < 4000;
      case '4k8k': return m >= 4000 && m < 8000;
      case '8k12k': return m >= 8000 && m < 12000;
      case '12k20k': return m >= 12000 && m < 20000;
      case 'gt20k': return m >= 20000;
      default: return true;
    }
  }
  function renderList() {
    var q = $('#search').value.trim().toLowerCase();
    var rows = P.filter(function (p) {
      if (!inFilter(p)) return false;
      if (!q) return true;
      return (p.name + '|' + p.id + '|' + p.contract + '|' + p.exch).toLowerCase().indexOf(q) >= 0;
    });
    listEl.innerHTML = rows.map(function (p) {
      return '<div class="item' + (p.id === state.id ? ' active' : '') + '" data-id="' + p.id + '">' +
        '<div class="nm"><b>' + p.name + '</b><span class="code">' + p.id + '</span></div>' +
        '<div class="mg">' + fmt(p.margin, 0) + '</div>' +
        '<div class="ch ' + cls(p.chg1) + '">' + pct(p.chg1) + '</div></div>';
    }).join('');
  }
  listEl.addEventListener('click', function (e) {
    var t = e.target.closest('.item');
    if (!t) return;
    state.id = t.dataset.id;
    renderList(); renderHead(); renderChart();
  });
  $('#search').addEventListener('input', renderList);

  /* ---------- 头部 ---------- */
  function renderHead() {
    var p = byId[state.id];
    var chgCls = cls(p.chg1);
    headEl.innerHTML =
      '<div class="h-title">' + p.name + ' <span>' + p.id + ' · ' + p.exch + ' · ' + p.contract + ' 主力合约</span></div>' +
      '<div class="h-price ' + chgCls + '">' + fmt(p.price, p.price >= 1000 ? 0 : 2) +
      '<small class="' + chgCls + '">' + pct(p.chg1) + '</small></div>' +
      '<div class="stats">' +
      stat('每手保证金', fmt(p.margin, 0) + ' 元') +
      stat('保证金率', (p.rate * 100).toFixed(1) + '%') +
      stat('合约乘数', fmt(p.mult, 0)) +
      stat('合约市值', fmt(p.notional, 0) + ' 元') +
      stat('当日', '<span class="' + cls(p.chg1) + '">' + pct(p.chg1) + '</span>') +
      stat('近5日', '<span class="' + cls(p.chg5) + '">' + pct(p.chg5) + '</span>') +
      stat('近20日', '<span class="' + cls(p.chg20) + '">' + pct(p.chg20) + '</span>') +
      stat('近60日', '<span class="' + cls(p.chg60) + '">' + pct(p.chg60) + '</span>') +
      stat('持仓量', fmt(p.oi, 0)) +
      stat('成交量', fmt(p.turnover, 0)) +
      '</div>';
  }
  function stat(k, v) { return '<div class="stat">' + k + '<b>' + v + '</b></div>'; }

  /* ---------- 图表 ---------- */
  function compute(bars) {
    var c = bars.c, h = bars.h, l = bars.l;
    return {
      ma5: Core.MA(c, 5), ma10: Core.MA(c, 10), ma20: Core.MA(c, 20), ma60: Core.MA(c, 60),
      boll: Core.BOLL(c, 20, 2),
      macd: Core.MACD(c), kdj: Core.KDJ(h, l, c), rsi6: Core.RSI(c, 6), rsi12: Core.RSI(c, 12), rsi24: Core.RSI(c, 24)
    };
  }
  function line(name, data, color, xi, yi, dash) {
    return {
      name: name, type: 'line', data: data, xAxisIndex: xi || 0, yAxisIndex: yi || 0,
      symbol: 'none', smooth: false, connectNulls: false, emphasis: { disabled: true },
      lineStyle: { width: 1, color: color, type: dash || 'solid' }, itemStyle: { color: color }
    };
  }
  function tooltip(ps) {
    if (!ps || !ps.length || !cur) return '';
    var i = ps[0].dataIndex, b = cur.b;
    if (i < 0 || i >= b.t.length) return '';
    var prev = i > 0 ? b.c[i - 1] : b.o[i];
    var ch = prev ? b.c[i] / prev - 1 : null;
    var s = '<div style="font-size:12px;color:#8b949e;margin-bottom:4px">' + b.t[i] + '</div>';
    s += '<table style="font-size:12px;border-collapse:collapse">';
    s += row2('开盘', fmt(b.o[i], 2), '最高', fmt(b.h[i], 2));
    s += row2('最低', fmt(b.l[i], 2), '收盘', '<b style="color:' + (ch >= 0 ? UP : DOWN) + '">' + fmt(b.c[i], 2) + '</b>');
    s += row2('涨跌幅', '<span style="color:' + (ch >= 0 ? UP : DOWN) + '">' + pct(ch) + '</span>', '成交量', vol(b.v[i]));
    if (state.ma) {
      s += row2('MA5', fmt(cur.ind.ma5[i], 2), 'MA10', fmt(cur.ind.ma10[i], 2));
      s += row2('MA20', fmt(cur.ind.ma20[i], 2), 'MA60', fmt(cur.ind.ma60[i], 2));
    }
    if (state.boll) {
      s += row2('BOLL上', fmt(cur.ind.boll.up[i], 2), 'BOLL下', fmt(cur.ind.boll.low[i], 2));
    }
    if (state.sub === 'MACD') {
      s += row2('DIF', fmt(cur.ind.macd.dif[i], 2), 'DEA', fmt(cur.ind.macd.dea[i], 2));
      s += row2('MACD', fmt(cur.ind.macd.hist[i], 2), '', '');
    } else if (state.sub === 'KDJ') {
      s += row2('K', fmt(cur.ind.kdj.K[i], 1), 'D', fmt(cur.ind.kdj.D[i], 1));
      s += row2('J', fmt(cur.ind.kdj.J[i], 1), '', '');
    } else {
      s += row2('RSI6', fmt(cur.ind.rsi6[i], 1), 'RSI12', fmt(cur.ind.rsi12[i], 1));
      s += row2('RSI24', fmt(cur.ind.rsi24[i], 1), '', '');
    }
    s += '</table>';
    return s;
  }
  function row2(k1, v1, k2, v2) {
    return '<tr><td style="color:#8b949e;padding:1px 12px 1px 0">' + k1 + '</td><td style="text-align:right;padding:1px 14px 1px 0">' + v1 + '</td>' +
      (k2 ? '<td style="color:#8b949e;padding:1px 12px 1px 0">' + k2 + '</td><td style="text-align:right;padding:1px 0">' + v2 + '</td>' : '<td colspan="2"></td>') + '</tr>';
  }

  function renderChart() {
    var p = byId[state.id];
    if (!p || !p.t || !p.t.length) {
      chart.clear();
      chart.setOption({ title: { text: '暂无 K 线数据', left: 'center', top: 'middle', textStyle: { color: DIM, fontSize: 14 } } });
      return;
    }
    var bars = Core.aggregate(p, state.period);
    cur = { p: p, b: bars, ind: compute(bars) };
    var per = { D: '日线', W: '周线', M: '月线' }[state.period];
    document.getElementById('srcNote').textContent =
      'K线：' + (p.src === '合约' ? '合约日线' : '主力连续') + ' · ' + per + ' · ' + bars.t.length + ' 根';
    var x = bars.t;
    var candle = bars.t.map(function (_, i) { return [bars.o[i], bars.c[i], bars.l[i], bars.h[i]]; });
    var series = [{
      name: 'K线', type: 'candlestick', data: candle, barMaxWidth: 14,
      itemStyle: { color: UP, color0: DOWN, borderColor: UP, borderColor0: DOWN }
    }];
    if (state.ma) {
      series.push(line('MA5', cur.ind.ma5, MA_COLOR[5]));
      series.push(line('MA10', cur.ind.ma10, MA_COLOR[10]));
      series.push(line('MA20', cur.ind.ma20, MA_COLOR[20]));
      series.push(line('MA60', cur.ind.ma60, MA_COLOR[60]));
    }
    if (state.boll) {
      series.push(line('BOLL上', cur.ind.boll.up, '#d29922', 0, 0, 'dashed'));
      series.push(line('BOLL中', cur.ind.boll.mid, '#a371f7', 0, 0, 'dotted'));
      series.push(line('BOLL下', cur.ind.boll.low, '#d29922', 0, 0, 'dashed'));
    }
    series.push({
      name: '成交量', type: 'bar', xAxisIndex: 1, yAxisIndex: 1, data: bars.v, barMaxWidth: 14,
      itemStyle: { color: function (pr) { return bars.c[pr.dataIndex] >= bars.o[pr.dataIndex] ? UP : DOWN; } }
    });
    if (state.sub === 'MACD') {
      series.push({
        name: 'MACD', type: 'bar', xAxisIndex: 2, yAxisIndex: 2, data: cur.ind.macd.hist, barMaxWidth: 12,
        itemStyle: { color: function (pr) { return pr.value >= 0 ? UP : DOWN; } }
      });
      series.push(line('DIF', cur.ind.macd.dif, '#f6c85f', 2, 2));
      series.push(line('DEA', cur.ind.macd.dea, '#79b8ff', 2, 2));
    } else if (state.sub === 'KDJ') {
      series.push(line('K', cur.ind.kdj.K, '#f6c85f', 2, 2));
      series.push(line('D', cur.ind.kdj.D, '#79b8ff', 2, 2));
      series.push(line('J', cur.ind.kdj.J, '#ff7b72', 2, 2));
    } else {
      series.push(line('RSI6', cur.ind.rsi6, '#f6c85f', 2, 2));
      series.push(line('RSI12', cur.ind.rsi12, '#79b8ff', 2, 2));
      series.push(line('RSI24', cur.ind.rsi24, '#c792ea', 2, 2));
    }
    chart.setOption({
      backgroundColor: 'transparent',
      animation: false,
      legend: {
        top: 2, left: 56, type: 'scroll', itemWidth: 14, itemHeight: 8,
        textStyle: { color: DIM, fontSize: 11 }, inactiveColor: '#484f58'
      },
      tooltip: {
        trigger: 'axis', axisPointer: { type: 'cross' }, confine: true,
        backgroundColor: 'rgba(22,27,34,.96)', borderColor: AXIS, borderWidth: 1,
        textStyle: { color: '#e6edf3', fontSize: 12 }, formatter: tooltip
      },
      axisPointer: { link: [{ xAxisIndex: 'all' }] },
      grid: [
        { left: 58, right: 62, top: 30, height: '47%' },
        { left: 58, right: 62, top: '61%', height: '10%' },
        { left: 58, right: 62, top: '76%', height: '13%' }
      ],
      xAxis: [
        { type: 'category', data: x, gridIndex: 0, boundaryGap: true, axisLine: { lineStyle: { color: AXIS } }, axisTick: { show: false }, axisLabel: { show: false }, splitLine: { show: false } },
        { type: 'category', data: x, gridIndex: 1, boundaryGap: true, axisLine: { lineStyle: { color: AXIS } }, axisTick: { show: false }, axisLabel: { show: false }, splitLine: { show: false } },
        { type: 'category', data: x, gridIndex: 2, boundaryGap: true, axisLine: { lineStyle: { color: AXIS } }, axisTick: { show: false }, axisLabel: { color: DIM, fontSize: 10 }, splitLine: { show: false } }
      ],
      yAxis: [
        { gridIndex: 0, scale: true, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: DIM, fontSize: 10 }, splitLine: { lineStyle: { color: GRID } } },
        { gridIndex: 1, scale: true, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { show: false }, splitLine: { show: false } },
        { gridIndex: 2, scale: true, splitNumber: 2, axisLine: { show: false }, axisTick: { show: false }, axisLabel: { color: DIM, fontSize: 10 }, splitLine: { show: false } }
      ],
      dataZoom: [
        { type: 'inside', xAxisIndex: [0, 1, 2], start: 55, end: 100 },
        { type: 'slider', xAxisIndex: [0, 1, 2], start: 55, end: 100, bottom: 2, height: 16, borderColor: AXIS, backgroundColor: '#161b22', fillerColor: 'rgba(88,166,255,.15)', handleStyle: { color: '#58a6ff' }, textStyle: { color: DIM, fontSize: 10 } }
      ],
      series: series
    }, true);
  }

  /* ---------- 控件 ---------- */
  $('#period').addEventListener('click', function (e) {
    var b = e.target.closest('button');
    if (!b) return;
    state.period = b.dataset.p;
    Array.prototype.forEach.call(this.children, function (x) { x.classList.toggle('on', x === b); });
    renderChart();
  });
  $('#cbMA').addEventListener('change', function () { state.ma = this.checked; renderChart(); });
  $('#cbBOLL').addEventListener('change', function () { state.boll = this.checked; renderChart(); });
  $('#subSel').addEventListener('change', function () { state.sub = this.value; renderChart(); });
  window.addEventListener('resize', function () { chart.resize(); });

  renderList();
  renderHead();
  renderChart();
})();
</script>
</body>
</html>
'''


def main() -> None:
    fees = pd.read_csv(BASE / "fees.csv")
    fees.columns = [c.strip() for c in fees.columns]
    for c in ["合约乘数", "做多保证金率", "最新价", "持仓量", "成交量", "1手市值", "做多1手保证金"]:
        fees[c] = pd.to_numeric(fees[c], errors="coerce")
    main_df = (
        fees.sort_values(["持仓量", "成交量"], ascending=False)
        .groupby("品种代码", as_index=False)
        .first()
    )
    main_df = main_df[main_df["持仓量"] > 0].copy()

    ch = pd.read_csv(BASE / "changes.csv")[["品种代码", "sina代码", "当日", "近5日", "近20日", "近60日"]]
    main_df = main_df.merge(ch, on="品种代码", how="left")

    def read_hist(df: pd.DataFrame) -> pd.DataFrame:
        df = df.dropna(subset=["open", "high", "low", "close"])
        df = df[df["close"] > 0]
        return df.tail(BARS).reset_index(drop=True)

    products, skipped = [], []
    for r in main_df.to_dict("records"):
        code = r["品种代码"]
        price = float(r["最新价"])
        cont_path = BASE / "hist_cont" / f"{code.upper()}0.csv"
        df, src = None, "主连"
        if cont_path.exists():
            cand = read_hist(pd.read_csv(cont_path))
            if len(cand) >= 20 and abs(float(cand["close"].iloc[-1]) - price) / price <= 0.005:
                df = cand
        if df is None:
            sina = r.get("sina代码")
            if isinstance(sina, str) and sina:
                ct_path = BASE / "hist_cache" / f"{sina}.csv"
                if ct_path.exists():
                    cand = read_hist(pd.read_csv(ct_path))
                    if len(cand) >= 20:
                        df = cand
                        src = "合约"
        if df is None:
            skipped.append(code)
            continue
        margin = float(r["做多1手保证金"])
        rate = float(r["做多保证金率"])
        mult = float(r["合约乘数"])
        products.append(
            {
                "id": code,
                "name": ALIAS.get(code, r["品种名称"]),
                "exch": EXCH.get(r["交易所"], r["交易所"]),
                "contract": r["合约代码"],
                "src": src,
                "margin": round(margin),
                "rate": round(rate, 4),
                "mult": mult,
                "price": round(price, 4),
                "notional": round(float(r["1手市值"])),
                "chg1": None if pd.isna(r["当日"]) else round(float(r["当日"]), 5),
                "chg5": None if pd.isna(r["近5日"]) else round(float(r["近5日"]), 5),
                "chg20": None if pd.isna(r["近20日"]) else round(float(r["近20日"]), 5),
                "chg60": None if pd.isna(r["近60日"]) else round(float(r["近60日"]), 5),
                "oi": int(r["持仓量"]),
                "turnover": int(r["成交量"]),
                "t": df["date"].astype(str).tolist(),
                "o": [round(float(v), 3) for v in df["open"]],
                "h": [round(float(v), 3) for v in df["high"]],
                "l": [round(float(v), 3) for v in df["low"]],
                "c": [round(float(v), 3) for v in df["close"]],
                "v": [int(v) for v in df["volume"]],
            }
        )

    products.sort(key=lambda x: x["margin"])
    data = {
        "snapshot": "2026-10-30",
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "products": products,
    }
    data_json = json.dumps(data, ensure_ascii=False, separators=(",", ":"))

    echarts_js = ECHARTS.read_text(encoding="utf-8")
    html = TPL.replace("__ECHARTS__", echarts_js).replace("__DATA__", data_json)
    OUT.write_text(html, encoding="utf-8")
    print(f"products: {len(products)}  skipped: {skipped}")
    print(f"html: {OUT}  {OUT.stat().st_size/1024/1024:.2f} MB  bars/product<= {BARS}")
    last = products[-1]
    print("last:", last["id"], last["name"], last["margin"], len(last["t"]), last["t"][-1], last["c"][-1])


if __name__ == "__main__":
    main()




