# 豆粕（M）多模型日频信号系统

> 每个交易日收盘前（默认 **14:45**），7 个模型各自给出 **空仓 / 做多 / 做空 / 持仓不动** 四类信号之一，
> 再由综合信号按行情状态加权投票，生成中文日报（Markdown / HTML / Excel）与机器可读 JSON。
> 全部模型均为日频、可回测、可复现；回测数据、参数标定、OOS 验证与未来函数检查都在仓库内完成。

- 项目目录：`research/soybean_meal`
- 标的：大商所豆粕期货主连（M），1 手 = 10 吨
- 数据区间：**2018-05-16 ~ 最新**（真实合约自建后复权主连，2056+ 根日线）
- 回测口径：**T 日收盘前信号 → T+1 开盘成交**，1 手固定手数、初始本金 5 万元、手续费 1e-6/边、滑点 0.5 跳、保证金率 7%
- 样本内 IS：**2019-01-02 ~ 2022-12-31**（只用于参数标定）
- 样本外 OOS：**2023-01-02 ~ 最新**（只用于报告，不参与任何选参）

---

## 一、四类信号的定义

`position = 1 多头 / 0 空仓 / -1 空头`，`target` 为模型当日收盘后的目标仓位：

| 信号 | 触发条件 | 含义 |
| --- | --- | --- |
| **空仓信号** FLAT | `target == 0` | 目标仓位 0；若原为空仓则为“保持空仓”，原有多空则“平仓离场” |
| **做多信号** LONG | `target == +1` 且当前 ≠ +1 | 开多，或由空头反手做多 |
| **做空信号** SHORT | `target == -1` 且当前 ≠ -1 | 开空，或由多头反手做空 |
| **持仓不动信号** HOLD | `target == 当前持仓 ≠ 0` | 已有仓位继续持有 |

映射实现见 `src/sm/signals.py::action_from_positions`，有穷举单元测试覆盖 9 种状态组合。

## 二、每日流程（收盘前 14:45）

```
14:45  刷新 / 读取行情
        ├─ 日线：自建后复权主连（真实合约、持仓量选主力、换月比率复权）
        └─ 5 分钟线：把「上一夜盘 + 当日 09:00~14:45」合成一根盘中日线
   ↓
       逐个模型计算 target[t] / score / 中文理由（只使用 ≤14:45 的数据）
   ↓
       综合信号：ADX/效率系数识别趋势/震荡 → 按状态加权投票 → 阈值 + 一致性确认
   ↓
       落盘 + 日报：
       output/signals/latest.json、YYYY-MM-DD.csv、history.csv
       output/reports/豆粕多模型信号日报_YYYY-MM-DD.md / .html / .xlsx
       output/figures/price_signals|equity|drawdown_YYYY-MM-DD.png
   ↓
14:50  人工复核（可选） → 收盘前下单；回测按 T+1 开盘成交保守口径
15:00  收盘后可用 `python scripts/run_daily.py --at 15:00` 生成“收盘确认版”
```

> 盘中信号基于 5 分钟线合成，成交量按“近 20 日成交量中位数 × 时段进度”估算（新浪分钟量偶有缺失）；5 分钟缓存只覆盖最近约 15 个交易日，且首日（2026-10-16）仅 14:20 之后 9 根 bar 不完整。
> 日报会标注 `provisional=true` 与数据截止时间。未收盘前价格仍会变化，最终以收盘数据复核。

## 三、模型清单

