# 策略框架选型与落地

> 目标：在现有 FastAPI / Vue 平台内，为 A 股和国内期货提供真实、可解释的回测；
> 同时保留六市场扩展能力。

## 结论

平台采用三层引擎：

| 引擎 | 用途 | 状态 |
| --- | --- | --- |
| `PortfolioEventEngine` | A股个股 / ETF 候选池轮动、止盈止损、空仓 | 默认用于组合策略 |
| `DomesticEventEngine` | A 股 / 国内期货正式回测 | 默认启用 |
| `FastVectorEngine` | 信号预览、参数扫参、非国内市场的快速估算 | 保留 |
| `NautilusEngine` | 多资产事件驱动与实盘前验证 | 可选依赖，适配器待完成 |

策略源码层统一迁移为 AKQuant `Strategy` 格式。当前默认撮合仍使用已经验证的
`DomesticEventEngine` / `PortfolioEventEngine`，通过策略类的确定性兼容入口复用
原有信号逻辑。因此迁移后的既有回测保持逐项一致，同时策略可以在 AKQuant
原生回测和 paper 仿真中运行。

没有直接把 RQAlpha 嵌入运行时，原因是其许可仅允许个人或非营利非商业用途，
法人实体或商业产品需要单独授权。当前自研国内引擎采用商业友好的实现，规则口径
参考 RQAlpha / vn.py：

- A 股：100 股整手、科创板 200 股起、T+1、涨跌停、最低佣金和卖出印花税；
- 期货：品种合约乘数、保证金率、最小变动价位、双向持仓、平今手续费和保证金不足强平；
- 股票与期货都按逐笔现金流、逐根 K 线盯市计算净值和成交记录。

## GitHub 候选

| 项目 | A 股 | 国内期货 | 结论 |
| --- | --- | --- | --- |
| [vn.py](https://github.com/vnpy/vnpy) | 证券网关 + 股票模块 | CTP 生态完整 | 商业项目优先的国内实盘选项 |
| [RQAlpha](https://github.com/ricequant/rqalpha) | 原生 | 原生 | 规则完整，但商业使用需授权 |
| [WonderTrader](https://github.com/wondertrader/wondertrader) | 支持 | 支持 | C++ 高性能，部署与学习成本高 |
| [QUANTAXIS](https://github.com/yutiansut/QUANTAXIS) | 支持 | 支持 | 适合研究原型，模块较重且仍在 alpha |
| [NautilusTrader](https://github.com/nautechsystems/nautilus_trader) | 通用 Equity 建模 | 通用期货建模 | 引擎强，但无官方 CTP/A 股适配 |
| [Qlib](https://github.com/microsoft/qlib) | 股票因子 / ML 强 | 非一等公民 | 不适合作为期货撮合引擎 |

## 当前定位

`domestic` 引擎解决“能做出符合国内市场规则的回测结果”，不是交易所级完整仿真。
尚未覆盖的部分包括：

- 主连合约的换月价差与移仓成本；
- 逐笔盘口、排队、部分成交和实际成交量限制；
- 临停、除权除息事件驱动的持仓调整；
- 券商差异化保证金与手续费模板；
- 期货每日无负债结算明细。

这些能力可在后续接入 vn.py、WonderTrader 或 NautilusTrader 时作为专业引擎补充。

## 数据就绪策略

生产默认 `data_mode=live`：

1. 服务启动时阻塞同步标的字典和最新真实日线；
2. A 股与期货默认品种始终刷新，本地额外研究序列按新鲜度补拉；任一目标失败则拒绝就绪；
3. 同步完成后清空行情 TTL 缓存并重建适配器；
4. 正式回测通过独立真实链路读取，拒绝 `sim` 和模拟来源的本地缓存。

离线测试可使用 `QUANT_DATA_MODE=sim` 与
`QUANT_BACKTEST_REQUIRE_REAL_DATA=false`，该组合不会进入生产配置。

## AKQuant 策略层

1. 每个策略声明继承 `akquant.Strategy`，参数使用 `IntParam` / `FloatParam` /
   `BoolParam` 类字段。
2. `on_bar` / `on_cross_section` 是原生 AKQuant 生命周期回调。
3. `evaluate_signals` / `evaluate_weights` / `evaluate_portfolio_weights` 是平台
   AST 诊断、信号预览和国内撮合引擎的兼容入口。
4. 迁移基线使用固定行情、参数和费用，比较信号/权重哈希、指标、净值与成交明细。
   运行 `python scripts/verify_akquant_migration.py verify`。

## 后续接入 Nautilus

1. 安装 `uv sync --extra nautilus`；
2. 将 Parquet K 线和合约元数据写入 `ParquetDataCatalog`；
3. 实现 `SignalStrategy` 与统一 `BacktestResult` 转换；
4. 仅在需要 L2、延迟模型、跨资产组合或实盘同源时启用。
