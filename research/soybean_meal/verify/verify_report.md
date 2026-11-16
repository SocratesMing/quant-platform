# 豆粕（M）多模型日频信号系统 — 独立验证报告

> **结论：通过（PASS）** — 无 P0 阻断问题；2 个 P1（ML 缓存指纹、入场手续费重复扣减）均已由 Lead 修复并经本次独立复验通过；第一轮发现的其余 3 个 P2（末行 position、README 四类信号表述、收益显示舍入）与第二轮 Lead 在最终交付前修复的 5 项 P2/P3（日报告警去重、README 合约数/测试数/基准交易次数、backtest dead code）全部**复验通过**；当前仅余 4 项 P3 建议（展示/口径/性能），不影响信号与回测正确性。
>
> - 验证对象：`D:\Code\quant-platform\research\soybean_meal`（最终代码 + 最终重生成产物，2026-11-06 **13:37** 状态；第二轮复验记录见 §1.3）
> - 验证方：verifier（独立验证成员，全程未修改任何源码；仅写 `verify/` 与运行验证命令）
> - 验证环境：Windows + `C:\App\Python\Python312\python.exe`（Python 3.12.5；numpy 1.26.3 / pandas 2.2.0 / scikit-learn 1.9.0 / torch 2.5.1 / xgboost 3.3.0 / openpyxl / pytest）
> - 复算原则：**所有结论用独立脚本从数据与落盘 CSV/JSON 复算**，不直接采信 `sm.evaluate`/现有测试；修复前/修复后分别留存快照。
> - 数据快照：`M_continuous.csv` 2056 行，OHLCV SHA1 摘要 `a886a8f0de65ea23`（2018-05-16 ~ 2026-11-05）

---

## 0. 验证摘要

| 审计维度 | 判定 | 关键证据（详见对应章节） |
| --- | --- | --- |
| 1. 未来函数 | **通过** | 规则/ML 共 8 个模型在 3 个截断日全区间重算：target 差异 0、score 最大差 ≤2.2e-16；ML walk-forward 隔离恰为 horizon+embargo=11、违规 0；标准化器仅用训练集；标签/特征因果 |
| 2. 回测记账 | **通过** | 8 模型 × 3 区间 × 9 指标独立复算 **0 失配**；README §5 表格全对；T+1 执行违规 0；手工核对 9 笔交易 PnL 全对；费用/滑点/期末强平一致；记账恒等式误差 ≤0.035 元（≤逐笔取整容差） |
| 3. 数据质量 | **通过** | 2056 行无重复/乱序、0 个 \|日收益\|>8%/9%、最大 7.6377%（2022-02-07）；23 次换月与 `M_rolls.csv` 完全自洽（比率/gap 复算一致、链式 from→to、common_date=换月日）；后复权拼接与真实合约逐价核对误差 ≤1.62e-6；换月日/次日收益与旧/新合约真实收益差 0.0 |
| 4. 信号语义 | **通过** | 四类信号 9 种状态组合穷举正确；latest.json 8 个模型字段完整、action 与 current/target 一致；综合信号加权得分/同向数可复算；日报 md/CSV/JSON 三方一致（0 处不一致）；README 四类信号历史举例已核对为真 |
| 5. 可复现性 | **通过** | `pytest tests -q` → **77 passed**（39.58s）；`run_backtest.py --no-refresh` 冷启动 28.0s / 缓存命中 10.1s，重跑产物与交付快照**逐字节一致**（metrics/equity/trades/summary/benchmark）；`run_daily.py --date 2026-11-05 --no-refresh` 13.8s、默认盘中 35.0s，报告与快照仅 generated_at 时间戳不同 |
| 6. P0/P1 | **无 P0；2 个 P1 已修复并复验通过** | P1-01 缓存指纹不含行情数值；P1-02 入场手续费重复扣减；另有 8 项 P2/P3 已修复（见 §1.2/§1.3），剩余 4 项 P3 建议 |

---

## 1. 问题清单（定稿）

### 1.1 P1（已修复，Lead 修复，复验通过）

| 编号 | 问题 | 位置 | 修复前证据 | 修复后复验 |
| --- | --- | --- | --- | --- |
| **P1-01** | ML 预测缓存指纹只含「行数+首尾日期+参数+跨品种区间」，**不含行情数值**；同日期/同行数下重算后复权价或改 1 个价格会命中陈旧缓存 → 信号可能用旧预测 | `src/sm/ml_features.py::data_fingerprint` | 独立复现：仅把后半段价格 ×1.10（行数/日期/参数不变）指纹完全不变（碰撞 `collision=true`，指纹 `68535cb89de8caff`）；另发现 `data/cache/` 中曾出现 1740/1942 行截断数据缓存 | 已加 `_frame_digest`（`ml_features.py:349-356`）与 `data_digest`（`:395`），跨品种加 close 摘要（`:369`）。复验 `verify/output/fingerprint_reverify.json`：close+0.01 / open+1 / high+1 / volume+1 / hold+1 / 全价格×1.02 / 跨品种 close+0.01 **7 种改动全部改变指纹**；同内容副本指纹不变；旧碰撞场景不再碰撞；缓存与最后一次运行实际 df（2057 行盘中 df）逐模型**指纹自洽**（`verify/output/cache_selfcheck.json`，4/4 match） |
| **P1-02** | 回测**入场手续费被扣两次**：开仓 `realized -= fee` 后，平仓 `net = gross - entry_fee - exit_fee` 又扣一次 entry_fee，破坏「期末权益 = 本金 + Σ逐笔 pnl」恒等式 | `src/sm/backtest.py:161-183,202-207` | 修复前快照：8 模型 `equity[-1] - 50000 - Σtrades.pnl` 恒等式偏差 **0.80 ~ 3.76 元**（trend 0.822、ml_gbdt 3.761，恰为 Σ入场费）；修复前后权益差 0.76~3.79 元 | 已改为 `realized += gross - exit_fee`（`backtest.py:166`），逐笔 pnl 仍记双边费。复验：8 模型恒等式误差 **0.0047 ~ 0.0351 元**，均 ≤ `0.005×笔数`（trend 0.0275 < 容差 0.17；ml_gbdt 0.0288 < 0.675），全部 `ok`（`verify/output/backtest_audit.json::accounting_identity`）；指标变化 <2e-4，不影响任何结论 |

