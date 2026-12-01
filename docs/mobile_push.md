# 交易信号推送到手机：可选平台与配置指南

> 本仓库的平台（Quant Research Platform）**本身没有手机推送通道**：它只有 WebSocket 行情推送（`/api/v1/ws/quotes`，推到网页），
> 以及策略/回测/调试接口。要把「每日四类信号」发到手机，最实用的做法是：**信号生成后调用第三方推送平台的 Webhook**。
> 仓库已提供脚本 [`scripts/notify_signals.py`](../scripts/notify_signals.py)，支持下面这些渠道，填好环境变量即可发送。

> 更新：平台配置中心现已内置邮件、飞书自定义机器人和企业微信群机器人。
> 在「配置中心 → 推送通知」开启渠道后，只有 `running` 状态的策略在调试产生新目标仓位时才会自动推送；
> 回测不会发送历史信号。外部策略可通过带 Bearer Token 的 `/api/v1/notifications/signals` 发布新信号。

## 一、可选推送平台对比

| 平台 | 消息落到哪里 | 接入方式 | 成本 | 适合场景 |
| --- | --- | --- | --- | --- |
| **企业微信群机器人** | 企业微信群（手机企业微信） | 群设置 → 群机器人 → 复制 Webhook Key | 免费 | **团队/多人、国内首选**，2 分钟接通 |
| **钉钉自定义机器人** | 钉钉群 | 群设置 → 智能群助手 → 自定义机器人 | 免费 | 团队用钉钉；支持「加签」安全设置 |
| **飞书自定义机器人** | 飞书群 | 群设置 → 群机器人 → 自定义机器人 | 免费 | 团队用飞书；支持签名校验 |
| **Server酱（ServerChan）** | 微信（服务号消息） | 微信扫码登录 → 取 SendKey | 免费额度 + 付费 | 只推给自己微信，最简单 |
| **PushPlus（推送加）** | 微信 | 微信扫码 → 取 token | 免费额度 + 付费 | 个人微信、支持多渠道 |
| **Bark** | iPhone 通知中心 | App 内复制 URL | 免费/开源，可自建 | 只有 iPhone、想零成本稳定 |
| **ntfy** | iOS/Android/Web | 自建服务或用 ntfy.sh，订阅 topic | 免费/开源 | 想自托管、可加密、无厂商绑定 |
| **Telegram Bot** | Telegram | BotFather 建 bot，取 token/chat_id | 免费 | 有 Telegram 使用条件的环境 |
| **邮件（SMTP）** | 手机邮箱 App | 任意 SMTP（QQ/163/企业邮） | 免费 | 兜底、留档；实时性一般 |
| **云短信** | 手机短信 | 阿里云/腾讯云短信 API | 按条计费，需签名/模板报备 | 正式生产兜底告警 |
| **券商/期货 App 条件单** | 券商 App 通知 + 自动委托 | 券商条件单/API | 视券商 | 真交易执行，不是研究信号推送；有合规与权限门槛 |

## 二、推荐组合

1. **最推荐（团队/多人）**：企业微信群机器人；手机装企业微信，群里 @所有人 可提醒。备选钉钉/飞书机器人，用法几乎一样。
2. **只推给自己微信**：Server酱 或 PushPlus；不用装新 App，扫码绑定即可。
3. **iPhone 极简**：Bark；安卓/自托管：ntfy。
4. **正式生产**：企业微信应用消息 / 钉钉工作通知（走应用而非群机器人，权限更细）+ 云短信兜底；执行层再对接券商/期货 API。

> 提示：各平台都有频率限制（一般每分钟若干条），每日信号一天 1~2 条完全够用；具体额度以各平台官方文档为准。

## 三、用本仓库脚本推送（已实现）

脚本位置：`scripts/notify_signals.py`（仅标准库，无第三方依赖）。

### 平台原生配置与发布 API

进入「配置中心 → 推送通知」，先配置发布 API Token，再按需开启：

- 邮件：SMTP 主机、端口、安全模式、账号、密码/授权码、发件人与收件人；
- 飞书：自定义机器人 Webhook，可选签名 Secret；
- 企业微信：只配置群机器人 Key，官方 send 地址固定；支持多个群。

每个渠道可以单独发送测试消息。所有已开启渠道会并行发送；同一策略、标的和目标仓位
已经成功投递过的渠道不会重复发送。

企业微信 Key 支持两种写法：

```text
xxxx
```

```text
研究群=key-1;交易群=key-2
```

多个群使用英文分号（`;`）分隔。平台会自动拼接固定的
`https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=...`，并并行发送到全部群；
旧版完整 Webhook URL 仍兼容。

外部策略发布信号：

