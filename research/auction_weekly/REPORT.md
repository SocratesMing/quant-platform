# 集合竞价·五强板块周频选股策略

## 平台结果

- 策略名称：`集合竞价·五强板块周频选股 · AUCTION-FLOW5`
- 策略 ID：`27`
- 回测 ID：`53`
- 主规则：`PRIMARY-FLOW5-EXACT`
- 回测区间：`2024-11-18` 至 `2026-11-13`，99 个完整交易周
- 股票输出：99/99 周均为恰好 5 只，去重后每只股票只出现一次
- 周频成本：每轮 15bp
- 综合收益：**86.83%**
- 年化收益：**37.01%**
- 最大回撤：**-21.03%**
- Sharpe：**0.98**
- 周胜率：**52.53%**
- 前 49 周收益：**55.26%**
- 后 50 周收益：**20.33%**
- 收益超过 20% 的保留规则：**58 组**

另有一组只在部分高分周交易的规则 `LB5-R111`，总收益 99.44%、最大回撤
-25.06%、Sharpe 1.53，但只交易 68/99 周。它被保留为研究变体，不作为主规则，
因为主规则必须满足每周输出恰好 5 只。

## 选股条件

每周第一个交易日（通常为周一）09:25 集合竞价完成后：

1. 读取同花顺 5 日行业主力净流入金额，按 `净额` 从高到低取前 5 个行业。排序依据
   是资金净流入金额，不是成交额或成交量。
2. 股票必须属于这 5 个行业，代码限定为 `600/601/603/605/000/001/002/003/300/301`，
   即主板或创业板；不含科创板、北交所和 ST。
3. 流通市值必须严格大于 50 亿元且小于 500 亿元。
4. PE 必须大于 0。
5. 计算竞价后的技术指标横截面得分，取最高分 5 只。
6. 周一集合竞价/开盘买入等权 5 只，当周最后一个交易日收盘卖出。

## 打分公式

先对每只候选股的每个分量在当周候选池内做百分位排名，再线性加权：

```text
score =
    0.043 × rank(BOLL)
  + 0.159 × rank(MACD)
  + 0.040 × rank(EMA)
  + 0.018 × rank(KDJ)
  + 0.024 × rank(ADX)
  + 0.716 × rank(竞价强度)
```

竞价强度：

```text
auction_gap = auction_price / previous_close - 1
```

技术指标只使用上周五及更早的日线，再追加当天 09:25 竞价价重算：

- BOLL：`(auction - BBANDS_mid20) / max(upper20 - mid20, epsilon)`
- MACD：`MACD_hist(12,26,9) / auction`
- EMA：`EMA10 / EMA20 - 1 + 0.5 × (EMA20 / EMA60 - 1)`
- KDJ：`(slowK - slowD) / 20 + (slowK - 50) / 50`
- ADX：`(PLUS_DI - MINUS_DI) / 50 × clamp(ADX / 25, 0, 2)`

竞价日合成 K 线只采用上周五收盘到竞价价之间的可观察变化：

```text
open  = previous_close
high  = max(previous_close, auction_price)
low   = min(previous_close, auction_price)
close = auction_price
```

不会读取周一完成后的 high/low/close/volume。

## 历史资金流与估值

两年前的供应商行业主力净额历史不可直接获得。回测使用以下代理，并在结果中明确
标注，不等同于同花顺或东方财富主力资金：

```text
MFM = ((close - low) - (high - close)) / (high - low)
signed_amount_flow = MFM × amount
```

先按当前行业映射汇总到行业，再按 5 日滚动 `signed_amount_flow` 金额取前 5。
它使用成交额而不是成交量，但仍然是 OHLCV 符号资金流代理。

历史 PE：

- 使用未复权周一开盘价；
- 使用当时已披露的未调整累计 EPS 转 TTM；
- 一季报、半年报、三季报、年报分别等待 30、62、31、120 天；
- 不使用晚于信号时点才披露的数据。

历史市值：

- `周一开盘价 × 历史流通股本`；
- 采用流通市值，不是总市值。

## 回测执行假设