### 1.2 P2（第一轮已修复）

| 编号 | 问题 | 位置 | 复验 |
| --- | --- | --- | --- |
| **P2-01** | `output/backtest/*/equity.csv` 最后一根强制平仓后 `position` 列仍显示强平前仓位（如 -1），与 trades 的 `eod_close` 不一致 | `src/sm/backtest.py` 期末强平段 | 已加 `positions[-1] = 0`（`backtest.py:232`）。复验：8 模型 equity.csv 末行 position **全为 0**；需要强平的 6 个模型最后一笔均为末日 `eod_close`，期末已空仓的 2 个模型无强平（`last position zero: True / eod close OK: True`） |
| **P2-02** | README §6 原称「四类信号在最近 10 个交易日历史中均有出现」不实（最近 10 日只有空仓/做空/持仓不动） | `README.md:147-148` | 已改为历史举例。复验（重算规则模型逐日 target/action）：趋势 **2026-08-26 做多**、波段 **2026-08-26 做多**、趋势 **2026-11-03 做空**、震荡 **2026-06-10 做多**，4/4 与 README 一致；最近 10 日 76/80 条信号为「空仓/持仓不动」，表述成立 |
| **P2-03** | 日报「样本外收益」取 `DailySignal.to_dict` 中 `round(...,4)` 后的值再格式化，导致 ensemble OOS 收益真值 10.049% 显示成 10.1%（而 metrics.json 为 10.0%） | `src/sm/signals.py:150` | 已改 `round(v,6)`。复验：日报显示 10.1% == metrics.json 精确值格式化 10.1%（`display_rounding_consistency.consistent=true`） |

### 1.3 第二轮已修复（Lead 在最终交付前修复，2026-11-06 13:37 复验通过）

| 编号 | 级别 | 原问题（修复前证据） | 修复内容 | 本轮复验结果 |
| --- | --- | --- | --- | --- |
| **P2-04** | P2（展示→已修复） | 日报「数据质量与降级说明」重复展示同一条告警：11-06 报告「盘中成交量为估算值…」出现 **2 次**（`md.count=2`），因 `meta.warnings` 与 `data_quality.warnings` 为同一列表且在渲染时拼接 | `report.py:405-412` 用 `dict.fromkeys` 去重后再展示 | 重新生成后 11-06 md 该告警 **出现 1 次**（11-05 收盘版为 0 次，符合该次运行无告警）；`report_py_dedupe=true`（`verify/output/round2_recheck.json`） |
| **P2-05** | P2（文档→已修复） | README 多处称「26 个真实合约（M1905 ~ M2709）」，与实际 52 个缓存/24 个主力/M2701 不符 | README 改为「**按需下载的 52 个合约缓存（24 个先后担任主力，M1905 ~ M2701）**」并同步 §7/§8 下载说明 | 复验：`README.md:74` 新表述正确；`:81`/`:160` 为「约 50 个合约缓存」、`:205` 文件表改为「合约日线缓存」；全文已无「26 个真实合约」/「M2709」残留 |
| **P2-06** | P2（文档→已修复） | README 称「75 项测试通过（核心16+综合4+规则28+ML15+报告12）」，目录树称「80+ 项测试」，实际 77 passed | 改为「**77 项**（核心 18 + 综合 4 + 规则 28 + ML 15 + 报告 12）」+ 目录树同步 | 复验：`README.md:236` 分项之和 18+4+28+15+12=77；`:228` 目录树为 77；无 75/80+ 残留；`pytest tests -q` 本轮重跑 **77 passed（42.96s）** |
| **P2-07** | P2（文档数值→已修复） | README §5.1 买入持有「交易次数 1」与按 `exit_date` 归属口径复算的 IS=0/OOS=1 不符 | 改为 IS「**0\***」、OOS「**1\***」，并加脚注说明按 `exit_date` 归属 | 复验：`README.md:104` 含 0*、`:118` 含 1*、`:122` 脚注明确「平仓发生在 2026-11-05，按 exit_date 归属时 IS 内交易数为 0、OOS 为 1」 |
| **P3-01** | P3（数据→已说明） | 5 分钟缓存首个交易日 2026-10-16 仅 9 根 bar（14:20~15:00），历史回放会不完整 | README「每日流程」脚注补充说明 | 复验：`README.md:49` 已注明「5 分钟缓存只覆盖最近约 15 个交易日，且首日（2026-10-16）仅 14:20 之后 9 根 bar 不完整」 |
| **P3-03** | P3（代码整洁→已修复） | `backtest.py:159/225` 的 `equity_fee` 数组计算后从未使用（dead code） | 已删除 | 复验：全文件已无 `equity_fee` 引用；删除 dead code 后**行为不变**（仅用 trend 重跑回测：position 完全一致、equity 最大差 4.995e-5 = CSV 4 位小数舍入；`metrics.json` 无需重算） |