| key | 名称 | 类型 | 核心逻辑 | 持仓周期 | 关键参数（最终，IS 标定） |
| --- | --- | --- | --- | --- | --- |
| `trend` | 趋势模型 | 趋势 | EMA20/60 定方向 + ADX14≥20 过滤 + 20 日斜率确认 + 唐奇安 20 日突破入场；吊灯止损（22 日高/低 ± 3×ATR）或跌破 EMA60 离场 | 数周（平均 30 根） | EMA20/60、ADX 20、Chandelier 3×ATR |
| `swing` | 波段模型 | 波段 | 唐奇安 25 日新高/低突破 + MA60 顺势过滤 + 8 日反向通道离场 + ATR 止损 + 20 日时间止损 | 数天（平均 16 根） | entry 25、exit 8、ATR 2.5、max_hold 20 |
| `oscillation` | 震荡模型 | 震荡 | 仅 ADX14<25 的震荡行情启用；触及布林(20,1.5) 上/下轨 + RSI14(40/60) 超买超卖反向开仓；回中轨 / ATR 止损 / 5 日时间止损离场 | 3~4 天 | boll 20/1.5、RSI 40/60、ADX<25 |
| `ml_svm` | 机器学习-SVM | 机器学习 | 12 维趋势/动量特征（RBF-SVM 三分类，10 日标签，walk-forward，500 样本滚动窗口，63 日重训，embargo 6） | 3~10 天 | C 1.0、gamma 0.01、temperature 1.0、enter 0.22、min_hold 4 |
| `ml_lstm` | 机器学习-LSTM | 机器学习 | 12 维特征最近 20 根序列输入单层 LSTM（hidden 32、dropout 0.3、早停），10 日标签，walk-forward 126 日重训 | 3~10 天 | window 20、hidden 32、enter 0.12、min_hold 3 |
| `ml_gbdt` | 机器学习-XGBoost | 机器学习 | 12 维特征 → XGBoost 三分类（depth 3、200 树、lr 0.03、min_child_weight 10），10 日标签 | 3~10 天 | enter 0.30、min_hold 6 |
| `ml_rf` | 机器学习-RandomForest | 机器学习 | 12 维特征 → RandomForest（depth 3、min_samples_leaf 50），10 日标签 | 3~10 天 | enter 0.17、min_hold 5 |
| `ensemble` | 综合信号 | 组合 | ADX14 + 效率系数 ER20 识别趋势/震荡 → 趋势状态加权「趋势 0.45 / 波段 0.40 / 震荡 0.15」，震荡状态加权「趋势 0.15 / 波段 0.35 / 震荡 0.50」→ 加权得分 ≥0.35 且 ≥2 个模型同向才开仓 | 跟随子模型 | threshold 0.35、min_agree 2 |

**ML 模型说明（重要）**：4 个机器学习模型均使用 **因果特征 + walk-forward 滚动训练**（标签为 10 日远期方向，
训练集标签窗口与预测日之间至少隔离 `horizon + embargo = 16` 个交易日，标准化器只在训练集上拟合）。
2026-11-06 完成一轮**准确率优化**：标签周期 5→10 日、阈值 0.004→0.003、滚动训练窗口 250/300→500、逐模型超参数重选，
4 个模型平均 **OOS 方向命中率 49.3% → 51.6%**、OOS 三分类准确率 41.5% → 47.2%；
但个股式差异仍大（XGBoost/LSTM 样本外年化转正，SVM/RF 仍为负），综合信号当前 **只纳入 3 个规则模型**，
ML 模型作为独立研究信号展示（日报会注明“观察模型”）。完整调参过程见
[机器学习模型调参报告.md](output/reports/机器学习模型调参报告.md) 与 `output/tuning/ml_optimization_v2.json`。

## 四、数据：为什么自建后复权主连

直接用新浪「M0 主力连续」会同时踩两个坑：换月日价格跳空被当成盈亏、以及个别日期异常价（例如 2014-10-08、2023-12-11
出现单日 10%+ 的不可解释跳空）。本项目用**按需下载的 52 个合约缓存**自建连续合约（其中 24 个先后担任主力，M1905 ~ M2701）：

1. 逐日按持仓量选主力（距最后交易日不足 15 天不参选；新主力持仓量连续 2 日超过旧主力 5% 才换月，避免频繁切换）；
2. 换月时按「新合约收盘 / 旧合约收盘」做 **比率后复权**，历史价格整体缩放，收益率连续；
3. 保留 `main_contract` 与 `roll` 标记，换月记录写入 `data/raw/M_rolls.csv` 供审计。

结果：`data/raw/M_continuous.csv`，2018-05-16 ~ 最新，**无 |日收益|>8% 的异常跳空**（仅 2022-02-07 春节后真实大涨 7.6%）。
构建脚本：`python scripts/build_continuous.py`（首次会按需下载约 50 个合约缓存，约 1~2 分钟；已缓存则秒级重建）。

