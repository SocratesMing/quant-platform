# 机器学习模型准确率优化 v2 — 针对性独立复验

> **结论：通过（PASS）** — 本次 v2 改动的 6 个复验点全部通过：**调参协议无 OOS 选参**、配置与调参产物一致且已生效、准确率可独立复算（与报告差 ≤0.05pp，容差 0.5pp）、未来函数约束在 horizon 10 下保持（隔离恰 16 日、3 个截断日 target 0 差异）、可复现（pytest 77 passed / 回测与日报重跑一致 / LSTM 确定性）、综合信号与 v1 完全一致。
> 另发现 **3 项 P2**（2 项文档/报告一致性 + 1 项协议说明）+ **2 项 P3**（文案/默认值建议）。**无 P0、无 P1。**
>
> - 验证对象：`D:\Code\quant-platform\research\soybean_meal` ML v2（2026-11-06 16:00 状态）
> - 验证方：verifier（独立验证，仅写 `verify/`，未改源码）
> - 环境：`C:\App\Python\Python312\python.exe`（3.12.5；sklearn 1.9.0 / torch 2.5.1 / xgboost 3.3.0）
> - 数据：`M_continuous.csv` 2056 行（2018-05-16 ~ 2026-11-05），特征 45 维（v2 生产子集 12 维 momentum）
> - 复算产物：`verify/output/mlv2_ff_acc.json`（准确率/walk-forward/截断/LSTM 确定性）、`verify/output/mlv2_protocol.json`（协议/配置/网格/v1 阈值/ensemble/日报）、`verify/baseline/mlv2/`（复验前产物快照）

---

## 1. 复验点 1：调参协议无 OOS 泄漏（PASS，无 P0）

**代码静态审计**（`scripts/tune_ml.py`，697 行）：

| 选择环节 | 排序/选择键 | 只用 val？ |
| --- | --- | :---: |
| `stage_label` / `stage_baseline` 排序 | `records.sort(key=select_score)`（:473/:534）；`max(records, key=select_score)`（:434） | ✅ `select_score` 只读 `rec["val"]`（:401-413：val 的方向命中率/平衡准确率/覆盖度/夏普/交易数） |
| `stage_label_cross` 排序 | `sort(key=r["cross_score"])`（:372） | ✅ `cross_score` 只由 `avg_val_*` 组成（:346-366） |
| `stage_thresholds` 排序 | `sort(key=r["score"])`（:601） | ✅ score = `0.70×(val hit-0.5)×10 + 0.20×min(val cov) + 0.10×val sharpe`（:586-594） |
| `stage_model_grid` 排序 | `sort(key=select_score)`（:534） | ✅ 同 select_score（val） |
| `stage_eval_params` | 不排序、不选参（给定 JSON 仅评估；:611-635） | ✅ |

- 全文件 **15 处 `oos`** 逐行审计：全部用于「计算 OOS 指标 / 写入 JSON / 打印日志」，**未出现在任何 sort key、max/min 或条件判断中**（`mlv2_protocol.json::protocol_static.oos_possible_selection_lines = []`）。
- 窗口定义正确：选择窗 `TUNE_START=2021-02-18 ~ TUNE_END=2022-12-31`；OOS `2023-01-02~` 只报告。
- **协议注意（P2 级说明，非 P0）**：调参报告 §6 写「搜索了 108 组阈值，但 IS 上的激进最优在 OOS 明显过拟合，因此最终沿用 v1 保守阈值」。即 **OOS 被用于“否决”IS 最优候选**；由于最终采用的阈值全部来自 v1 既有值（先验），**没有任何 OOS 选出的参数被采纳**，故不构成“用 OOS 选参”→ 不定 P0。但严格协议下该决策应在看 OOS 前预先固定（或只以 IS 稳定性/规则决定），建议在报告/README 注明“OOS 仅作事后稳健性观察，未参与任何参数采纳”。

## 2. 复验点 2：配置一致性（PASS，无“调参结果未生效”）

对比 4 条链路：`config.yaml models.ml_*` ↔ `build_models()` 生效参数（= config 覆盖 DEFAULT_PARAMS）↔ `output/tuning/params_final_v2.json` ↔ `output/tuning/tune_final.json records[].params`：