### 1.4 仍为建议（P3，未修复；不影响信号与回测正确性）

| 编号 | 级别 | 问题与证据 | 建议 |
| --- | --- | --- | --- |
| **P3-02** | P3（方法学） | 夏普/波动用**非复利**权益曲线的日 `pct_change` 计算（`evaluate.py:53-57`），与复利口径略有差异（已在 docstring 说明）；夏普对区间起点的选择敏感 | 维持现状即可；若对外发布可加一句口径说明 |
| **P3-04** | P3（展示） | 2026-11-05（历史复盘）日报的「数据质量」表列出的「5 分钟线最后时间 2026-11-06 11:30:00」等为**当前** 5 分钟缓存元信息，混入历史复盘报告，易误读 | 历史复盘报告可只展示日线数据质量，或注明 5m 信息仅供参考 |
| **P3-05** | P3（文档） | README §6 表格的「决策理由（节选）」是人工改写（插入空格/压缩），与 `latest.json` 原文不完全一致（已标注“节选”；**数值字段 cur/tgt/action/score 8/8 全部一致**） | 可保留；若要求逐字一致则改为引用原文 |
| **P3-06** | P3（性能） | ML 预测缓存按「完整 df 指纹」失效：一次 `run_backtest`（日线 2056 行）与一次盘中 `run_daily`（2057 行）交替运行会互相使缓存失效 → 每次额外重训约 18 秒（正确性不受影响） | 若在意日常耗时，可对「日线收盘 df 是否可由盘中 df 去掉当日 provisional bar 得到」单独维护缓存层级 |

---

## 2. 验证环境、基线与方法

### 2.1 交付快照（审计冻结，避免并发干扰）

审计期间 Lead 仍在修复/重生成，因此验证使用**不可变快照** + **独立临时缓存目录**（`verify/tmp_mlcache`），最终复验在 Lead 最终重生成（13:09~13:11）之后进行：

| 快照 | 内容 |
| --- | --- |
| `verify/baseline/final/` | Lead 最终交付的 `output/backtest`、`output/signals`、`output/reports`、`output/figures` 与 `README` |
| `verify/baseline/metrics_before.json` 等 | 修复前（12:46 版本）的 metrics/latest/日报快照，用于证明 P1/P2 修复前后差异 |
| `verify/baseline/M_continuous_snapshot.csv` | 主连数据快照（OHLCV SHA1 摘要 `a886a8f0de65ea23`） |
| `verify/baseline/bt_snapshot_v1/` | 修复前逐模型 equity/trades 快照 |

最终复验后，交付目录被本次可复现性运行重生成；与 Lead 快照比对结果：除 `generated_at` 时间戳外**完全一致**（见 §3.5）。

**第二轮复验（2026-11-06 13:32~13:37）**：Lead 在最终交付前又修复 5 项 P2/P3（日报告警去重、README 合约数/测试数/基准交易次数、backtest dead code）并重生成两份日报与 README。本轮以最新产物复核（`verify/output/round2_recheck.json`）：`latest.json` 信号内容与第一轮快照除时间戳外**完全一致**（无漂移）、11-06 日报告警由 2 次降为 1 次、README 声明全部更新；回测 `metrics.json` 未重算（dead code 删除后仅用 trend 复跑验证 position 完全一致、equity 差 4.995e-5 仅为 CSV 舍入），PASS 结论不变。详见 §1.3。

### 2.2 独立复算脚本（全部在 `verify/scripts/`，只读源码/数据，输出到 `verify/output/`）

| 脚本 | 作用 |
| --- | --- |
| `data_audit.py`、`data_audit_extra.py` | 主连连续性/换月/覆盖/5m 合成审计、合约数量与 README 声明核对 |
| `splice_audit.py` | 后复权拼接一致性：逐段用真实合约价格 × 累计比率因子复算主连 |
| `ff_audit.py` | 未来函数：特征/标签因果、walk-forward 索引不变量、标准化器拟合范围、3 个截断日全历史重算 |
| `backtest_audit.py` | 从落盘 equity.csv/trades.csv 独立复算 8 模型 × IS/OOS/全样本指标；T+1、费用滑点、期末强平、记账恒等式、手工核对交易 |
| `signal_audit.py` | 四类信号穷举、latest.json 字段/一致性、综合信号复算、日报 md/CSV/JSON 三方一致性、README 样例核对 |
| `fingerprint_reverify.py`、`cache_selfcheck.py` | P1-01 修复复验（指纹敏感性/缓存自洽） |
| `round2_recheck.py` | 第二轮复验：日报去重、README 声明、dead code 删除后行为不变、产物无漂移 |
| `repro_compare.py`、`repro_daily_compare.py` | 可复现性：重跑产物 vs 交付快照 |
| `final_facts.py`、`dump_metrics.py` 等 | 汇总最终证据数值 |