> 后复权价格的“当前价 = 真实价、历史价按比率缩放”。1 手固定手数回测下，2019 年前后每手盈亏会被等比缩小
> （约 0.55 倍），因此跨年比较请看收益率 / 回撤 / 夏普，不要看绝对盈亏。回测按 1 手、5 万元本金，
> 并检查保证金是否足够（不足则拒绝开仓，收盘权益低于维持保证金 85% 时强平）。

## 五、回测绩效

回测参数：1 手、初始 5 万元、手续费 1e-6/边、滑点 0.5 跳/边、保证金 7%；T 日收盘信号 → T+1 开盘成交；
不模拟盘中触价止损（风控全部通过收盘信号表达，保证信号、日报、回测三者口径一致）。

### 5.1 样本内 IS（2019-01-02 ~ 2022-12-31，仅用于标定）

| 模型 | 年化收益 | 最大回撤 | 夏普 | 卡玛 | 交易次数 | 胜率 | 盈亏比 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 趋势模型 | +3.8% | -6.2% | 0.72 | 0.61 | 13 | 61.5% | 2.19 |
| 波段模型 | +2.0% | -7.9% | 0.40 | 0.26 | 27 | 40.7% | 1.39 |
| 震荡模型 | +0.8% | -1.3% | 0.68 | 0.56 | 11 | 54.5% | 2.59 |
| SVM | +0.1% | -15.4% | 0.05 | 0.00 | 8 | 62.5% | 0.27 |
| LSTM | +0.6% | -13.5% | 0.14 | 0.05 | 15 | 73.3% | 1.22 |
| XGBoost | +3.1% | -14.5% | 0.47 | 0.21 | 31 | 71.0% | 1.47 |
| RandomForest | +1.0% | -13.9% | 0.19 | 0.07 | 12 | 66.7% | 1.30 |
| **综合信号** | **+1.0%** | **-6.8%** | **0.25** | 0.14 | 26 | 34.6% | 1.10 |
| 买入持有（基准） | +7.5% | -7.9% | 1.00 | 0.94 | 0* | — | — |

### 5.2 样本外 OOS（2023-01-02 ~ 2026-11-05，未参与任何选参）

| 模型 | 年化收益 | 最大回撤 | 夏普 | 卡玛 | 交易次数 | 胜率 | 盈亏比 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 趋势模型 | +0.3% | -12.4% | 0.08 | 0.03 | 19 | 36.8% | 1.38 |
| 波段模型 | **+3.4%** | -11.6% | **0.55** | 0.29 | 29 | 48.3% | 1.69 |
| 震荡模型 | -0.1% | -2.4% | -0.03 | -0.04 | 17 | 52.9% | 0.95 |
| SVM | -4.3% | -24.9% | -0.37 | -0.17 | 27 | 40.7% | 0.79 |
| LSTM | **+4.0%** | -12.2% | **0.56** | 0.33 | 34 | 55.9% | 1.44 |
| XGBoost | +1.2% | -14.4% | 0.20 | 0.08 | 80 | 52.5% | 1.14 |
| RandomForest | -2.9% | -16.1% | -0.31 | -0.18 | 53 | 41.5% | 0.75 |
| **综合信号** | **+2.6%** | **-8.5%** | **0.51** | **0.31** | 23 | 47.8% | 1.89 |
| 买入持有（基准） | +0.3% | -13.7% | 0.08 | 0.02 | 1* | — | — |

全样本（2019-01-02 ~ 最新）综合信号：年化 +1.8%、最大回撤 -8.5%、夏普 0.39、Calmar 0.21、49 笔交易、持仓占比 25%。

\* 基准为“首日开盘买入、期末平仓”的 1 手多头：只有 1 笔交易且平仓发生在 2026-11-05，按 `exit_date` 归属区间时 IS 内交易数为 0、OOS 为 1；收益/回撤/夏普按权益曲线计算，不受归属影响。

**如何解读**：
- 三个规则模型在样本外都保持了正收益或接近打平（波段模型 OOS 年化 +3.4%），综合信号 OOS 年化 +2.6%、回撤 -8.5%，
  低于买入持有基准的回撤（-13.7%），体现“低回撤、中低收益”的定位；