| 模型 | 差异字段数 | 说明 |
| --- | :---: | --- |
| ml_svm | **0** | horizon10 / threshold0.003 / train_window500 / C1.0 / gamma0.01 / temperature1.0 / 阈值 0.22/0.05/4/0.4 |
| ml_gbdt | **0** | horizon10 / 0.003 / 500 / depth3 / 200 树 / lr0.03 / mcw10 / 阈值 0.30/0.05/6/0.46 |
| ml_rf | **0** | horizon10 / 0.003 / 500 / depth3 / leaf50 / sqrt / **min_hold 4→5** / 阈值 0.17/0.05/5/0.36 |
| ml_lstm | **0** | horizon10 / 0.003 / 500 / window20 / hidden32 / dropout0.3 / epochs20 / lr0.001 / 阈值 0.12/0.05/3/0.32 |

- 四个模型 `DEFAULT_PARAMS` 均已更新（`train_window=500`、`horizon=10`、`threshold=0.003` 及各自超参），`ML_DEFAULT_PARAMS` 的 horizon/threshold 已更新为 10/0.003（其 `train_window=750` 是通用兜底值，4 个模型均以 500 覆盖，生效值一致）。
- `tune_model_grid.json` 各模型 **grid best override == 配置应用值**（SVM/XGB/RF/LSTM 全字段 True，`mlv2_protocol.json::model_grid_vs_applied`）。
- v1 交易阈值保留验证：4 模型 enter/exit/min_hold/force/prob_min 与 `params_before_v1.json` 对比，**仅 RF `min_hold: 4→5` 一处差异**，其余完全一致（`thresholds_v1_retained.all_expected=true`）。
- 标签配置：`tune_label_cross.best = h10 / th0.003 / tw500 / momentum12，cross_score 0.759`，与 `label_config_chosen.json` 和 config 一致；候选排序严格按 cross_score 降序，与报告 §4 前 6 行数字一致。

## 3. 复验点 3：准确率可复算（PASS）

独立实现 walk-forward（复用生产模型 `_fit_predict`，循环/指标/状态机在本方脚本重写）复算 val / OOS 指标，与调参报告 §2 对比（单位 %，容差 0.005=0.5pp）：

| 模型 | IS 方向命中率 | OOS 方向命中率 | IS 三分类 | OOS 三分类 | OOS 平衡准确率 | OOS 覆盖度 | 与报告最大差 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| SVM | 59.67（报 59.7） | 47.76（报 47.8） | 55.97（56.0） | 45.16（45.2） | 31.91（31.9） | 100.0（100.0） | **0.04pp** |
| XGBoost | 63.44（63.4） | 52.47（52.5） | 59.51（59.5） | 49.62（49.6） | 34.97（35.0） | 100.0（100.0） | **0.05pp** |
| RandomForest | 59.20（59.2） | 50.98（51.0） | 55.53（55.5） | 48.20（48.2） | 34.03（34.0） | 100.0（100.0） | **0.03pp** |
| LSTM | 51.04（51.0） | 55.25（55.2） | 43.18（43.2） | 45.92（45.9） | 35.83（35.8） | 86.72（86.7） | **0.05pp** |

- **§1 平均值可由 §2 表推得**：IS 方向 (57.6+58.5+56.1+52.8)/4=56.25→四舍五入 56.3；调参后 (59.7+63.4+59.2+51.0)/4=58.325→58.3；OOS 方向 (47.8+52.5+51.0+55.2)/4=**51.625→51.6**；OOS 三分类 (45.2+49.6+48.2+45.9)/4=**47.225→47.2**；调参前 OOS 方向 49.3、三分类 41.5 亦可由 §2 前值推得（`report_section1_averages.match_within_0.05=true`）。
- 复算 walk-forward 的 `score/target` 与生产缓存路径**逐日完全一致**：4 模型 target 差异 0，score 最大差 ≤2.2e-16（排除复算口径差异）。
- 报告 §3 OOS 交易表现与生产 `output/backtest/metrics.json` 一致：SVM -4.3%/-24.9%/sh-0.37/27 笔/40.7%；XGB +1.2%/-14.4%/0.20/80/52.5%；RF -2.9%/-16.1%/-0.31/53/41.5%；LSTM +4.0%/-12.2%/0.56/34/55.9%（全部 match）。