```bash
curl -X POST http://127.0.0.1:8081/api/v1/notifications/signals \
  -H "Authorization: Bearer $NOTIFY_API_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{
    "strategy_id": 24,
    "market": "futures",
    "symbol": "M0",
    "period": "1d",
    "target_position": 1,
    "price": 3088,
    "signal_time": "2026-11-14T15:00:00+08:00",
    "params": {}
  }'
```

发布 API 只接受状态为 `running` 的策略。返回结果会分别列出邮件、飞书、企业微信的
发送、跳过和失败状态。

### 仿真账户自动时段信号（平台内置）

运行中的仿真账户按交易日自动生成适用时段信号，不再依赖外部计划任务：

| 时段 | 默认时间 | 含义 |
| --- | --- | --- |
| 早盘 | 08:55 | 把上一交易日收盘的目标翻译成「今天开盘做什么」 |
| A 股收盘 | 15:05 | 先重新求值一次策略，再给出下一交易日开盘执行的目标 |
| 期货日盘 | 各品种收盘前 10 分钟 | 商品期货通常为 14:50；国债期货为 15:05 |
| 期货夜盘 | 各品种收盘前 10 分钟 | 通常为 22:50 / 00:50 / 02:20；生猪等无夜盘品种自动跳过 |

- 动作固定为 `开多 / 开空 / 平仓 / 持有 / 空仓`；自动推送只在上次成功通知的目标变化时发送，
  目标未变化只记账，不重复发消息。手动“立即推送”仍可显式重发；
- 消息只保留策略、时段、合约/标的、动作、目标和参考价；数据异常时才附带一条“注意”；
- 期货会从连续合约或实际合约代码自动识别品种；账户也可通过 `signal_push_close` /
  `signal_push_night` 单独覆盖时间；
- 需要每日尾盘固定确认的策略可设置 `execution.signal_push_close_always=true`；收盘目标
  未变化时也会发送，其他时段仍按目标变化去重；
- 期货账户可设置 `execution.signal_push_night_always=true`，让适用夜盘在目标不变时
  也发送；生猪等无夜盘品种仍会自动跳过；
- 时间段、开关在「配置中心 → 推送通知 → 仿真信号」调整，也可在 `backend/config.yaml`
  修改 `simulation_signal_*`；
- 信号全文始终写入 `backend/data/signal_outbox/sim-<账户ID>/<日期>-<morning|close|night>.txt`，
  并在仿真详情的「运行日志」与「信号」页可见；未配置推送渠道时不会丢信号；
- 在「配置中心 → 推送通知」打开「启用信号推送」，再开启邮件 / 飞书 / 企业微信任一渠道，
  即自动并行推送；单个账户可用 `execution.signal_push_enabled=false` 关闭；
- 需要立即验证时，可在仿真详情「信号」页点击「早盘信号 / 收盘信号 / 夜盘信号」，或调用：

```bash
curl -X POST "http://127.0.0.1:8081/api/v1/runtime/simulations/1/push-signal?slot=close"
curl -X POST "http://127.0.0.1:8081/api/v1/runtime/simulations/1/push-signal?slot=night"
```

### 1) 先预览消息（不发送）

```powershell
cd D:\Code\quant-platform
python scripts\notify_signals.py --dry-run
python scripts\notify_signals.py --dry-run --platform   # 额外附带平台策略 24/25 的最新信号
```

消息示例：

```
【期货多模型信号】2026-11-06
豆粕 M0 3,088 | 综合：持仓不动信号（1 手空）
   规则：趋势 持仓不动信号 -0.73 | 波段 持仓不动信号 -0.98 | 震荡 空仓信号 +0.00
   ML：ML-SVM 持仓不动信号 +0.46 | ML-LSTM 持仓不动信号 +0.64 | ...
白糖 SR0 5,215 | 综合：空仓信号（0 手（空仓））
   规则：震荡 空仓信号 +0.00；ML：SVM 做多 +0.43 | ...
仅供研究观察，不构成投资建议；T+1 开盘执行。
```

### 2) 配置渠道（环境变量）

