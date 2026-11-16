# 白糖（SR）多模型日频信号系统

> 同一套「趋势 + 波段 + 震荡 + 4 个机器学习 + 综合信号」框架，从豆粕（M）迁移到郑商所白糖（SR），
> **模型结构相同、参数按白糖样本内（IS）重新标定**，每日收盘前输出四类信号：
> **空仓信号 / 做多信号 / 做空信号 / 持仓不动信号**。
>
> 本项目由 `research/soybean_meal` 适配而来，信号口径、回测口径与防未来函数规范保持一致。

## 一、关键结论（2026-11-06 数据）

| 模型 | IS 年化 | IS 夏普 | OOS 年化 | OOS 最大回撤 | OOS 夏普 | 是否入综合 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| 趋势模型 | -1.8% | -0.13 | -0.6% | -26.0% | -0.02 | 否（IS 夏普为负） |
| 波段模型 | -1.6% | -0.13 | -8.9% | -37.2% | -0.82 | 否（IS 夏普为负） |
| 震荡模型 | +7.9% | 1.37 | +2.9% | -6.1% | 0.63 | **是（唯一入选）** |
| 机器学习-SVM | +0.4% | 0.10 | +7.7% | -20.8% | 0.62 | 否（仅观察） |
| 机器学习-LSTM | +2.1% | 0.67 | +1.9% | -21.0% | 0.21 | 否（仅观察） |
| 机器学习-XGBoost | -2.5% | -0.49 | +6.6% | -12.5% | 0.63 | 否（仅观察） |
| 机器学习-RandomForest | -2.2% | -0.42 | +5.1% | -23.5% | 0.45 | 否（仅观察） |
| **综合信号** | **+7.9%** | **1.37** | **+2.9%** | **-6.1%** | **0.63** | — |

- IS：2019-09-02 ~ 2022-12-31；OOS：2023-01-02 ~ 2026-11-06（只报告，不参与选参）。
- 综合信号采用「IS 夏普筛选」：只有 IS 夏普为正的规则模型才进入综合，本次仅震荡模型入选（权重 1.0，阈值 0.20）。
- 4 个 ML 模型 OOS 全部为正，但 IS 多为负、且不满足纳入综合的协议，**仅作观察信号**。
- 完整指标、参数差异与信号表：`output/reports/白糖多模型回测与信号汇总_2026-11-06.md`。

## 二、与豆粕版本的主要参数差异

| 模型/模块 | 豆粕（M） | 白糖（SR） |
| --- | --- | --- |
| 趋势 | EMA 20/60，ADX≥20，吊灯 3.0 ATR，slope20，min_hold 0 | EMA 30/90，ADX≥18，吊灯 5.0 ATR，slope20，min_hold 3 |
| 波段 | entry25/exit8，ATR2.5，max_hold20，MA60 | entry20/exit16，ATR3.0，max_hold20，MA120 |
| 震荡 | BOLL20/1.5，RSI 40/60，ADX≤25，ATR2.5，max_hold5 | BOLL15/2.0，RSI 45/60，ADX≤30，ATR2.0，max_hold8 |
| 综合信号 | 趋势/波段/震荡 加权（0.45/0.40/0.15） | IS 夏普筛选后仅震荡入综合（1.0），阈值 0.20 |
| 合约 | 1 手 10 吨，手续费率 1e-6/边，保证金 7% | 1 手 10 吨，手续费 3 元/手/边，保证金 9% |
| 评估区间 | IS 2019-01-02 ~ 2022-12-31 | IS 2019-09-02 ~ 2022-12-31（白砂糖合约数据起点较晚） |

> ML 的 4 个模型沿用豆粕 v2 的标签/特征/超参：标签为 ATR 归一化收益，量纲与品种无关；
> 且 ML 不参与综合投票，因此未做二次超参搜索。

## 三、2026-11-06 信号（收盘确认）

| 模型 | 上期 → 目标 | 四类信号 | 得分 |
| --- | --- | --- | ---: |
| 趋势模型 | 空头 → 空头 | 持仓不动信号 | -0.55 |
| 波段模型 | 空头 → 空头 | 持仓不动信号 | -0.77 |
| 震荡模型 | 多头 → 空仓 | 空仓信号 | +0.00 |
| 机器学习-SVM | 空头 → 多头 | **做多信号** | +0.43 |
| 机器学习-LSTM | 多头 → 多头 | 持仓不动信号 | +0.56 |
| 机器学习-XGBoost | 多头 → 多头 | 持仓不动信号 | +0.51 |
| 机器学习-RandomForest | 空仓 → 空仓 | 空仓信号 | +0.05 |
| **综合信号** | **多头 → 空仓** | **空仓信号** | +0.00 |