## 4. 复验点 4：无未来函数是否保持（PASS）

- **训练隔离（horizon 10 + embargo 6 = 16）**：仪器化记录每个重训块的 train/pred 索引：4 模型全部 **0 违规**；首个块 SVM/XGB/RF `max(train)=659` vs `min(pred)=675`（间隔恰 16），LSTM `759 / 775`（间隔恰 16）。预测行与生产 predicted 行一致，训练/预测特征均 finite。
- **截断重算**（2022-06-30 / 2024-01-31 / 2026-06-30，重训且不读缓存）：

| 截断日 | 重叠行数 | 4 个 ML 模型 target 差异（全区间 / 末 20 日） | score 最大差 | 隔离违规 | ensemble target 差异（全区间/末20日） |
| --- | ---: | :---: | ---: | :---: | :---: |
| 2022-06-30 | 1002 | 0/0，0/0，0/0，0/0 | 0.0 ~ 1.7e-16 | 0 | 0 / 0 |
| 2024-01-31 | 1391 | 0/0（同上） | 0.0 ~ 2.2e-16 | 0 | 0 / 0 |
| 2026-06-30 | 1970 | 0/0（同上） | 0.0 ~ 2.2e-16 | 0 | 0 / 0 |

- ensemble 截断用规则三子模型（ML 权重 0），并先验证「生产 ensemble（含 ML 分量）≡ 仅规则模型 ensemble」：全历史 target/score 差异 0/0.0。**horizon 改 10 后未来函数约束完整保持。**

## 5. 复验点 5：可复现性（PASS）

| 项目 | 结果 |
| --- | --- |
| `pytest tests -q` | **77 passed**（47.78s） |
| `run_backtest.py --no-refresh` | 成功，10.03s；重跑 `metrics.json` 与复验前快照**逐值一致（0 处差异，仅 generated_at 时间戳不同）** |
| `run_daily.py --date 2026-11-05 --no-refresh` | 成功，15.05s（内部 13.1s），生成 md/html/xlsx + 3 图；md 与 v2 交付版**归一化时间戳后逐字符一致**（6240 chars）；latest.json `signal_date=2026-11-05, provisional=false, data_mode=daily_close` |
| LSTM 确定性 | 2022-06-30 截断连跑两次：targets **完全一致**，概率最大差 **0.0** |
| 预测缓存 | 4 个 `preds_ml_*.parquet` 均 2056 行，stored fingerprint == 当前数据/参数期望指纹（4/4 match） |

## 6. 复验点 6：综合信号未受 ML 改动影响（PASS）+ 日报 ML 行

- **ensemble 与 v1 完全一致**：`output/backtest/ensemble/equity.csv`、`trades.csv` 与 v1 交付快照**逐字节相同**（2056 行 / 51 笔）；OOS 指标 ann **+2.63%**、mdd **-8.46%**、sharpe **0.51**、calmar 0.31、trades 23，与改动前完全相同（差 <1e-12）。
- ensemble 仍只含 3 个规则模型（`config.yaml` 中 4 个 ML 权重为 0），ML 改动不影响综合投票。
- 日报 11-06 ML 行：4 个模型理由均为 v2 新缓存内容（**“训练样本500”**，重训日 2026-08-10 / 2026-10-08；v1 为 250/300），且与 `latest.json` 的上期/目标持仓、信号、得分一致；`output/backtest/metrics.json` 的 ML OOS 指标与调参报告 §3 一致。
- 注（P3）：日报理由模板未显式写“10 日标签”（仅“训练样本500”体现 v2；horizon=10 在 README §5.3 与调参报告中有说明），属文案层面，不影响正确性。

---

## 7. 问题清单

### P0：无
### P1：无
### P2（文档/报告一致性，建议修正）