- 每周第一个交易日 `open` 作为 09:25 最终竞价价代理；
- 当周最后交易日 `close` 作为周五卖出价；
- 5 只股票等权；
- 每轮扣 0.15% 总成本；
- 当前候选集为 308 只主板/创业板股票，来自同花顺行业页当前市值、PE、流动性筛选；
- 回测数据为不复权日线；技术指标在同一不复权序列上计算。

## 搜索与保留规则

搜索了 589 组规则，包括：

- 5/10/20 日板块资金流窗口；
- BOLL、MACD、EMA、KDJ、ADX、竞价强度的固定模板和随机权重；
- 不同竞价缺口区间与最低得分；
- 所有规则均要求至少 50 个可投资周；
- 所有有效且总收益大于 20% 的规则均保留。

主规则是在“每周恰好 5 只、无空仓周”约束下，以两个连续时间半区的较差收益作为
稳健性目标选出的。它不是 589 组中的最高样本内收益规则。

保留文件：

- `research/auction_weekly/results/passing_variants.csv`
- `research/auction_weekly/results/search_results.json`
- 平台策略目录下 `backtests/retained-variants-over-20pct.json`

## 实盘信号

周一 09:25 后执行：

```bash
backend/.venv/Scripts/python.exe research/auction_weekly/signal_today.py
```

实时信号会：

- 拒绝在 09:25 前运行；
- 拒绝在非周一运行；
- 通过 Fuyao `marketdb` SDK 获取日线历史；
- 通过 Fuyao `GET /api/a-share/auction/snapshot?stage=final` 获取官方集合竞价快照，
  包括竞价价、竞价涨跌幅、成交量、成交额、未匹配量、换手率、量比和流通市值；
- 通过同花顺获取 5 日行业实际主力净流入；
- 重新校验行业、板块、市值、PE、ST 和代码范围；
- 少于 5 只时明确失败，不会补造股票。

## 仿真与企微自动任务

当前仿真账户：

- 账户 ID：`2`
- 策略：`#27 AUCTION-FLOW5`，回测 `#53`
- 名义本金：`1,000,000`
- 状态：`running`
- 执行模式：`external_scheduler=true`，平台分钟轮询不会覆盖真实周频信号

自动任务：

- 周一 `09:26`：生成恰好 5 只、发送企业微信、写入仿真订单 / 信号 / 头寸；
- 周五 `15:01`：清空仿真持仓、更新损益，并发送企业微信退出通知。

安装或修复 Windows 计划任务（幂等，可重复执行）：

```powershell
.\research\auction_weekly\install_scheduled_tasks.ps1 -AccountId 2
```

移除计划任务：

```powershell
.\research\auction_weekly\install_scheduled_tasks.ps1 -AccountId 2 -Uninstall
```

任务通过 `run_scheduled_task.ps1` 启动，标准输出和错误分别写入
`logs/auction_weekly/`。任务启用了 `StartWhenAvailable`，电脑在触发时关机或休眠，
恢复后会自动补跑；同一任务不会并发执行。

手动执行入口：

```bash
backend/.venv/Scripts/python.exe research/auction_weekly/run_simulation_signal.py --account-id 2
backend/.venv/Scripts/python.exe research/auction_weekly/run_simulation_signal.py --account-id 2 --exit
```

## 必须保留的限制

1. **没有使用真实两年历史竞价快照**。回测中的“竞价价”实际是周一开盘价代理；
   实盘信号才使用 09:25 实时价。
2. **历史板块资金流不是供应商主力净额**。回测使用 OHLCV 成交额符号资金流代理；
   实盘信号使用同花顺 5 日实际净流入。
3. **存在幸存者偏差**。股票池来自当前候选集，当前行业归属被回溯到历史。
4. **回测使用流通市值**。若需求中的“市值”指总市值，需要另取逐期总股本重跑。
5. **未完整建模涨停无法买入、停牌、冲击成本、成交量容量和现金分红**。
6. **参数搜索存在多重检验偏差**。前后半区均超过 20% 可缓解但不能消除过拟合风险。

因此 86.83% 是研究回测结果，不应直接当作未来实盘收益承诺。