- 主连价格 5,215 元/吨，ATR% 0.97%，ADX 23.3，行情状态：趋势。
- 综合信号 = 震荡模型（唯一入选），因其多头持有满 8 日时间止损而给出空仓信号。
- 日报：`output/reports/白糖多模型信号日报_2026-11-06.md/.html/.xlsx`。

## 四、数据

| 项目 | 内容 |
| --- | --- |
| 主数据 | 郑商所白糖真实合约自建**比率后复权主连**（SR2005 起，2019-06-03 ~ 2026-11-06，1803 根） |
| 合约 | 51 个真实合约、24 次换月；按持仓量选主力（含 5% 缓冲 + 2 日确认） |
| 质量 | 后复权后单日 |涨跌| >8% 的异常收益：**0 个** |
| 跨品种 | CF0（棉花）、C0（玉米）、CS0（玉米淀粉）主连日线，用于 ML 跨品种特征 |
| 盘中 | SR0 5 分钟线缓存（约 15 个交易日），支持 14:45 盘中预览 |
| 数据源 | akshare：`futures_main_sina` / `futures_zh_daily_sina` / `futures_zh_minute_sina` |

## 五、快速开始

```powershell
cd D:\Code\quant-platform\research\white_sugar

# 0) 依赖（复用豆粕项目环境：Python 3.12 + numpy/pandas/sklearn/xgboost/torch/matplotlib/openpyxl/pyyaml/akshare/pytest）
pip install -r requirements.txt

# 1) 首次：用真实合约构建白糖后复权主连（下载约 50 个合约日线）
python scripts\build_continuous.py --start 2019-06-03

# 2) 刷新行情（主连 + 跨品种 + 5 分钟线）
python scripts\refresh_data.py

# 3) 全模型回测（IS/OOS 指标 → output/backtest/）
python scripts\run_backtest.py --no-refresh

# 4) 每日信号 + 中文日报（收盘后 EOD；盘中用 --at 14:45 --intraday）
python scripts\run_daily.py --date 2026-11-06 --no-refresh

# 5) 参数标定（只用 IS；OOS 只报告）
python scripts\tune_rule.py --n 400                 # 规则模型参数
python scripts\tune_ensemble.py                     # 综合信号筛选/阈值

# 6) 回测与信号汇总 Markdown
python scripts\backtest_summary.py --date 2026-11-06

# 7) 测试
python -m pytest tests -q
```

## 六、输出文件

| 路径 | 内容 |
| --- | --- |
| `output/signals/latest.json` | 最新全部模型信号（meta/market/signals/composite/history） |
| `output/signals/YYYY-MM-DD.csv`、`history.csv` | 当日信号明细、历史信号轨迹 |
| `output/reports/白糖多模型信号日报_YYYY-MM-DD.md/.html/.xlsx` | 中文日报（HTML 自包含、Excel 多 sheet） |
| `output/reports/白糖多模型回测与信号汇总_YYYY-MM-DD.md` | 回测指标 + 参数差异 + 当日信号汇总 |
| `output/figures/price_signals_*.png`、`equity_*`、`drawdown_*` | 价格/信号、净值、回撤图 |
| `output/backtest/<模型>/metrics.json、trades.csv、equity.csv` | 单模型回测明细 |
| `output/tuning/rule_models.json`、`ensemble_tuning.json` | 规则模型与综合信号的 IS 标定记录 |
| `data/raw/contracts/*.csv`、`SR_continuous.csv`、`SR_rolls.csv` | 真实合约、后复权主连、换月记录 |
| `data/raw/CF0_daily.csv`、`C0_daily.csv`、`CS0_daily.csv`、`SR0_5m_cache.csv` | 跨品种日线、5 分钟线缓存 |

## 七、目录结构