```powershell
# 企业微信群机器人
$env:WECOM_WEBHOOK_KEY="xxxx"
python scripts\notify_signals.py --channel wecom

# 多个群：群名称=key，英文分号分隔
$env:WECOM_WEBHOOK_KEYS="研究群=key-1;交易群=key-2"
python scripts\notify_signals.py --channel wecom

# 钉钉（如开启加签，再设置 DINGTALK_SECRET）
$env:DINGTALK_WEBHOOK_URL="https://oapi.dingtalk.com/robot/send?access_token=xxxx"
$env:DINGTALK_SECRET="SECxxxx"
python scripts\notify_signals.py --channel dingtalk

# 飞书（可选 FEISHU_SECRET）
$env:FEISHU_WEBHOOK_URL="https://open.feishu.cn/open-apis/bot/v2/hook/xxxx"
python scripts\notify_signals.py --channel feishu

# Server酱 / PushPlus
$env:SERVERCHAN_SENDKEY="SCTxxxx"; python scripts\notify_signals.py --channel serverchan
$env:PUSHPLUS_TOKEN="xxxx";        python scripts\notify_signals.py --channel pushplus

# Bark / ntfy / Telegram / 自定义 webhook
$env:BARK_URL="https://api.day.app/yourkey"; python scripts\notify_signals.py --channel bark
$env:NTFY_URL="https://ntfy.sh"; $env:NTFY_TOPIC="quant-signals"; python scripts\notify_signals.py --channel ntfy
$env:TELEGRAM_BOT_TOKEN="123:abc"; $env:TELEGRAM_CHAT_ID="123456"; python scripts\notify_signals.py --channel telegram
$env:GENERIC_WEBHOOK_URL="https://example.com/hook"; python scripts\notify_signals.py --channel webhook
```

- `--test`：发送一条测试消息，验证通道；
- `--no-dedup`：默认同日相同内容不重复推送（状态文件 `output/notify_state.json`）；
- `--platform`：附带平台已注册策略（24=豆粕综合、25=白糖综合）的最新信号（需要平台后端 8081 在跑）；
- `--source`：额外信号 JSON 路径（可重复）；
- `--config`：可选 JSON 配置（如 `{"channels": {"dingtalk": {"secret": "..."}}, "platform_strategy_ids": [24,25]}`）。

### 3) 每日自动推送

信号由两个研究项目的 `run_daily.py` 生成（默认 14:45 附近）。最省事的方式是串成一条 Windows 计划任务：

```powershell
# 示例：工作日 14:50 生成信号并推送（按需修改 python 路径与渠道）
$py = "C:\App\Python\Python312\python.exe"
$root = "D:\Code\quant-platform"
$cmd = "cd `"$root`"; " +
       "& `"$py`" -X utf8 research\soybean_meal\scripts\run_daily.py --no-refresh; " +
       "& `"$py`" -X utf8 research\white_sugar\scripts\run_daily.py --no-refresh; " +
       "& `"$py`" -X utf8 scripts\notify_signals.py --channel wecom"
schtasks /Create /TN "quant-signal-push" /SC WEEKLY /D MON,TUE,WED,THU,FRI /ST 14:50 /TR "powershell -NoProfile -Command `"$cmd`"" /F
```

也可以用现有的 `research/soybean_meal/scripts/register_task.ps1` 先注册 14:45 的信号任务，再单独加一条 14:50 的 `notify_signals.py` 任务（避免一次任务里串太多逻辑）。

## 四、平台侧的扩展方式（可选）

如果希望由平台统一管理推送，可以在 `backend/` 增加一个通知服务（推荐做法）：

1. 新增 `app/services/notify/`：渠道适配器（企业微信/钉钉/飞书/webhook）+ 消息模板；
2. 在 `app/core/config.py` 增加 `notify_*` 配置（Webhook Key、开关），凭据走密钥管理，不进代码库；
3. 在「每日信号生成/策略运行完成」后调用通知服务（现有 `app/services/strategy/runtime.py` 与回测 runner 可作为触发点）；
4. 或在 `scripts/` 加一个由计划任务调用的 `notify` CLI（即本仓库已提供的 `notify_signals.py` 思路）。

## 五、安全与合规

- Webhook URL / SendKey / Bot Token 等同于密码：**只放环境变量或平台密钥设置**，不要提交到 Git；
- 尽量用 HTTPS，消息里不要放账户、身份证、完整持仓等敏感信息；
- 推送内容是「研究信号/观察结论」，**不构成投资建议**；真实下单需走合规的交易通道并自行承担风险；
- 群机器人注意平台的「关键词/加签/IP 白名单」安全设置，避免被他人滥用。

## 六、故障排查

| 现象 | 排查 |
| --- | --- |
| `缺少 WECOM_WEBHOOK_KEY / WECOM_WEBHOOK_KEYS` | 先 `--dry-run` 看消息，再设置环境变量 |
| 企业微信返回 `errcode!=0` | 检查 key 是否失效、机器人是否被移出群、内容是否触发安全策略 |
| 钉钉返回 `sign not match` | 开启加签时必须同时设置 `DINGTALK_SECRET`，并确认服务器时间准确 |
| 飞书返回签名错误 | 确认 `FEISHU_SECRET` 与机器人「签名校验」一致 |
| 平台策略读取失败 | 平台后端未启动或端口不是 8081；先 `./scripts/serve.ps1 status` |
| 每日没收到 | 计划任务是否在交易日执行；`run_daily.py` 的日报/信号是否生成；去重状态文件是否拦截 |
