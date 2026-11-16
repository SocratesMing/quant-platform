"""诊断：为什么 v1 五年 Sharpe 只有 0.60？

拆解：收益/波动来源、现金拖累、成本、择时 vs 静态仓位、分年度、收益集中度。
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pandas as pd

BASE = Path(__file__).resolve().parent
RESULTS = BASE / "results"
RF = 0.02

curve = pd.read_csv(RESULTS / "equity_curve.csv", parse_dates=["date"])
trades = pd.read_csv(RESULTS / "trades.csv")
metrics = json.loads((RESULTS / "metrics.json").read_text(encoding="utf-8"))["metrics"]

eq = curve["equity"].to_numpy()
pos = curve["position"].to_numpy()
ret = np.diff(eq) / eq[:-1]
eq0 = eq[0]

ann_mean = float(ret.mean() * 252)
ann_vol = float(ret.std(ddof=1) * math.sqrt(252))
sharpe0 = float(ret.mean() / ret.std(ddof=1) * math.sqrt(252))
sharpe_rf = float((ret.mean() - RF / 252) / ret.std(ddof=1) * math.sqrt(252))

# 现金按无风险利率计息（更公平的口径）
cash_rate_daily = RF / 252
ret_cash = ret + cash_rate_daily * (1 - pos[:-1])
sharpe_cash = float((ret_cash.mean() - RF / 252) / ret_cash.std(ddof=1) * math.sqrt(252))

# 毛收益（把佣金按交易日摊回）
fee = trades.groupby(pd.to_datetime(trades["date"]))["fee"].sum() if "fee" in trades.columns else pd.Series(dtype=float)
fee_daily = np.zeros(len(ret))
dates = curve["date"].iloc[1:].reset_index(drop=True)
for i, day in enumerate(dates):
    fee_daily[i] = float(fee.get(day, 0.0))
gross = ret + fee_daily / eq[:-1]
sharpe_gross = float((gross.mean() - RF / 252) / gross.std(ddof=1) * math.sqrt(252))

# 市场（买入持有）
bm = curve["benchmark"].to_numpy()
bm_ret = np.diff(bm) / bm[:-1]
bm_sharpe = float((bm_ret.mean() - RF / 252) / bm_ret.std(ddof=1) * math.sqrt(252))

# 静态 42% 敞口做多（不择时、现金 0 息）
static = pos.mean() * bm_ret
static_sharpe = float((static.mean() - RF / 252) / static.std(ddof=1) * math.sqrt(252))

# 分年度
curve["year"] = curve["date"].dt.year
year_rows = []
for year, part in curve.groupby("year"):
    r = part["equity"].pct_change().dropna()
    if len(r) < 20:
        continue
    year_rows.append(
        {
            "year": int(year),
            "ann_mean": float(r.mean() * 252),
            "ann_vol": float(r.std(ddof=1) * math.sqrt(252)),
            "sharpe": float((r.mean() - RF / 252) / r.std(ddof=1) * math.sqrt(252)),
            "avg_pos": float(part["position"].mean()),
            "total": float(part["equity"].iloc[-1] / part["equity"].iloc[0] - 1),
        }
    )

# 在场/空仓日的波动
hold = pos[:-1] > 0.5
vol_hold = float(ret[hold].std(ddof=1) * math.sqrt(252))
vol_flat = float(ret[~hold].std(ddof=1) * math.sqrt(252))
vol_market_hold = float(bm_ret[hold].std(ddof=1) * math.sqrt(252))
vol_market_flat = float(bm_ret[~hold].std(ddof=1) * math.sqrt(252))

# 收益集中度
total_ret = eq[-1] / eq[0] - 1
order = np.argsort(ret)[::-1]
top10 = float(np.prod(1 + ret[order[:10]]) - 1)
top20 = float(np.prod(1 + ret[order[:20]]) - 1)
top5_pct = float(np.prod(1 + ret[order[: int(len(ret) * 0.05)]]) - 1)

# 日胜率、盈亏比、偏度
wins = ret[ret > 0]
losses = ret[ret < 0]
skew = float(pd.Series(ret).skew())
kurt = float(pd.Series(ret).kurt())

# 月胜率
monthly = curve.set_index("date")["equity"].resample("ME").last().pct_change().dropna()

payload = {
    "simple": {
        "annual_mean_arithmetic": ann_mean,
        "annual_vol": ann_vol,
        "sharpe_rf0": sharpe0,
        "sharpe_rf2": sharpe_rf,
        "sharpe_cash_earns_rf": sharpe_cash,
        "sharpe_gross_of_fees": sharpe_gross,
        "buy_hold_sharpe_rf2": bm_sharpe,
        "static_42pct_long_sharpe_rf2": static_sharpe,
        "excess_over_rf": ann_mean - RF,
        "avg_position": float(pos.mean()),
    },
    "vol_decomposition": {
        "strategy_vol_all": ann_vol,
        "strategy_vol_in_market": vol_hold,
        "strategy_vol_out_of_market": vol_flat,
        "market_vol_in_market_days": vol_market_hold,
        "market_vol_out_of_market_days": vol_market_flat,
        "market_vol_all": float(bm_ret.std(ddof=1) * math.sqrt(252)),
    },
    "return_concentration": {
        "total_return": float(total_ret),
        "sum_positive_days": float(wins.sum()),
        "sum_negative_days": float(losses.sum()),
        "top10_days_return": top10,
        "top20_days_return": top20,
        "top5pct_days_return": top5_pct,
        "daily_win_rate": float((ret > 0).mean()),
        "avg_win": float(wins.mean()),
        "avg_loss": float(losses.mean()),
        "payoff_ratio": float(wins.mean() / abs(losses.mean())),
        "skew": skew,
        "excess_kurtosis": kurt,
        "monthly_win_rate": float((monthly > 0).mean()),
        "months": int(len(monthly)),
    },
    "by_year": year_rows,
}

(RESULTS / "sharpe_diagnosis.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

pd.set_option("display.width", 200)
pd.set_option("display.float_format", lambda x: f"{x:.4f}")
print("== 基本拆解 ==")
for k, v in payload["simple"].items():
    print(f"{k:32s} {v:+.4f}" if isinstance(v, float) and abs(v) < 5 else f"{k:32s} {v}")
print("\n== 波动来源 ==")
for k, v in payload["vol_decomposition"].items():
    print(f"{k:34s} {v:.4f}")
print("\n== 收益集中度 ==")
for k, v in payload["return_concentration"].items():
    print(f"{k:34s} {v:+.4f}" if isinstance(v, float) else f"{k:34s} {v}")
print("\n== 分年度 ==")
print(pd.DataFrame(year_rows).to_string(index=False))