复算命令（项目根目录 `research/soybean_meal` 下）：

```powershell
C:\App\Python\Python312\python.exe verify\scripts\data_audit.py
C:\App\Python\Python312\python.exe verify\scripts\splice_audit.py
C:\App\Python\Python312\python.exe verify\scripts\ff_audit.py
C:\App\Python\Python312\python.exe verify\scripts\backtest_audit.py
C:\App\Python\Python312\python.exe verify\scripts\signal_audit.py
C:\App\Python\Python312\python.exe verify\scripts\fingerprint_reverify.py
C:\App\Python\Python312\python.exe -m pytest tests -q
C:\App\Python\Python312\python.exe scripts\run_backtest.py --no-refresh
C:\App\Python\Python312\python.exe scripts\run_daily.py --date 2026-11-05 --no-refresh
C:\App\Python\Python312\python.exe scripts\run_daily.py --no-refresh
```

---

## 3. 逐项审计结果

### 3.1 未来函数审计（PASS）

#### (1) 静态审查（规则 + ML + 特征/标签）

- 指标库全部「以当根为右端点」：`indicators.py:27-202`；唐奇安通道 `shift(1)` 排除当根（`:146-151`）；`EMA/ATR/ADX/RSI` 用 `ewm(adjust=False)`；无中心化窗口。
- 规则模型状态机逐行核对：`trend.py:136-228`、`swing.py:121-219`、`oscillation.py:119-224`、`ensemble.py:127-174` 只读 `i` 及之前的数据；`target[t]` 为当日收盘后目标，次日开盘执行。
- ML 特征 `ml_features.py:178-261` 全部为因果滚动/`shift(1)`（`gap_1` 用 `shift(1)` 的前收）；跨品种 `_cross_features` 用左连接 + `ffill(limit=3)`（`:140-172`），不回填未来。
- 唯一 `shift(-n)` 在 `build_labels`（`:306`，5 日远期收益），只在训练集调用；预测路径（`ml_targets`）不调用标签。
- 标签归一化 `ref=ATR% 过去 250 日滚动中位数`（`:308-313`）只用过去数据。

#### (2) 动态截断重算（核心证据）

方法：把日线分别截断到 **2022-06-30 / 2024-01-31 / 2026-06-30** 后重跑 8 个模型（ML 关闭缓存重训），与全量运行的 target 逐日比对。

| 截断日 | 重叠行数 | 规则 3 模型 target 差异 | 综合信号 target 差异 | 4 个 ML target 差异 | 全区间 score 最大差 |
| --- | ---: | :---: | :---: | :---: | ---: |
| 2022-06-30 | 1002 | 0 / 0 / 0 | 0 | 0 / 0 / 0 / 0 | **0.0**（ML 最大 2.2e-16，float64 舍入） |
| 2024-01-31 | 1391 | 0 / 0 / 0 | 0 | 0 / 0 / 0 / 0 | **0.0**（ML 最大 1.1e-16） |
| 2026-06-30 | 1970 | 0 / 0 / 0 | 0 | 0 / 0 / 0 / 0 | **0.0**（ML 最大 1.1e-16） |

另外单独核对了「截断日前最后 20 个交易日」窗口：8 个模型 target 差异全部为 **0**，reason 文本也 0 处不同（规则模型）。证据：`verify/output/ff_audit.json::truncation_*`、`truncation_full_overlap`。

- 补充：特征在截断重叠区间的因果性核对：45 特征 × 1002/1391/1970 行 = 45090 / 62595 / 88650 个单元格，**0 个差异，最大差 0.0**（任何依赖未来行的特征都会在此暴露）。

#### (3) walk-forward 训练隔离不变量

用 instrument 包装每个 ML 模型的 `_fit_predict`，记录每个重训块传入的 `train_idx / pred_idx`：

| 模型 | 重训块数 | retrain_days | horizon+embargo | 首个块 max(train_idx) / min(pred_idx) | 隔离违规 |
| --- | ---: | ---: | ---: | --- | :---: |
| ml_svm | 22 | 63 | 11 | 659 / 670（间隔恰 11） | **0** |
| ml_gbdt | 22 | 63 | 11 | 659 / 670 | **0** |
| ml_rf | 22 | 63 | 11 | 659 / 670 | **0** |
| ml_lstm | 11 | 126 | 11 | 759 / 770（间隔恰 11） | **0** |

即每个预测块满足 `max(train_idx) <= min(pred_idx) - horizon - embargo`（`ml_features.py:559`：`te = t0 - horizon - embargo`）。未预测行 score=0、状态机保持空仓（`:577-582`）。

#### (4) 标准化器只用训练集

对 `ml_svm` / `ml_lstm` 的 `StandardScaler` 打桩，记录每次 `fit` 的样本数与均值，并与当次 `_fit_predict` 的 `X[train_idx]` 比对：

- svm：22 次 fit，拟合样本数 == `len(train_idx)` == 250，拟合均值与训练集均值最大差 **0.0**；
- lstm：11 次 fit，样本数 == 300，均值差 **0.0**。
- 结论：标准化器从未接触预测集（`ml_svm.py:54`、`ml_lstm.py:98`）。

#### (5) 标签构造