```
research/white_sugar/
├── config.yaml                  # 白糖：合约/账户/模型参数/综合权重/报告配置
├── requirements.txt
├── docs/SPEC.md                 # 开发规范（沿用豆粕项目）
├── src/sm/
│   ├── signals.py               # 四类信号语义
│   ├── data.py                  # 行情读取/刷新/盘中合成
│   ├── continuous.py            # 自建后复权主连（白糖合约前缀 SR）
│   ├── indicators.py            # 技术指标（无未来函数）
│   ├── backtest.py              # 期货逐日事件回测
│   ├── evaluate.py              # 绩效指标
│   ├── ml_features.py           # ML 特征/标签/walk-forward/缓存（跨品种 CF0/C0/CS0）
│   ├── ensemble.py              # 行情状态识别 + 加权投票
│   ├── models/                  # trend/swing/oscillation + ml_* + registry
│   ├── report.py                # Markdown/HTML/Excel + 图表
│   └── daily.py                 # 每日信号流水线
├── scripts/                     # 构建/刷新/回测/日报/参数标定/汇总
├── tests/                       # 77 项测试
├── output/                      # signals / reports / figures / backtest / tuning
├── data/                        # raw（主连+合约+跨品种+5m 缓存）
└── docs/SPEC.md
```

## 八、测试与验证

- `python -m pytest tests -q`：**77 项**测试通过（核心/综合/规则/ML/报告 五组）。
- 覆盖：指标无未来函数（截断重算一致）、回测记账恒等式、四类信号映射穷举、
  ML embargo 隔离与缓存失效、报告三格式与 JSON 字段、盘中合成与降级。
- 规则模型与综合信号参数只在 IS 上选择（`tune_rule.py` / `tune_ensemble.py`），OOS 只报告。

## 九、策略平台接入（2026-11-07）

已注册进 `quant-platform` 策略平台（工作区 `backend/data/strategies/25-白糖多模型综合信号 · SR-ENSEMBLE/`，
策略记录在 `backend/data/quant.db`）：

| 项目 | 值 |
| --- | --- |
| 策略 ID / 名称 | **25** / 白糖多模型综合信号 · SR-ENSEMBLE |
| 市场 / 标的 / 周期 | futures / SR0 / 1d |
| 平台版本 / 状态 | v1 / draft（可在平台 UI 手动启动） |
| 平台回测 | run **50**，2019-09-02 ~ 2026-11-06（1739 根） |
| 平台绩效 | 年化 **+4.84%** / 最大回撤 **-6.19%** / Sharpe 0.55 / 83 笔 |
| 研究口径对照 | 年化 +5.16% / 回撤 -6.07% / Sharpe 1.00 / 83 笔（固定 1 手 / 5 万本金） |
| 信号复现 | 平台策略 vs 研究综合信号：**1802 根逐日完全一致（0 mismatch）** |

- 平台单文件源码：`platform/strategy_white_sugar_ensemble.py`（平台沙箱内只用 numpy/pandas/math，无 import）；
- 行情写入：`backend/data/store/futures/SR0/1d.parquet`（研究比率后复权主连，平台原无 SR0 数据，本次新建）；
- 注册/回测脚本：`backend/scripts/register_meal_sugar_ensemble_strategies.py`（可重复执行、幂等）；
- 平台回测仓位按 `position_pct / margin_rate` 折算手数（约 1.1 倍名义敞口），与研究「固定 1 手 / 5 万本金」的绝对收益不可直接比较；
- 4 个 ML 模型依赖 sklearn/torch，平台沙箱禁止 import，**暂未上平台**，仍在研究端输出观察信号；
- 注意：平台行情同步任务若用 akshare 原始主连覆盖 SR0，历史复权值会被改写，需重跑注册脚本（或改用独立代码）。

## 十、局限与风险（务必阅读）

1. **趋势/波段模型在白糖 IS 上夏普为负**：已如实保留为独立观察信号，但不进入综合；白糖 2019-2022 的行情更偏震荡。
2. **综合信号只有 1 个模型（震荡）**：这是 IS 筛选的结果，不是“多模型投票”；分散度不足，需后续补充更有效的白糖趋势/波段逻辑。
3. **ML 仅观察**：4 个 ML 模型 OOS 为正但 IS 多为负，且未参与综合；样本外表现可能来自 2023-2026 行情结构，不能外推。
4. **白砂糖数据起点较晚**：新浪真实合约仅从 SR2005（2019-05）起，IS 长度约 3.3 年，参数标定样本有限。
5. **回测口径**：1 手固定手数、T+1 开盘成交、不模拟盘中触价止损；保证金按 9%、手续费 3 元/手/边（未含期货公司加收），实际成本可能更高。
6. **跨品种特征较弱**：白糖没有免费的 ICE 原糖日线，跨品种用 CF0/C0/CS0 代理，信息含量有限。
7. **不构成投资建议**：期货为杠杆交易，本项目仅为量化研究示例，实盘前请做仿真/小资金验证。

---

*本项目为 `quant-platform/research` 下的独立策略研究模块，与 `research/soybean_meal` 共享框架与口径。*
