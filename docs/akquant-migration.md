# AKQuant 策略格式迁移

## 范围

- 本机 `backend/data/strategies` 下的全部策略工作区（当前 35 个，目录不入库）；
- 7 个内置模板（其中 `t0_nasdaq_gap` 为研究参考模板，不参与通用可交易模板契约）；
- 4 个研究项目的平台策略源文件；
- 离线前端 mock 模板；
- Agent 策略生成契约。

历史版本不原地改写。数据库为每个策略新增一个 AKQuant 迁移版本，旧版本仍可回滚。

## 统一格式

```python
from akquant import FloatParam, IntParam, Strategy


class AkQuantStrategy(Strategy):
    fast = IntParam(5, ge=2, le=120, title="快线周期")
    slow = IntParam(20, ge=5, le=250, title="慢线周期")

    @classmethod
    def evaluate_signals(cls, df, params):
        # 平台兼容入口：供信号预览和既有国内撮合引擎使用
        ...

    def on_bar(self, bar):
        # AKQuant 原生回测 / paper 仿真入口
        ...
```

组合策略使用 `on_cross_section`，并实现
`evaluate_portfolio_weights(frames, market, params)`。

## 为什么保留兼容入口

现有平台中的 `DomesticEventEngine`、`PortfolioEventEngine` 和
`FastVectorEngine` 已经承载 A 股手数、T+1、涨跌停、印花税、期货保证金和
费用等验收规则。迁移只改变策略表达层，不让信号语义或撮合口径同时变化。

因此验收分为两层：

1. 信号或目标权重逐值一致；
2. 同行情、同参数、同费用下，指标、净值曲线、回撤和成交明细完全一致。

AKQuant 原生 `run_backtest` 另行进行冒烟测试，使用其自身的订单管理和撮合口径。
原生结果不与国内引擎强行对齐，因为两者的仓位定量和订单生命周期并不完全相同。

```powershell
.\.venv\Scripts\python.exe scripts\verify_akquant_migration.py native-smoke
```

## 验证

```powershell
cd backend
.\.venv\Scripts\python.exe scripts\verify_akquant_migration.py verify
```

基线文件：

- `backend/tests/fixtures/akquant_migration_baseline.json`
- `backend/tests/fixtures/akquant_migration_verify.json`

当前本机结果：42/42 个案例通过（35 个工作区策略 + 7 个内置模板），
缺失 0、额外 0、失败 0。

工作区策略位于 `backend/data/strategies`，已被 `.gitignore` 排除，不能作为
CI/干净检出的稳定输入。因此单元测试只对内置模板做冻结校验（7 个用例），
工作区完整性检查在本机目录存在时执行、为空时跳过；全量 42 例校验请在
本机执行上面的 `verify` 命令。

AKQuant 原生引擎对 16 个去重后的策略实现全部完成冒烟测试，16/16 通过。报告位于
`backend/tests/fixtures/akquant_native_smoke.json`。

## 回滚

迁移前的策略目录和数据库快照位于：

```text
backend/data/backups/pre_akquant_20261110/
```

平台数据库仍保留迁移前历史版本，可通过正常版本回滚流程恢复单个策略。