独立按文档公式复算 `build_labels`：2051 个有效标签 **0 个错配**；末尾 `horizon=5` 根为 NaN；标签分布 {-1:831, 0:295, +1:925}；`fwd[t]=close[t+5]/close[t]-1` 明确为 shift(-5)（仅训练）。证据：`ff_audit.json::label_formula_check`。

#### (6) 综合信号与 ML 权重

综合信号配置中 ML 权重为 0（`config.yaml:137-161`）。验证「生产 ensemble（含 7 子模型）」与「仅 3 个规则模型的 ensemble」在**全历史**上 target 差异 0、score 最大差 0.0 —— 证明 ML 权重为 0 时确实不影响综合信号，也说明 §3.1(2) 中 ensemble 用规则三模型做截断重算与生产口径等价。

**结论：未发现任何未来函数（0 处）。**

---

### 3.2 回测审计（PASS）

#### (1) 指标独立复算（0 失配）

从 `output/backtest/<模型>/equity.csv` + `trades.csv` 独立实现区间收益/年化/最大回撤/夏普/卡玛/胜率/盈亏比/交易次数/持仓占比/费用（不调用 `sm.evaluate`），与 `metrics.json` 比对（相对误差 1e-3）：

- **8 模型 × 3 区间（全样本/IS/OOS）× 9 指标 = 216 项，0 失配**；bars/start/end/base_equity/end_equity/fees 也全部一致（`verify/output/backtest_audit.json::models.*.metrics_compare`）。
- 最终 OOS 指标（摘要，详见附录 A）：综合信号 年化 **+2.63%**、最大回撤 **-8.46%**、夏普 **0.51**、Calmar 0.31、23 笔、胜率 47.8%、盈亏比 1.89；波段模型 年化 +3.36%、回撤 -11.59%、夏普 0.55；trend 年化 +0.32%；4 个 ML 模型 OOS 年化 -0.49% ~ -1.92%。

#### (2) README §5 表格核对

- §5.1 IS 表 8 个模型 × 7 列（年化/回撤/夏普/卡玛/交易/胜率/盈亏比）全部在舍入容差内一致；
- §5.2 OOS 表同上全部一致；全样本综合信号 README 写「年化 +1.8%、回撤 -8.5%、夏普 0.39、Calmar 0.21、49 笔、持仓 25%」，实测 **+1.78% / -8.46% / 0.39 / 0.21 / 49 / 25.3%**，一致。
- 发现 §5.1 基准（买入持有）交易次数 1 与复算 0 不一致（见 P2-07，仅文档数值；第二轮已修复：README 改为 0*/1* 并加 exit_date 归属脚注）。

#### (3) T+1 执行（不可当日成交）

用模型重算 target 与落盘 position 对照：7 个模型（trend/swing/oscillation/4×ML）共 **812 次**调仓中，**「当日信号当日成交」违规 = 0**；5 处 position 变化与「昨日 target」不符的全部是 **2026-11-05 期末强制平仓**（position→0，属设计），无偷价。另单独核对综合信号：102 次调仓，唯一 position≠desired 的行为同样是 2026-11-05 期末强平（`verify/output/ensemble_t1.json`）。执行逻辑见 `backtest.py:187`（`desired = tgt[i-1]`，次日开盘 `o[i]` 成交）。

#### (4) 费用 / 滑点

- 手续费 1e-6/边 + 滑点 0.5 跳/边：手工核对 trend / swing / ensemble 各 3 笔共 **9 笔交易**：入场价 = 当日开盘 ± 0.5 元，离场价 = 开盘/收盘 ∓ 0.5 元（末日强平用收盘价），`pnl = (exit-entry)×10×方向 - 双边费用` —— 9/9 的入场价/离场价/PnL 全部吻合（价格 2 位小数舍入下误差 <0.06 元）。样例：
  - trend 2018-07-31 → 2018-08-24：entry=1685.80（=open+0.5，1685.3037→1685.80）、exit=1629.87（=open-0.5）、PnL=-569.33（复算 -569.327）；
  - ensemble 2018-11-27 → 2018-12-25：entry=1529.00、exit=1538.32、PnL=+320.98（复算 320.981）；
  - swing 2018-08-09 → 2018-08-24：entry=1701.78、exit=1626.87、PnL=-729.13（复算 -729.126）。

#### (5) 记账恒等式（含 P1-02 修复复验）

`期末权益 == 初始本金 50000 + Σtrades.pnl`（逐笔 pnl 按分取整，容差 0.005×笔数）：

| 模型 | 修复前偏差(元) | 修复后偏差(元) | 容差(元) | 判定 |
| --- | ---: | ---: | ---: | :---: |
| trend | 0.822 | **0.0275** | 0.17 | OK |
| swing | 1.499 | 0.0255 | 0.30 | OK |
| oscillation | 0.802 | 0.0351 | 0.155 | OK |
| ml_svm | 2.232 | 0.0290 | 0.39 | OK |
| ml_lstm | 1.589 | 0.0178 | 0.28 | OK |
| ml_gbdt | 3.761 | 0.0288 | 0.675 | OK |
| ml_rf | 1.219 | 0.0047 | 0.22 | OK |
| ensemble | 1.248 | 0.0060 | 0.255 | OK |

修复后权益增量（0.76~3.79 元）恰等于修复前被重复扣掉的 Σ入场费，与 P1-02 一致。

#### (6) 期末强平与末行 position（P2-01 复验）

