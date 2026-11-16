# 豆粕（M）多模型日频信号系统 — 开发规范（团队共享）

> 本文件是团队协作的唯一接口约定。所有成员先读本文件，再读 `src/sm/` 下对应核心代码。
> 项目根目录：`D:\Code\quant-platform\research\soybean_meal`

## 1. 目标

每个交易日**收盘前（14:45）**，多个模型各自输出四类信号之一：

| 信号 | 含义 | 实现口径 |
| --- | --- | --- |
| 空仓信号 FLAT | 目标仓位 0（含保持空仓） | target=0 |
| 做多信号 LONG | 目标仓位 +1（空仓/空头 → 多头） | target=+1 且当前 ≠ +1 |
| 做空信号 SHORT | 目标仓位 -1（空仓/多头 → 空头） | target=-1 且当前 ≠ -1 |
| 持仓不动 HOLD | 已有仓位且目标不变 | target=当前持仓 ≠ 0 |

模型清单：趋势（trend）、波段（swing）、震荡（oscillation）、机器学习 SVM / LSTM / XGBoost / RandomForest（ml_svm / ml_lstm / ml_gbdt / ml_rf），以及综合信号（ensemble，Lead 负责）。

## 2. 运行环境

- Python：`C:\App\Python\Python312\python.exe`（系统 Python，已装 numpy/pandas/scikit-learn/torch/xgboost/matplotlib/openpyxl/jinja2/pytest）
- 工作目录：`D:\Code\quant-platform\research\soybean_meal`
- 脚本统一在开头 `sys.path.insert(0, str(ROOT / "src"))`；测试用 `tests/conftest.py` 注入路径
- **不要使用** `backend\.venv`（缺 sklearn/torch）
- 常用命令：
  - `python scripts\refresh_data.py`（刷行情，可 `--skip-intraday`）
  - `python scripts\build_continuous.py`（重建后复权主连，通常不需要）
  - `python -m pytest tests -q`

## 3. 数据

| 数据 | 路径 | 说明 |
| --- | --- | --- |
| 主连（后复权） | `data/raw/M_continuous.csv` | 2018-05-16 ~ 最新，真实合约按持仓量选主力、换月比率后复权拼接；列：date/open/high/low/close/volume/hold/settle/main_contract/roll |
| 5 分钟线 | `data/raw/M0_5m_cache.csv` | 最近约 15 个交易日，用于盘中 14:45 信号合成 |
| 跨品种日线 | `data/raw/A0_daily.csv`、`Y0_daily.csv`、`B0_daily.csv` | 豆一/豆油/豆二，可作 ML 特征（原始主连，使用前对 |日收益|>8% 的异常值做 winsorize/剔除） |

统一读取：`sm.data.load_all(cfg, refresh=False, intraday=True)` → dict(`daily`, `cross`, `intraday`, `status`, `cfg`)。

**数据口径注意**：
- 后复权价格为「当前价真实、历史按换月比率缩放」，收益率连续；但 1 手固定手数回测里，早期年份的每手盈亏会被缩小（2019 约 0.55 倍），跨年比较请看收益率/回撤/夏普，不要看绝对盈亏。
- 回测：T 日收盘信号 → T+1 开盘成交；不模拟盘中触价止损（风控靠收盘信号）；手续费 1e-6/边、滑点 0.5 跳、保证金 7%、初始 5 万元、1 手。
- 无未来函数是硬约束。

## 4. 模型接口（`src/sm/models/base.py`）

```python
class XxxModel(BaseModel):
    key = "trend"                 # 唯一 key（报告/回测用）
    display_name = "趋势模型"
    family = "趋势"                # 趋势/波段/震荡/机器学习
    description = "……一句话逻辑"
    DEFAULT_PARAMS = {...}        # 标定后的默认参数

    def targets(self, df: pd.DataFrame) -> pd.DataFrame:
        # 返回与 df 等长的 DataFrame，至少包含列：
        #   date: 同 df.date
        #   target: int，-1/0/1（该交易日收盘后目标仓位，次日开盘执行）
        #   score: float，[-1,1] 方向置信度（正=偏多，负=偏空）
        #   reason: str，中文决策理由（最新一根会进日报）
        #   confidence: float [0,1]（可选，默认 abs(score)）
```