- 收益绝对水平不高：豆粕日频趋势/波段在 2023-2026 本身缺乏大级别行情，且 1 手/5 万的资金效率有限；
- ML 模型经 v2 调参后准确率提升（OOS 方向命中率 49.3%→51.6%），但稳定性仍不足（SVM/RF OOS 为负），因此只观察不赋权（见第三节与 5.3 节）；
- 所有模型都没有做“近 3 年数据选参”，IS/OOS 严格分离。

### 5.3 机器学习模型准确率优化（v2）

- **调参协议**：标签/特征/超参只按样本内 walk-forward 窗口（2021-02-18 ~ 2022-12-31）选择，OOS（2023-01-02 ~ 2026-11-05）只报告、不参与选择。
- **主要改动**：标签周期 5 → 10 日、方向阈值 0.004 → 0.003、滚动训练窗口 250/300 → 500；SVM（C 1.0、gamma 0.01、temperature 1.0）、
  XGBoost（depth 3、200 树、lr 0.03）、RandomForest（depth 3、min_leaf 50）、LSTM（window 20、dropout 0.3、epochs 20）逐模型重选；
  交易阈值保留 v1 保守值（激进阈值搜索在验证中过拟合，未采用）。
- **准确率变化（4 模型平均）**：IS 方向命中率 **56.3% → 58.3%**；OOS 方向命中率 **49.3% → 51.6%**；OOS 三分类准确率 **41.5% → 47.2%（+5.7pp）**。
- **逐模型 OOS 方向命中率**：SVM 47.8%、XGBoost 52.5%、RandomForest 51.0%、LSTM 55.2%；
  OOS 年化：XGBoost +1.2%、LSTM +4.0%（转正），SVM -4.3%、RandomForest -2.9%（仍为负）。
- **结论**：准确率有实质提升，但 SVM/RF 的样本外交易仍不稳定，继续作为观察信号、不参与综合投票。
  完整网格、交叉验证与复现命令见 [机器学习模型调参报告.md](output/reports/机器学习模型调参报告.md) / `output/tuning/ml_optimization_v2.json`。

## 六、最新信号样例

### 2026-11-06（盘中预览，数据截止 11:30；14:45 计划运行会取 14:45 前最后一根 5 分钟线）

主连 3088 元/吨，ATR 48.9（1.58%），ADX14=38.1，行情状态：**趋势**。

| 模型 | 类型 | 上期持仓 | 目标持仓 | 信号 | 方向得分 | 决策理由（节选） |
| --- | --- | --- | --- | --- | ---: | --- |
| 趋势模型 | 趋势 | 空头 | 空头 | **持仓不动信号** | -0.73 | 空头持有第 3 日：吊灯止损 3232，EMA60=3253 |
| 波段模型 | 波段 | 空头 | 空头 | **持仓不动信号** | -0.98 | 空头持有第 12 日：浮盈 +4.8%，止损 3365 / 8 日高 3219 |
| 震荡模型 | 震荡 | 空仓 | 空仓 | **空仓信号** | +0.00 | ADX=38.1≥25，趋势行情不做均值回归 |
| 机器学习-SVM | 机器学习 | 多头 | 多头 | **持仓不动信号** | +0.46 | P(涨)=0.70 / P(平)=0.06 / P(跌)=0.24，继续持有多头 |
| 机器学习-LSTM | 机器学习 | 多头 | 多头 | **持仓不动信号** | +0.64 | P(涨)=0.68 / P(平)=0.28 / P(跌)=0.04，继续持有多头 |
| 机器学习-XGBoost | 机器学习 | 空头 | 空头 | **持仓不动信号** | -0.58 | P(涨)=0.16 / P(平)=0.10 / P(跌)=0.74，继续持有空头 |
| 机器学习-RandomForest | 机器学习 | 空仓 | 空仓 | **空仓信号** | -0.05 | P(跌)=0.43 / P(平)=0.08 / P(涨)=0.49，置信不足保持观望 |
| **综合信号** | 组合 | 空头 | 空头 | **持仓不动信号** | **-0.72** | 趋势状态加权得分 -0.72，2/3 加权模型同向 → 维持 1 手空 |

