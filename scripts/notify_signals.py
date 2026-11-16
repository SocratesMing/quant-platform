# -*- coding: utf-8 -*-
"""把期货多模型交易信号推送到手机（企业微信/钉钉/飞书/Server酱/PushPlus/Bark/Telegram/ntfy/自定义 Webhook）。

信号来源
--------
1. 默认读取两个研究项目的最新信号（每日 run_daily.py 产出）：
   - research/soybean_meal/output/signals/latest.json
   - research/white_sugar/output/signals/latest.json
2. --platform：额外调用平台 API（http://127.0.0.1:8081）的 /strategies/{id}/debug，
   取平台已注册策略（24=豆粕综合、25=白糖综合）的最新一根信号。

用法示例
--------
# 只预览消息，不发送
python scripts/notify_signals.py --dry-run

# 企业微信群机器人
$env:WECOM_WEBHOOK_KEY="xxx"
python scripts/notify_signals.py --channel wecom

# 多个群：群名称=key，英文分号分隔
$env:WECOM_WEBHOOK_KEYS="研究群=key1;交易群=key2"
python scripts/notify_signals.py --channel wecom

# 钉钉机器人（可选加签）
$env:DINGTALK_WEBHOOK_URL="https://oapi.dingtalk.com/robot/send?access_token=xxx"
$env:DINGTALK_SECRET="SECxxx"        # 若机器人开启「加签」
python scripts/notify_signals.py --channel dingtalk

# 飞书机器人（可选签名校验）
$env:FEISHU_WEBHOOK_URL="https://open.feishu.cn/open-apis/bot/v2/hook/xxx"
python scripts/notify_signals.py --channel feishu

# 个人微信（Server酱 / PushPlus）
$env:SERVERCHAN_SENDKEY="SCTxxxx"
python scripts/notify_signals.py --channel serverchan
$env:PUSHPLUS_TOKEN="xxxx"
python scripts/notify_signals.py --channel pushplus

# iOS Bark / 自托管 ntfy / Telegram / 自定义 webhook
$env:BARK_URL="https://api.day.app/yourkey"
python scripts/notify_signals.py --channel bark
$env:NTFY_URL="https://ntfy.sh"; $env:NTFY_TOPIC="quant-signals"
python scripts/notify_signals.py --channel ntfy
$env:TELEGRAM_BOT_TOKEN="123:abc"; $env:TELEGRAM_CHAT_ID="123456"
python scripts/notify_signals.py --channel telegram
$env:GENERIC_WEBHOOK_URL="https://example.com/hook"
python scripts/notify_signals.py --channel webhook

# 生成信号后立即推送（接在 run_daily.py 后面即可）
python research/soybean_meal/scripts/run_daily.py --no-refresh
python scripts/notify_signals.py --channel wecom

仅使用标准库（urllib），不依赖第三方包；消息为纯文本，适配各渠道文本/Markdown 能力。
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SOURCES = [
    ROOT / "research" / "soybean_meal" / "output" / "signals" / "latest.json",
    ROOT / "research" / "white_sugar" / "output" / "signals" / "latest.json",
]
STATE_PATH = ROOT / "output" / "notify_state.json"
DEFAULT_API = "http://127.0.0.1:8081"
PLATFORM_STRATEGIES = [24, 25]  # 豆粕综合、白糖综合
WECOM_WEBHOOK_BASE_URL = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"

ACTION_CN = {-1: "做空", 0: "空仓", 1: "做多"}
TARGET_CN = {-1: "空头", 0: "空仓", 1: "多头"}


# ------------------------------------------------------------------ 信号读取
def _load_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _fmt_score(score: Any) -> str:
    try:
        return f"{float(score):+.2f}"
    except Exception:
        return "—"


def _action_from_position(pos: Any) -> str:
    try:
        return ACTION_CN.get(int(pos), "—")
    except Exception:
        return "—"


def _short_name(name: str) -> str:
    return (
        str(name)
        .replace("机器学习-", "ML-")
        .replace("趋势模型", "趋势")
        .replace("波段模型", "波段")
        .replace("震荡模型", "震荡")
        .replace("综合信号", "综合")
    )


def build_research_section(payload: dict) -> list[str]:
    meta = payload.get("meta") or {}
    market = payload.get("market") or {}
    comp = payload.get("composite") or {}
    lines: list[str] = []
    name = str(meta.get("name") or payload.get("symbol") or "标的")
    symbol = str(meta.get("symbol") or payload.get("symbol") or "")
    price = market.get("last_price")
    date = str(meta.get("signal_date") or "")
    head = f"{name}{(' ' + symbol) if symbol else ''}"
    if price:
        head += f" {float(price):,.0f}"
    head += f" | 综合：{comp.get('action_cn') or _action_from_position(comp.get('target_position'))}"
    target = comp.get("target_position_cn") or _action_from_position(comp.get("target_position"))
    if comp.get("lots_cn"):
        head += f"（{comp.get('lots_cn')}）"
    elif target:
        head += f"（目标{target}）"
    lines.append(head)

    rules: list[str] = []
    mls: list[str] = []
    for s in payload.get("signals") or []:
        key = str(s.get("model_key") or "")
        if key == "ensemble":
            continue
        text = f"{_short_name(s.get('display_name') or key)} {s.get('action_cn') or '—'} {_fmt_score(s.get('score'))}"
        if str(s.get("family")) == "机器学习" or key.startswith("ml_"):
            mls.append(text)
        else:
            rules.append(text)
    if rules:
        lines.append("   规则：" + " | ".join(rules))
    if mls:
        lines.append("   ML：" + " | ".join(mls))
    lines.append(f"   信号日：{date}")
    return lines


def build_platform_section(api: str, strategy_ids: list[int], timeout: float = 15.0) -> list[str]:
    """调用平台 debug 接口取平台策略最近一根信号（不落库）。"""
    lines: list[str] = []
    for sid in strategy_ids:
        try:
            detail_req = urllib.request.Request(f"{api}/api/v1/strategies/{sid}")
            with urllib.request.urlopen(detail_req, timeout=timeout) as resp:
                detail = json.loads(resp.read().decode("utf-8"))
            body = json.dumps({"limit": 500, "preview_bars": 20, "persist": False}).encode("utf-8")
            req = urllib.request.Request(
                f"{api}/api/v1/strategies/{sid}/debug",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                result = json.loads(resp.read().decode("utf-8"))
            signals = result.get("signals") or []
            if not signals:
                continue
            last = signals[-1]
            lines.append(
                f"   平台 {detail.get('name')}：当前目标 {TARGET_CN.get(int(last.get('signal')), '—')}"
                f"（最近变化 {str(last.get('time'))[:10]}，{float(last.get('price') or 0):,.0f}）"
            )
        except Exception as exc:  # 平台未启动/接口异常时不影响其它来源
            lines.append(f"   平台策略 {sid}：读取失败（{type(exc).__name__}）")
    return lines


def build_message(
    sources: list[Path],
    *,
    platform: bool = False,
    api: str = DEFAULT_API,
    platform_ids: list[int] | None = None,
    title: str = "期货多模型信号",
) -> str:
    blocks: list[str] = []
    dates: list[str] = []
    for path in sources:
        payload = _load_json(path)
        if not payload:
            continue
        section = build_research_section(payload)
        if section:
            blocks.append("\n".join(section))
            date = str((payload.get("meta") or {}).get("signal_date") or "")
            if date:
                dates.append(date)
    if platform:
        plat = build_platform_section(api, platform_ids or PLATFORM_STRATEGIES)
        if plat:
            blocks.append("平台策略（综合）：\n" + "\n".join(plat))

    head = f"【{title}】{max(dates) if dates else datetime.now().strftime('%Y-%m-%d')}"
    body = "\n\n".join(blocks) if blocks else "（未找到最新信号文件，请先运行 run_daily.py）"
    text = f"{head}\n{body}\n\n仅供研究观察，不构成投资建议；T+1 开盘执行。"
    return text


# ------------------------------------------------------------------ 发送渠道
def _post_json(url: str, payload: dict, timeout: float = 10.0) -> str:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def _post_form(url: str, form: dict[str, str], timeout: float = 10.0) -> str:
    data = urllib.parse.urlencode(form).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/x-www-form-urlencoded"}, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def _require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"缺少环境变量 {name}（可先 --dry-run 查看消息）")
    return value


def _wecom_targets() -> list[tuple[str, str]]:
    raw = (
        os.environ.get("WECOM_WEBHOOK_KEYS", "").strip()
        or os.environ.get("WECOM_WEBHOOK_KEY", "").strip()
        or os.environ.get("WECOM_WEBHOOK_URL", "").strip()
    )
    if not raw:
        raise SystemExit("缺少 WECOM_WEBHOOK_KEY / WECOM_WEBHOOK_KEYS（可先 --dry-run 查看消息）")

    targets: dict[str, tuple[str, str]] = {}
    for index, item in enumerate((part.strip() for part in re.split(r"[\n\r;；]+", raw)), start=1):
        if not item:
            continue
        name = f"企业微信群 {index}"
        value = item
        if not item.lower().startswith(("http://", "https://")) and "=" in item:
            possible_name, possible_value = item.split("=", 1)
            if possible_name.strip() and possible_value.strip():
                name = possible_name.strip()
                value = possible_value.strip()
        if value.lower().startswith(("http://", "https://")):
            parsed = urllib.parse.urlsplit(value)
            keys = urllib.parse.parse_qs(parsed.query).get("key", [])
            if (
                parsed.hostname == "qyapi.weixin.qq.com"
                and parsed.path.rstrip("/") == "/cgi-bin/webhook/send"
                and keys
            ):
                value = keys[0].strip()
            else:
                targets.setdefault(value, (name, value))
                continue
        if not re.fullmatch(r"[A-Za-z0-9._~-]+", value):
            raise SystemExit(f"企业微信第 {index} 条机器人 Key 格式无效")
        url = f"{WECOM_WEBHOOK_BASE_URL}?{urllib.parse.urlencode({'key': value})}"
        targets.setdefault(url, (name, url))
    if not targets:
        raise SystemExit("企业微信机器人 Key 未配置")
    return list(targets.values())


def send_wecom(text: str, _: dict) -> str:
    targets = _wecom_targets()
    payload = {"msgtype": "text", "text": {"content": text[:2000]}}
    sent: list[str] = []
    errors: list[str] = []
    for name, url in targets:
        try:
            raw = _post_json(url, payload)
            body = json.loads(raw) if raw else {}
            errcode = int(body.get("errcode", 0))
            if errcode != 0:
                errors.append(f"{name}: errcode={errcode}")
                continue
            sent.append(name)
        except Exception as exc:  # noqa: BLE001 - 继续发送其它群
            errors.append(f"{name}: {type(exc).__name__}")
    if errors:
        raise SystemExit(f"企业微信部分群发送失败：{'; '.join(errors)}")
    return f"企业微信已发送到 {len(sent)} 个群：{', '.join(sent)}"


def _dingtalk_signed_url(url: str, secret: str) -> str:
    timestamp = str(round(time.time() * 1000))
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(secret.encode("utf-8"), string_to_sign.encode("utf-8"), hashlib.sha256).digest()
    sign = urllib.parse.quote_plus(base64.b64encode(digest))
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}timestamp={timestamp}&sign={sign}"


def send_dingtalk(text: str, cfg: dict) -> str:
    url = _require_env("DINGTALK_WEBHOOK_URL")
    secret = os.environ.get("DINGTALK_SECRET", "").strip() or str(cfg.get("secret") or "")
    if secret:
        url = _dingtalk_signed_url(url, secret)
    return _post_json(url, {"msgtype": "text", "text": {"content": text[:2000]}})


def send_feishu(text: str, cfg: dict) -> str:
    url = _require_env("FEISHU_WEBHOOK_URL")
    payload: dict[str, Any] = {"msg_type": "text", "content": {"text": text[:2000]}}
    secret = os.environ.get("FEISHU_SECRET", "").strip() or str(cfg.get("secret") or "")
    if secret:
        timestamp = str(int(time.time()))
        string_to_sign = f"{timestamp}\n{secret}"
        digest = hmac.new(string_to_sign.encode("utf-8"), b"", hashlib.sha256).digest()
        payload["timestamp"] = timestamp
        payload["sign"] = base64.b64encode(digest).decode("ascii")
    return _post_json(url, payload)


def send_serverchan(text: str, _: dict) -> str:
    key = _require_env("SERVERCHAN_SENDKEY")
    lines = text.splitlines()
    title = lines[0][:60] if lines else "期货信号"
    return _post_form(f"https://sctapi.ftqq.com/{key}.send", {"title": title, "desp": text})


def send_pushplus(text: str, _: dict) -> str:
    token = _require_env("PUSHPLUS_TOKEN")
    lines = text.splitlines()
    title = (lines[0] if lines else "期货信号")[:60]
    return _post_json(
        "https://www.pushplus.plus/send",
        {"token": token, "title": title, "content": text, "template": "txt"},
    )


def send_bark(text: str, _: dict) -> str:
    url = _require_env("BARK_URL").rstrip("/")
    lines = text.splitlines()
    title = (lines[0] if lines else "期货信号")[:60]
    return _post_json(url, {"title": title, "body": text, "group": "quant-signals"})


def send_telegram(text: str, _: dict) -> str:
    token = _require_env("TELEGRAM_BOT_TOKEN")
    chat_id = _require_env("TELEGRAM_CHAT_ID")
    return _post_json(
        f"https://api.telegram.org/bot{token}/sendMessage",
        {"chat_id": chat_id, "text": text[:4000], "disable_web_page_preview": True},
    )


def send_ntfy(text: str, _: dict) -> str:
    base = _require_env("NTFY_URL").rstrip("/")
    topic = _require_env("NTFY_TOPIC")
    data = text.encode("utf-8")
    req = urllib.request.Request(
        f"{base}/{topic}",
        data=data,
        headers={"Title": "期货多模型信号", "Priority": "default", "Tags": "chart_with_upwards_trend"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=10.0) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def send_webhook(text: str, _: dict) -> str:
    url = _require_env("GENERIC_WEBHOOK_URL")
    return _post_json(url, {"text": text, "sent_at": datetime.now().isoformat(timespec="seconds")})


def send_file(text: str, cfg: dict) -> str:
    path = Path(cfg.get("path") or ROOT / "output" / "notify" / "last_message.txt")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return f"saved: {path}"


CHANNELS = {
    "wecom": send_wecom,
    "dingtalk": send_dingtalk,
    "feishu": send_feishu,
    "serverchan": send_serverchan,
    "pushplus": send_pushplus,
    "bark": send_bark,
    "telegram": send_telegram,
    "ntfy": send_ntfy,
    "webhook": send_webhook,
    "file": send_file,
}


# ------------------------------------------------------------------ 去重
def _state_key(message: str) -> str:
    return hashlib.sha1(message.encode("utf-8")).hexdigest()[:16]


def already_sent(message: str, state_path: Path) -> bool:
    state = _load_json(state_path) or {}
    return state.get("hash") == _state_key(message)


def mark_sent(message: str, state_path: Path) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        json.dumps({"hash": _state_key(message), "sent_at": datetime.now().isoformat(timespec="seconds")},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


# ------------------------------------------------------------------ 主流程
def main() -> int:
    parser = argparse.ArgumentParser(description="把期货多模型信号推送到手机")
    parser.add_argument(
        "--channel",
        default=os.environ.get("NOTIFY_CHANNEL", "file"),
        choices=sorted(CHANNELS),
        help="推送渠道（默认 file：只落盘，不联网）",
    )
    parser.add_argument("--config", default=os.environ.get("NOTIFY_CONFIG", ""), help="可选 JSON 配置（channels 段）")
    parser.add_argument("--source", action="append", default=[], help="额外信号 JSON（可重复）")
    parser.add_argument("--platform", action="store_true", help="附带平台策略 24/25 的最新信号")
    parser.add_argument("--api", default=os.environ.get("PLATFORM_API", DEFAULT_API), help="平台后端地址")
    parser.add_argument("--dry-run", action="store_true", help="只打印消息，不发送")
    parser.add_argument("--test", action="store_true", help="发送测试消息（不读取信号）")
    parser.add_argument("--no-dedup", action="store_true", help="不做当日重复消息去重")
    parser.add_argument("--state", default=str(STATE_PATH), help="去重状态文件")
    args = parser.parse_args()

    cfg: dict[str, Any] = {}
    if args.config:
        try:
            cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
        except Exception as exc:
            raise SystemExit(f"读取配置失败：{exc}") from exc

    if args.test:
        message = "【期货多模型信号】测试消息\n如果你收到这条消息，说明推送通道配置成功。\n仅供研究观察，不构成投资建议。"
    else:
        sources = list(DEFAULT_SOURCES) + [Path(p) for p in args.source]
        message = build_message(
            sources,
            platform=args.platform,
            api=args.api,
            platform_ids=cfg.get("platform_strategy_ids"),
        )

    if args.dry_run:
        print(message)
        return 0

    state_path = Path(args.state)
    if not args.no_dedup and not args.test and already_sent(message, state_path):
        print("重复消息（当日已推送过相同内容），跳过。--no-dedup 可强制发送。")
        return 0

    channel_cfg = dict(cfg.get("channels", {}).get(args.channel, {}))
    try:
        result = CHANNELS[args.channel](message, channel_cfg)
    except Exception as exc:  # noqa: BLE001
        print(f"[{args.channel}] 发送失败：{type(exc).__name__}: {exc}")
        return 1

    if not args.test:
        mark_sent(message, state_path)
    print(f"[{args.channel}] 已发送（{len(message)} 字符）：{result[:200]}")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