- `BaseModel.run(df)` 会统一校验/标准化；`BaseModel.latest_signal(df)` 生成 `DailySignal`；`signals(df)` 给出逐日 current_position + action。
- 目标仓位是**状态机结果**：模型内部维护持仓状态（含离场/止损条件），不要每根 bar 只按指标符号拍脑袋；`target[t]` 只依赖 `<=t` 的数据。
- `reason` 用中文、简短（≤60 字），包含关键数值（如 `ADX=26.3，收盘上穿EMA60`）。
- 不要修改 `src/sm/` 下 Lead 负责的核心文件（signals/indicators/data/backtest/evaluate/continuous/ensemble/models/base/registry）。需要核心改动 → 给 Lead 发消息说明原因。

## 5. 回测与评估（`src/sm/backtest.py`、`src/sm/evaluate.py`）

```python
from sm.backtest import FuturesSpec, run_backtest
from sm.evaluate import equity_metrics

spec = FuturesSpec.from_config(cfg)
res = run_backtest(df, target_array, spec, name="trend")
res.daily      # date/open/.../target/position/equity/drawdown
res.trades     # DataFrame：direction/entry_date/exit_date/pnl/bars/reason/fees
m = equity_metrics(res, start="2019-01-02", end="2022-12-31")
```

评估区间（**参数标定只用样本内**）：
- 样本内 IS：`2019-01-02 ~ 2022-12-31`
- 样本外 OOS：`2023-01-02 ~ 最新`
- ML walk-forward 预测起点：`2021-01-04`（此前只训练，样本外性质仍以 2023 起单独统计）

选参/调参必须只使用 IS 指标，并保留 OOS 仅用于报告，禁止用 OOS 反选参数。优先看：年化收益、最大回撤、夏普、Calmar、胜率、盈亏比、交易次数（过少 <10 次不可信）。

## 6. 交付物与写入范围（严格按此，避免文件冲突）

### 规则模型（`rule-models`）
写：
- `src/sm/models/trend.py`（TrendModel）
- `src/sm/models/swing.py`（SwingModel）
- `src/sm/models/oscillation.py`（OscillationModel）
- `tests/test_rule_models.py`
- `output/tuning/rule_models.json`（标定记录 + IS/OOS 指标）

### 机器学习（`ml-models`）
写：
- `src/sm/ml_features.py`（特征工程，供 3~4 个 ML 模型共用）
- `src/sm/models/ml_svm.py`（SVMModel）
- `src/sm/models/ml_lstm.py`（LSTMModel）
- `src/sm/models/ml_gbdt.py`（GBDTModel）
- `src/sm/models/ml_rf.py`（RFModel）
- `tests/test_ml_models.py`
- `output/tuning/ml_models.json`
- 预测缓存写 `data/cache/preds_<key>.parquet`

### 报告与每日信号（`report-daily`）
写：
- `src/sm/report.py`（Markdown/HTML/Excel 渲染 + 图表）
- `src/sm/daily.py`（每日信号流水线：取数 → 盘中合成 → 全部模型信号 → 综合信号 → 落盘）
- `scripts/run_daily.py`、`scripts/run_all.py`、`scripts/run_backtest.py`
- `scripts/register_task.ps1`（Windows 计划任务 14:45）
- `tests/test_report.py`
- 输出目录 `output/signals/`、`output/reports/`、`output/figures/`

### 禁止修改
`config.yaml`、`src/sm/` 核心文件、其他成员的模型文件、`README.md`（Lead 最后统一写）。
需要新增依赖/字段 → 发消息给 Lead。

## 7. 团队协作

- 每个任务在共享任务板上有 id，开始时 `team_task_get` → `team_task_update(action=claim)`，完成后 `complete`。
- 每完成一个可运行的最小版本给 Lead 发一条简短消息（模型 key、IS/OOS 指标、遇到的问题）。
- 遇到核心 bug 或接口不足，先给 Lead 发消息，不要自行改核心文件。
- 所有中文文本文件用 UTF-8（无 BOM 也可）；Python 代码遵循 PEP8，4 空格。

## 8. 质量红线

1. 无未来函数：测试必须包含「截断数据后重算，历史 target 不变」的检查。
2. 模型输出 target ∈ {-1,0,1}、无 NaN、长度一致。
3. ML 必须 walk-forward：训练集末端与预测日之间至少留 `embargo + horizon` 个交易日；标准化器只用训练集拟合。
4. 回测交易次数 ≥ 10（IS 区间），否则视为不可信并调整。
5. 测试通过：`python -m pytest tests -q`。