> 2026-11-05（收盘确认版）同向综合信号亦为“持仓不动（空头）”，见 `output/reports/豆粕多模型信号日报_2026-11-05.*`。
> 四类信号在模型历史中均有出现：例如趋势/波段模型在 **2026-08-26** 给出过做多信号、趋势模型 **2026-11-03** 触发做空信号、
> 震荡模型 **2026-06-10** 给出做多信号；最近 10 个交易日以“空仓 / 持仓不动”为主（详见日报“信号历史”表）。

## 七、快速开始

```powershell
cd D:\Code\quant-platform\research\soybean_meal

# 0) 依赖（系统 Python 3.12；需 numpy/pandas/scikit-learn/xgboost/torch/matplotlib/openpyxl/pyyaml/akshare/pytest）
pip install -r requirements.txt

# 1) 首次：构建后复权主连（按需下载约 50 个合约缓存）
python scripts\build_continuous.py

# 2) 刷新行情（日线 + 跨品种 + 5 分钟线）
python scripts\refresh_data.py

# 3) 全模型回测（写 output/backtest/，约 1 分钟）
python scripts\run_backtest.py --no-refresh

# 4) 每日信号 + 中文日报（默认今天 14:45 盘中；可指定日期 / 时点）
python scripts\run_daily.py                      # 联网刷新 + 今天 14:45 盘中预览
python scripts\run_daily.py --date 2026-11-05 --no-refresh   # 历史复盘（收盘信号）
python scripts\run_daily.py --at 14:30 --intraday --no-refresh  # 历史盘中回放
python scripts\run_daily.py --no-report          # 只落盘 signals，不出报告

# 5) 一键串联：刷新 → 回测 → 日报
python scripts\run_all.py --no-refresh

# 6) 机器学习模型调参（可选；完整流程见 output/reports/机器学习模型调参报告.md）
python scripts\tune_ml.py --stage baseline --out output/tuning/tune_final.json
python scripts\report_ml_optimization.py

# 7) 基本面 P0 观察层（可选；只观察，不改四类信号）
python scripts\fetch_fundamentals.py               # 联网增量更新 → 快照 JSON + Markdown 仪表盘
python scripts\fetch_fundamentals.py --offline     # 只用本地缓存重建快照
python scripts\build_fundamentals_diagram.py       # 生成 docs/豆粕产业链与因子传导图.png
python scripts\build_fundamentals_html.py          # 生成 output/reports/豆粕基本面因子地图.html

# 8) 测试
python -m pytest tests -q
```

### 定时任务（工作日 14:45）

```powershell
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Action install   # 安装
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Action status    # 查看
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Action run       # 立即跑一次
powershell -ExecutionPolicy Bypass -File scripts\register_task.ps1 -Action remove    # 删除
```

> 计划任务仅在“工作日”触发，不区分节假日；节假日的 14:45 运行会退化为最近一个交易日的收盘信号并给出 warning。

## 八、输出文件

| 路径 | 内容 |
| --- | --- |
| `output/signals/latest.json` | 最新一次全部模型信号（meta/market/signals/composite/history/data_quality），机器可读 |
| `output/signals/YYYY-MM-DD.csv` | 当日各模型信号（模型、上期/目标持仓、四类信号、得分、理由） |
| `output/signals/history.csv` | 历史信号审计轨迹（按日期+模型去重追加） |
| `output/reports/豆粕多模型信号日报_YYYY-MM-DD.md/.html/.xlsx` | 中文日报；HTML 自包含（图表 base64 内嵌），Excel 含概览/信号明细/历史/绩效/图表/口径 |
| `output/figures/*.png` | 价格与多空状态图、样本外净值曲线、回撤曲线 |
| `output/reports/机器学习模型调参报告.md` | ML 调参 v2：标签/特征/超参搜索、准确率 before/after、复现命令 |
| `output/reports/机器学习模型调参图表看板.html` | ML 调参 v2 可视化看板（KPI + 5 张图 + 参数表，自包含 HTML） |
| `docs/豆粕基本面因子梳理.md`、`docs/fundamentals_feature_map.csv`、`docs/豆粕产业链与因子传导图.png` | 基本面输入→输出设计文档、39 个因子清单、传导图 |
| `output/reports/豆粕基本面因子地图.html` | 基本面网页看板（传导图 + 最新快照 + 可筛选因子表 + P0/P1/P2 路线图，自包含） |
| `output/reports/豆粕基本面仪表盘_YYYY-MM-DD.md` | 基本面 P0 观察层快照（最新值/历史分位/风险提示） |
| `output/tuning/fundamentals_snapshot.json` | 基本面快照机器可读文件（含 data_quality/errors，不参与信号） |
| `data/fundamentals/*.csv` | 基本面缓存（spot_complex 含 date/publish_date，日频 +1 天、周频 +7 天） |
| `output/backtest/<模型>/metrics.json、trades.csv、equity.csv` | 单模型回测明细 |
| `output/backtest/metrics.json、summary.csv/.xlsx` | 全模型 IS/OOS 指标汇总（日报表直接读它） |
| `output/tuning/rule_models.json、ml_models.json（v1）、ml_optimization_v2.json` | 参数标定记录（网格结果、最终参数、IS/OOS、ML 准确率优化 before/after） |
| `data/raw/M_continuous.csv、M_rolls.csv、contracts/*.csv` | 后复权主连、换月记录、合约日线缓存 |
| `data/cache/preds_ml_*.parquet` | ML walk-forward 预测缓存（指纹失效，日常运行复用） |