- 8 个模型 `equity.csv` 末行 `position` **全部为 0**；
- 末日仍有持仓的 6 个模型（trend/swing/ml_svm/ml_gbdt/ml_rf/ensemble）最后一笔交易均为 `exit_date=2026-11-05`、`reason=eod_close`；期末已自然空仓的 oscillation/ml_lstm 无强平记录（正确）；
- 逐日盯市恒等式（无调仓日 `Δequity == position×Δclose×10`）最大残差 **0.001 元**（仅 CSV 4 位小数舍入）；`peak`/`drawdown` 列与权益序列自洽（最大误差 <1e-6）。

**结论：回测记账、T+1 执行、费用滑点、期末强平均正确；P1-02/P2-01 修复复验通过。**

---

### 3.3 数据审计（PASS）

#### (1) `data/raw/M_continuous.csv` 连续性

- 2056 行，**2018-05-16 ~ 2026-11-05**；日期唯一、严格升序、无重复；
- **|日收益| > 8% 的行数 = 0，> 9% 的行数 = 0**；最大单日收益 **+7.6377%**（2022-02-07，春节后真实大涨，与 README 一致）；
- OHLC 合法（high≥max(open,close)、low≤min(open,close)）违规 0 行；价格均为正；
- 日历缺口最大 11 天（2020-02-03/2023-10-09/2024-02-19/2026-02-24，均为春节/国庆长假）；与 52 个真实合约缓存中出现过的交易日并集比对，**缺失 0 天**。

#### (2) 换月记录自洽

- `M_rolls.csv` **23 行**，与主连 `main_contract` 的 23 次变更、23 个 `roll=1` 标记**一一对应**；
- 每条换月记录用合约缓存复算：`ratio = close_new/close_old`、`gap = close_new-close_old` 与记录值**全部一致**（ratio 差 <1e-5，gap 差 <0.05 元）；`common_date == 换月日` 且 `from/to` 链式连续（M1905→M1909→…→M2701）。

#### (3) 后复权拼接一致性（关键）

独立重建后复权因子：最新段=1，向历史逐段乘以后续换月 ratio，逐段与真实合约收盘价比对：

- 24 个主力段、全部 2056 行：`M_continuous.close == 真实合约 close × 累计比率因子`，**最大相对误差 1.62e-6**（CSV 舍入）；
- 换月日：主连收益 == **旧合约**当日真实收益（最大差 **0.0**）；次日收益 == **新合约**真实收益（最大差 **0.0**）→ 无任何人为换月跳空，与 README「比率后复权、收益率连续」完全一致（`verify/output/splice_audit.json`）。

#### (4) 跨品种数据

A0/Y0/B0：5311 / 5057 / 4516 行，无重复日期，均到 2026-11-05；|日收益|>8% 的异常点 36 / 1 / 36 个（绝大多数在 2005-2018 危机期），`ml_features.clean_cross` 在特征计算前做收益异常清洗（把异常日 close 置为前值后 ffill，因果）。

#### (5) 盘中 5 分钟合成 bar 与日线收盘差异

- `M0_5m_cache.csv`：1023 行，覆盖 **2026-10-16 14:20 ~ 2026-11-06 11:30**；
- 对 14 个有完整日盘的交易日，14:45 合成 bar 收盘 vs 当日日线收盘：最大差 **0.2775%（9 元/吨）**，典型 ±0.1%~0.2%；因 14:45 后仍有 15 分钟交易，属正常差异；
- **报告口径标记齐全**：11-06 盘中报告有 `🟡 盘中预览`、`数据截止 2026-11-06 11:30`、`data_mode=intraday`、`provisional=true`、成交量估算告警；11-05 收盘报告有 `🟢 收盘信号`、`数据截止 2026-11-05 15:00`。5 分钟首日仅 9 根 bar 的问题见 P3-01。

#### (6) README 数据声明

「无 |日收益|>8% 的异常跳空」「2018-05-16 ~ 最新」「2056+ 根日线」「仅 2022-02-07 真实大涨 7.6%」**全部为真**；原「26 个真实合约（M1905~M2709）」表述过时（实际 52 个缓存/24 个主力/M2701），**第二轮已修复**（见 P2-05）。

**结论：数据质量与数据构造无缺陷。**

---

### 3.4 信号语义审计（PASS）

#### (1) 四类信号映射穷举

`action_from_positions`（`signals.py:59-67`）9 种 `(current,target)` 组合与 README §1 定义逐项一致：`1→1`/`-1→-1`=HOLD、`1→0`/`0→0`/`-1→0`=FLAT、`0→1`/`-1→1`=LONG、`1→-1`/`0→-1`=SHORT；`position_from_score` 在 ±threshold 边界行为正确（0.35→+1，0.3499→0，-0.35→-1）。

#### (2) `output/signals/latest.json`（2026-11-06 盘中）

- 顶层 8 个字段齐全（schema_version/meta/market/signals/composite/history/data_quality/disclaimer）；
- 8 个模型 × 19 个必需字段**无缺失**；`action` 与 `(current,target)` 一致 8/8；`action_cn`/`action_en` 正确；score∈[-1,1]；reason 非空；position∈{-1,0,1}；
- meta：`signal_date=2026-11-06`、`provisional=true`、`data_cutoff=2026-11-06 11:30`、`model_count=8`、`models_missing=[]`；
- data_quality：daily 2056 行（2018-05-16~2026-11-05）、intraday 1023 行/最后 2026-11-06 11:30、`volume_estimated=true`。