| 编号 | 问题 | 证据 | 建议 |
| --- | --- | --- | --- |
| **P2-01** | 调参报告 §5 的 LSTM 行（IS 方向 50.1% / OOS 55.7%）与 §2（IS 51.0% / OOS 55.2%）及 §6 不一致（0.9pp/0.5pp） | 原因：`stage_model_grid` 用 `label_config` 覆盖 `train_min`（LSTM 被从 700 改为 600）→ §5 取 grid 阶段最优指标；最终生效 train_min=700 → §2/§6 为最终指标。对照 `tune_model_grid.json` LSTM best：val 50.14% / OOS 55.74%，`verification: mlv2_protocol.json::model_grid_report5_vs_report2` | 在 §5 注明“grid 阶段 LSTM train_min=600 的临时评估口径，最终应用 train_min=700，最终指标见 §2/§6”；或重算 §5 为最终口径 |
| **P2-02** | README §6 样例表现有 ML 行过时：SVM/LSTM 写「空头→空头 继续持有空头」，但当前 `latest.json`/日报为「多头→多头 持仓不动」；RF 理由「P(涨)=0.49 / P(跌)=0.43，置信不足保持观望」也与实际 v2 理由（P(涨)=0.43/P(平)=0.08/P(跌)=0.49，训练样本500）不符（得分 +0.46/+0.64/-0.05 与当前一致，属旧持仓文案未同步） | `README.md` §6 表 ML 行 vs `output/signals/latest.json` / `output/reports/豆粕多模型信号日报_2026-11-06.md`（`verification: mlv2_protocol.json::readme_ml_rows`，`readme_ml_consistent=false`） | 用最新 11-06 盘中运行结果刷新 README §6 全部 8 行（规则模型行一并核对） |
| **P2-03**（协议说明） | 调参报告 §6 自述「IS 激进最优在 OOS 明显过拟合，因此沿用 v1 阈值」——OOS 信息进入了“是否采纳”的决策链（虽未采纳任何 OOS 选出的参数，不构成 P0） | `output/reports/机器学习模型调参报告.md:75-76`；`tune_thresholds.json` 中 records 的 oos 字段仅报告、排序用 val | 建议在报告/README 明确该决策为事前规则（沿用 v1 保守阈值），OOS 仅事后观察；或在协议中预注册“阈值不动” |

### P3（建议）

| 编号 | 问题 | 建议 |
| --- | --- | --- |
| **P3-01** | 日报 ML 理由未显式出现“10 日标签”字样（仅有“训练样本500”）；`_reason_text` 模板未含标签周期 | 可在 ML reason 追加“h=10”，或在日报表头注明 ML 标签周期，便于读者确认 v2 口径（非必须） |
| **P3-02** | `ML_DEFAULT_PARAMS.train_window` 仍为 750（通用兜底），4 个模型各自 DEFAULT=500 覆盖；若未来新增 ML 模型只用 ML_DEFAULT 会得到 750 | 可把 ML_DEFAULT_PARAMS.train_window 同步为 500，保持“默认=生产”一致 |

---

## 8. 复验方法与产物

- **脚本**：`verify/scripts/mlv2_ff_acc.py`（独立 walk-forward + 指标 + 隔离不变量 + 3 截断日重算 + LSTM 确定性 + 缓存指纹）、`verify/scripts/mlv2_protocol.py`（协议静态审计 + 配置/网格/v1 阈值一致性 + ensemble 对比 + 日报/README 一致性）、`verify/scripts/mlv2_fix_cmp.py`（§2 字段映射核对）。
- **产物**：`verify/output/mlv2_ff_acc.json`、`verify/output/mlv2_protocol.json`、`verify/output/mlv2_ff_acc.log`、`verify/output/v2_run_daily_1105.log`、`verify/v2_rerun_output/`（11-05 重跑产物）、`verify/baseline/mlv2/`（复验前产物快照）。
- **复现命令**（项目根目录）：
  ```powershell
  python verify\scripts\mlv2_ff_acc.py
  python verify\scripts\mlv2_protocol.py
  python -m pytest tests -q
  python scripts\run_backtest.py --no-refresh
  python scripts\run_daily.py --date 2026-11-05 --no-refresh --output-dir verify\v2_rerun_output
  ```

**最终判定：PASS** — v2 调参协议无 OOS 选参、配置已生效、准确率提升可独立复算（IS 56.3→58.3%、OOS 方向 49.3→51.6%、OOS 三分类 41.5→47.2%，逐模型差 ≤0.05pp）、无未来函数回归、可复现、综合信号与 v1 完全一致；仅 2 项 P2 文档/报告一致性需修正。