## 九、目录结构

```
research/soybean_meal/
├── config.yaml                  # 数据 / 合约 / 账户 / 模型参数 / 综合权重 / 报告配置
├── requirements.txt
├── docs/SPEC.md                 # 开发规范与接口契约
├── docs/豆粕基本面因子梳理.md    # 基本面输入→输出设计文档（39 因子/传导链/防未来函数）
├── docs/fundamentals_feature_map.csv、豆粕产业链与因子传导图.png
├── src/sm/
│   ├── signals.py               # 四类信号语义
│   ├── data.py                  # 行情读取/刷新/盘中合成
│   ├── continuous.py            # 自建后复权主连
│   ├── indicators.py            # 技术指标（无未来函数）
│   ├── backtest.py              # 期货逐日事件回测
│   ├── evaluate.py              # 绩效指标
│   ├── ml_features.py           # ML 特征/标签/walk-forward 引擎/缓存
│   ├── fundamentals.py          # 基本面抓取/缓存/因子/快照（P0 观察层，不改信号）
│   ├── ensemble.py              # 行情状态识别 + 加权投票
│   ├── models/                  # base + trend/swing/oscillation + ml_* + registry
│   ├── report.py                # Markdown/HTML/Excel + 图表
│   └── daily.py                 # 每日信号流水线
├── scripts/                     # 构建/刷新/回测/日报/定时任务 + tune_ml.py / report_ml_optimization.py（ML 调参）
├── scripts/fetch_fundamentals.py、build_fundamentals_diagram.py、build_fundamentals_html.py（基本面 P0）
├── tests/                       # 82 项测试（无未来函数、回测记账、信号语义、报告、ML 隔离、基本面）
├── output/                      # signals / reports（含 ML 调参与基本面看板）/ figures / backtest / tuning
├── data/                        # raw（主连+合约+跨品种+5m 缓存）/ cache（ML 预测）/ fundamentals（基本面缓存）
└── verify/                      # 独立验证脚本与报告
```

## 十、测试与验证

- `python -m pytest tests -q`：**82 项**测试通过（核心 18 + 综合 4 + 规则 28 + ML 15 + 报告 12 + 基本面 5），
  覆盖：指标无未来函数（截断重算一致）、回测记账恒等式（无费用时 PnL = 价差×乘数、T+1 执行、保证金拒绝、强平）、
  四类信号映射穷举、ML embargo 隔离与缓存失效、报告三格式与 JSON 字段、盘中合成与降级、
  基本面 publish_date 对齐/未来数据隔离/快照字段。
- 独立验证（`verify/verify_report.md`）：对数据质量、未来函数、回测指标复算、信号语义做交叉审计。
- `output/tuning/*.json` 记录每个模型的参数网格与最终选择，参数只按 IS 指标选，OOS 仅报告。

## 十一、策略平台接入（2026-11-07）

已注册进 `quant-platform` 策略平台（工作区 `backend/data/strategies/24-豆粕多模型综合信号 · M-ENSEMBLE/`，
策略记录在 `backend/data/quant.db`）：