#### (3) 综合信号可复算

`composite.target_position = -1`、`weighted_score=-0.7218`：

- 手工按趋势权重（trend 0.45 / swing 0.40 / oscillation 0.15）复算加权得分 = **-0.72177**，与 JSON 一致；
- 同向数 2/3（trend、swing 均 target=-1；oscillation=0），与 `same_direction=2, model_count=3` 一致；
- threshold=0.35、weighted_models=[trend,swing,oscillation]、action=持仓不动信号 与 ensemble 信号一致；解读文案中的得分与同向数均正确。

#### (4) 历史轨迹一致性

latest.json `history`：80 行 = 8 模型 × 最近 10 个交易日（2026-10-26 ~ 11-06）：

- 每个模型「当日 current_position == 上一交易日 target」72/72 通过；
- 每行 action 与 (current,target) 映射一致 80/80；
- 最新一根 history 与 signals 区完全一致 8/8。

#### (5) 日报三格式与 JSON/CSV 一致

- 2026-11-06 md：`🟡 盘中预览` 徽标、数据截止 11:30、模型明细表 8/8 行（上期/目标/信号/得分）与 latest.json 一致；历史表 80 个单元格 0 不符；绩效表 8/8 行与 metrics.json 一致；
- 2026-11-05 md（收盘复盘）：`🟢 收盘信号`、截止 15:00，明细表 8/8 与 `2026-11-05.csv` 一致；
- CSV：两日各 8 行 × 19 列，列名齐全、无 NaN；`history.csv` 16 行（2 日 × 8 模型）无重复；
- HTML 自包含（base64 PNG 内嵌，文件约 845 KB）、Excel 6 个 sheet（概览/信号明细/信号历史/绩效/图表/口径说明）、两日各 3 张图存在且非空。

#### (6) README 样例与四类信号示例

- README §6 表格 8 行：上期持仓/目标持仓/信号/方向得分 **8/8 全部与 latest.json 一致**（决策理由列为人工“节选”改写，见 P3-05）；
- README §6 新增的四类信号历史举例（P2-02 修复）经重算规则模型逐日 target 验证 **4/4 为真**：趋势/波段 2026-08-26 做多、趋势 2026-11-03 做空、震荡 2026-06-10 做多；最近 10 日 76/80 为「空仓/持仓不动」。

**结论：四类信号语义、JSON/日报/CSV 三方一致，无错标。**

---

### 3.5 可复现性（PASS）

#### (1) 测试

```
python -m pytest tests -q  →  77 passed, 1 warning in 39.58s
```
（新增 2 项回归测试：`test_backtest_fee_accounting_identity`、`test_ml_cache_fingerprint_sensitive_to_price_values`；README 原写 75 项，第二轮已同步为 77 项，见 P2-06）

#### (2) 回测全量重跑：`python scripts/run_backtest.py --no-refresh`

| 运行 | 耗时 | 结果 |
| --- | ---: | --- |
| 冷启动（ML 缓存因 df 窗口切换失效，需重训） | **28.0 s** | 正常输出 8 模型 metrics/equity/trades + summary + benchmark |
| 缓存命中（连续第二次） | **10.1 s** | 同上 |

与 Lead 最终交付快照逐项比对（`verify/output/repro_backtest.json`）：

- `metrics.json`：8 模型 × 3 区间全部指标 **完全一致**（diff < 1e-9，多数为 0）；
- 逐模型 `equity.csv`：列/行/position/equity **完全一致**（最大权益差 <1e-9）；
- 逐模型 `trades.csv`、`summary.csv`、`buy_and_hold.json` **完全一致**。
- 重跑后 `data/cache/preds_ml_*.parquet` 恢复为 2056 行全量数据、指纹与期望一致。

#### (3) 日报复盘：`python scripts/run_daily.py --date 2026-11-05 --no-refresh`

- 耗时 **13.8 s**（内部计时 11.9 s），成功生成 md/html/xlsx + 3 张图；
- 与交付快照比对：md 在归一化 generated_at 后**逐字符一致**（6241 chars）；`2026-11-05.csv` 非数值列完全一致、数值列最大差 **0.0**；
- 该次运行产出的 latest.json：`signal_date=2026-11-05, provisional=false, data_mode=daily_close, data_cutoff=2026-11-05 15:00`。

#### (4) 默认盘中运行：`python scripts/run_daily.py --no-refresh`（今天=2026-11-06，14:45 前用 11:30 最后一根 5m）

- 耗时 **35.0 s**（内部计时 31.9 s；含 ML 缓存从 2056→2057 行 df 的切换重训）；
- 与交付快照比对：`latest.json` 去掉 generated_at 后**完全相等**；11-06 md 归一化时间戳后**逐字符一致**（6383 chars）；三格式 + 3 图 + history.csv 均正常（16 行无重复，html 自包含，xlsx 6 sheet）。

补充说明：本次可复现性运行重生成后的交付目录与 Lead 快照内容一致（仅 `generated_at` 时间戳不同），验证结束后交付目录保持为最新一次运行（2026-11-06 盘中）状态。

**结论：测试、回测、日报三条命令均可复现，无异常、无回归。**

---

## 4. 局限与说明

1. 本次为**离线验证**（`--no-refresh`），未验证新浪/akshare 线上接口的实时可用性与限流行为；数据刷新链路的健壮性（重试/降级）只做了代码审查。
2. 参数标定的**历史过程**无法完整重放；可审计的是产物与代码：`output/tuning/rule_models.json` 中每个模型 top-5 按 **IS 夏普降序**排列（valid=IS 交易次数≥10），final_params == top1，OOS 排序无规律（未参与选参）；`ml_models.json` 记录「阈值/训练窗口只按 IS 校准」，代码层无任何 OOS 驱动的参数调整路径。
3. 截断重算只选取了 3 个日期（IS 中段、OOS 中段、近端），未做全历史逐日嵌套重算（ML 全量重训成本高）；但 3 个切点覆盖了 8 个模型 + 跨 IS/OOS，且特征层做了全区间 20 万+ 单元格比对。
4. 后复权比率因子在每次换月时使用换月日（含之后）的价格重算整段历史（尺度常量）；对收益率与尺度不变特征无实质影响，但**绝对价格会随未来换月变化**，README 已说明该口径，跨年绝对盈亏不可比。
5. ML 预测缓存按完整 df 指纹失效，日线/盘中交替运行会重复训练（P3-06，性能问题，不影响正确性）。
6. 5 分钟缓存仅约 15 个交易日，且首日不完整（P3-01），盘中回放能力受数据源限制；该限制已由 Lead 补充进 README「每日流程」脚注。

---

## 5. 最终判定

**通过（PASS）**：系统在**未来函数、回测记账、数据质量、信号语义、可复现性**五个方面均通过独立复算验证；无 P0 阻断问题。审计发现并已修复 **2 个 P1**（缓存指纹、入场费重复扣减）+ **3 个 P2**（末行 position、README 四类信号表述、收益显示舍入）+ **第二轮 5 项 P2/P3**（日报告警去重、README 合约数、README 测试数、基准交易次数、backtest dead code）与 **P3-01 说明补充**，全部经复验通过；当前仅余 **4 项 P3 建议**（夏普口径说明、历史复盘报告的 5m 元信息、README 理由栏节选、ML 缓存交替重训性能），均为文档/展示/性能层面，不改变任何信号、回测指标与结论。最终交付状态为 2026-11-06 盘中（`latest.json` signal_date=2026-11-06、provisional=true、data_cutoff=11:30），`pytest` 77 passed，两轮日报/信号/回测产物与快照一致。

> 附：全部原始与汇总证据见 `verify/output/`（JSON 复算结果）、`verify/scripts/`（独立复算脚本）、`verify/baseline/`（修复前后交付快照）。

---

## 附录 A：样本外（2023-01-02 ~ 2026-11-05）最终指标（来自 `output/backtest/metrics.json`，已独立复算一致）

| 模型 | 年化 | 最大回撤 | 夏普 | 卡玛 | 交易次数 | 胜率 | 盈亏比 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 趋势模型 | +0.32% | -12.42% | 0.08 | 0.03 | 19 | 36.8% | 1.38 |
| 波段模型 | +3.36% | -11.59% | 0.55 | 0.29 | 29 | 48.3% | 1.69 |
| 震荡模型 | -0.09% | -2.44% | -0.03 | -0.04 | 17 | 52.9% | 0.95 |
| SVM | -1.68% | -24.81% | -0.13 | -0.07 | 53 | 49.1% | 0.91 |
| LSTM | -1.92% | -19.73% | -0.21 | -0.10 | 40 | 47.5% | 0.81 |
| XGBoost | -0.95% | -16.74% | -0.08 | -0.06 | 89 | 51.7% | 0.91 |
| RandomForest | -0.49% | -11.42% | -0.04 | -0.04 | 29 | 48.3% | 0.98 |
| **综合信号** | **+2.63%** | **-8.46%** | **0.51** | **0.31** | 23 | 47.8% | 1.89 |
| 买入持有（基准） | +0.32% | -13.68% | 0.08 | 0.02 | 1 | — | — |

全样本综合信号：年化 +1.78%、最大回撤 -8.46%、夏普 0.39、Calmar 0.21、49 笔、持仓占比 25.3%（与 README 一致）。

## 附录 B：关键复算产物

| 文件 | 内容 |
| --- | --- |
| `verify/output/data_audit.json` | 主连/换月/5m/跨品种数据审计原始结果 |
| `verify/output/splice_audit.json` | 后复权拼接逐段一致性（24 段、2056 行） |
| `verify/output/ff_audit.json` | 未来函数审计全部原始数据（截断重算/walk-forward/标准化器/标签/特征） |
| `verify/output/backtest_audit.json` | 8 模型指标复算、T+1、手工交易、记账恒等式、README 对照 |
| `verify/output/signal_audit.json` | 信号语义/JSON/日报/CSV 一致性全部明细 |
| `verify/output/fingerprint_reverify.json`、`cache_selfcheck.json` | P1-01 修复复验 |
| `verify/output/repro_backtest.json`、`repro_daily.json` | 可复现性对比结果 |
| `verify/output/final_facts.json` | 最终状态证据（缓存/声明/基准/盘中标记） |
| `verify/output/round2_recheck.json` | 第二轮复验：5 项 P2/P3 修复 + P3-01 说明的逐项确认结果 |
| `verify/baseline/final/` | Lead 最终交付快照（对比基准） |