| 项目 | 值 |
| --- | --- |
| 策略 ID / 名称 | **24** / 豆粕多模型综合信号 · M-ENSEMBLE |
| 市场 / 标的 / 周期 | futures / M0 / 1d |
| 平台版本 / 状态 | v1 / draft（可在平台 UI 手动启动） |
| 平台回测 | run **49**，2019-01-02 ~ 2026-11-05（1900 根） |
| 平台绩效 | 年化 **+3.02%** / 最大回撤 **-11.92%** / Sharpe 0.17 / 47 笔 |
| 研究口径对照 | 年化 +1.78% / 回撤 -8.46% / Sharpe 0.39 / 49 笔（固定 1 手 / 5 万本金） |
| 信号复现 | 平台策略 vs 研究综合信号：**2055 根逐日完全一致（0 mismatch）** |

- 平台单文件源码：`platform/strategy_soybean_meal_ensemble.py`（平台沙箱内只用 numpy/pandas/math，无 import）；
- 行情写入：`backend/data/store/futures/M0/1d.parquet`（研究比率后复权主连，source 标注 research）；
- 注册/回测脚本：`backend/scripts/register_meal_sugar_ensemble_strategies.py`（可重复执行、幂等）；
- 平台回测仓位按 `position_pct / margin_rate` 折算手数，与研究「固定 1 手 / 5 万本金」的绝对收益不可直接比较，
  方向、交易次数与信号序列一致；
- 4 个 ML 模型依赖 sklearn/torch，平台沙箱禁止 import，**暂未上平台**，仍在研究端输出观察信号；
- 注意：若平台行情同步任务用 akshare 原始主连覆盖 M0，历史复权值会被改写，需重跑注册脚本（或改用独立代码）以保持与研究口径一致。

## 十二、局限与风险（务必阅读）

1. **后复权价格**：历史价格按换月比率缩放，1 手固定手数回测的早期年份每手盈亏被等比缩小；绝对金额不可跨年比较。
2. **未模拟盘中触价止损**：风控全部体现在收盘信号里（次日开盘执行），遇到隔夜跳空/涨跌停时实际滑点可能大于回测。
3. **日频 + 收盘前决策**：豆粕有夜盘（21:00-23:00）与外盘（CBOT 大豆）影响，隔夜风险无法用日线回测完全刻画。
4. **1 手固定手数**：没有做按波动率/风险预算的动态仓位；实际交易需按账户规模调整手数与保证金。
5. **ML 模型样本外仍不稳定**：v2 调参后 OOS 方向命中率提升到 51.6%，但 SVM/RF 年化仍为负；当前仅作观察信号，不参与综合投票，不构成“模型有效”的结论。
6. **投资者适当性**：期货为杠杆交易，本系统仅为量化研究示例，不构成任何投资建议；实盘前请做仿真/小资金验证。
7. **数据源依赖**：新浪期货接口偶发限流/SSL 中断，脚本已做重试 + 本地缓存降级；跨品种数据为原始主连，ML 特征中已做异常收益清洗。
8. **基本面仍是 P0 观察层**：`data/fundamentals` 只有免费可得数据，交易所库存/仓单 ≠ 油厂商业库存，养殖利润按固定 120kg 体重估算，
   压榨“综合价值”未扣大豆成本与加工费；基差/价差分位仅约 1.5 年历史。基本面快照与报告**不参与任何信号计算**，
   在验证 OOS 增量（方向命中率或回撤）之前不会进入规则过滤/ML 特征。

## 十三、后续改进方向

- 引入更长的单合约/指数化数据与更高频（分钟级）执行模拟，刻画盘中触价止损；
- **基本面（P0 已落地观察层）**：下一步接入付费周度压榨/商业库存、USDA/CFTC、汇率/运费，构造 F1~F20 因子并做 IS/OOS 增量检验，
  通过后再作为规则过滤/ML 特征（路线图见 `docs/豆粕基本面因子梳理.md` 第 8 节）；
- 用组合层风险预算（波动率目标、最大回撤熔断）替代固定 1 手；
- 对综合信号做 walk-forward 权重学习，并持续跟踪 ML 模型样本外表现，转正后再赋权。

---

*本项目为 `quant-platform` 研究目录下的独立策略研究模块，不修改平台后端与前端代码。*
