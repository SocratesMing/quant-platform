"""加密配置的加载、保存与热生效。

落盘结构（``backend/data/settings.json``）::

    {
      "version": 1,
      "updated_at": "2026-09-18T22:00:00",
      "values":  {"llm.base_url": "https://...", "oanda.env": "practice"},
      "secrets": {"llm.api_key": "gAAAAA...", "polygon.api_key": "gAAAAA..."}
    }

只有 ``secret=True`` 的字段进入 ``secrets`` 并做 Fernet 加密；
其余字段明文保存，便于排查。敏感字段的明文只在进程内存与请求体中出现。

生效机制：保存成功后立即 ``setattr`` 到全局 ``settings`` 对象，
然后清空行情适配器缓存与 TTL 缓存，使下一次请求使用新配置，无需重启进程。
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.logging import logger
from app.core.secrets import SecretBox, mask_secret
from app.services.agent.providers import (
    provider_label,
    provider_list,
    provider_requires_api_key,
)
from app.services.appconfig.schema import FIELD_MAP, FIELDS, GROUPS, coerce

FILE_VERSION = 1

#: 以下字段等同于敏感信息，进行加密存储（即使 FieldSpec.secret 未标记）。
FORCE_SECRET_TARGETS = {"oanda_account_id"}

#: 进程启动时（应用任何已存配置之前）的基线值：来自环境变量或 Settings 默认值。
#: 用于「清除某项配置后回落到环境/默认值」，避免设置对象残留旧值。
BASELINE: dict[str, Any] = {spec.target: getattr(settings, spec.target, spec.default) for spec in FIELDS}


class ConfigError(RuntimeError):
    """配置校验失败。"""


class AppConfigStore:
    def __init__(self, file_path: Path, secret_box: SecretBox) -> None:
        self.file_path = Path(file_path)
        self.box = secret_box
        self._values: dict[str, Any] = {}
        self._secrets: dict[str, str] = {}
        self._updated_at: str = ""

    # ------------------------------------------------------------------ 判定
    @staticmethod
    def _is_secret(key: str) -> bool:
        spec = FIELD_MAP.get(key)
        if spec is None:
            return False
        return spec.secret or spec.target in FORCE_SECRET_TARGETS

    # ------------------------------------------------------------------ 读写
    def load(self) -> None:
        self._values = {}
        self._secrets = {}
        self._updated_at = ""
        if not self.file_path.exists():
            return
        try:
            payload = json.loads(self.file_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("配置文件解析失败，已忽略：{}（{}）", self.file_path, exc)
            return
        values = payload.get("values") or {}
        secrets = payload.get("secrets") or {}
        if isinstance(values, dict):
            self._values = {str(k): v for k, v in values.items() if k in FIELD_MAP}
        if isinstance(secrets, dict):
            self._secrets = {str(k): str(v) for k, v in secrets.items() if k in FIELD_MAP}
        self._updated_at = str(payload.get("updated_at", ""))

    def _persist(self) -> None:
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": FILE_VERSION,
            "updated_at": self._updated_at,
            "values": self._values,
            "secrets": self._secrets,
        }
        tmp = self.file_path.with_suffix(self.file_path.suffix + ".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.file_path)

    # ------------------------------------------------------------------ 明文访问
    def secret(self, key: str) -> str:
        token = self._secrets.get(key, "")
        return self.box.decrypt(token) if token else ""

    def public(self, key: str) -> Any:
        return self._values.get(key)

    def raw_value(self, key: str) -> Any:
        return self.secret(key) if self._is_secret(key) else self.public(key)

    def has_stored(self, key: str) -> bool:
        return key in self._secrets if self._is_secret(key) else key in self._values

    # ------------------------------------------------------------------ 视图
    @staticmethod
    def _env_value(spec) -> Any:
        env_key = f"QUANT_{spec.target.upper()}"
        return os.environ.get(env_key)

    def field_view(self, spec) -> dict[str, Any]:
        stored = self.has_stored(spec.key)
        env_raw = self._env_value(spec)
        if stored:
            value = self.raw_value(spec.key)
            source = "stored"
        elif env_raw is not None:
            try:
                value = coerce(spec, env_raw)
            except (TypeError, ValueError):
                value = env_raw
            source = "env"
        else:
            value = BASELINE.get(spec.target, spec.default)
            source = "default"

        configured = bool(value) if not isinstance(value, bool) else True
        display: Any = "" if value is None else value
        if self._is_secret(spec.key):
            display = mask_secret(str(value or ""))
            configured = bool(str(value or "").strip())
        return {
            "key": spec.key,
            "label": spec.label,
            "group": spec.group,
            "kind": spec.kind,
            "secret": self._is_secret(spec.key),
            "value": display,
            "configured": configured,
            "source": source,
            "placeholder": spec.placeholder,
            "description": spec.description,
            "choices": list(spec.choices),
            "default": spec.default,
            "provider": spec.provider,
            "section": spec.section,
        }

    def view(self) -> dict[str, Any]:
        groups = [
            {
                "key": group["key"],
                "label": group["label"],
                "description": group["description"],
                "fields": [self.field_view(spec) for spec in group["fields"]],  # type: ignore[union-attr]
            }
            for group in GROUPS
        ]
        from app.services.market.registry import datasource_overview  # noqa: PLC0415

        return {
            "groups": groups,
            "security": {
                "encryption": "fernet(AES-128-CBC + HMAC)",
                "key_source": self.box.key_source,
                "key_file": str(self.box.key_file),
                "settings_file": str(self.file_path),
                "updated_at": self._updated_at,
            },
            "llm": {
                "configured": self.is_llm_configured(),
                "provider": str(getattr(settings, "llm_provider", "custom") or "custom"),
                "provider_label": provider_label(
                    str(getattr(settings, "llm_provider", "custom") or "custom")
                ),
                "base_url": str(getattr(settings, "llm_base_url", "") or ""),
                "model": str(getattr(settings, "llm_model", "") or ""),
            },
            "llm_providers": provider_list(),
            "datasource": datasource_overview(),
            "stored_fields": [spec.key for spec in FIELDS if self.has_stored(spec.key)],
        }

    # ------------------------------------------------------------------ 更新
    def update(self, values: dict[str, Any], clear: list[str] | None = None) -> dict[str, Any]:
        unknown = sorted(set(values) - set(FIELD_MAP))
        if unknown:
            raise ConfigError(f"未知配置项：{', '.join(unknown)}")
        previous_values = dict(self._values)
        previous_secrets = dict(self._secrets)

        def _store(key: str, raw: Any) -> None:
            spec = FIELD_MAP[key]
            if raw is None or (isinstance(raw, str) and not raw.strip() and not spec.secret):
                self._values.pop(key, None)
                self._secrets.pop(key, None)
                return
            text = str(raw).strip() if not isinstance(raw, (bool, int, float)) else raw
            if self._is_secret(key):
                if not str(text).strip():
                    self._secrets.pop(key, None)
                    return
                # 界面回显的是掩码，若用户没有改动就原样提交，不要把它当成新密钥存下来
                current = self.secret(key)
                if current and str(text).strip() == mask_secret(current):
                    return
                self._secrets[key] = self.box.encrypt(str(text).strip())
                return
            self._values[key] = coerce(spec, text)

        for key, raw in values.items():
            _store(key, raw)
        for key in clear or []:
            if key in FIELD_MAP:
                self._values.pop(key, None)
                self._secrets.pop(key, None)

        try:
            self._validate_notification_config()
        except ConfigError:
            self._values = previous_values
            self._secrets = previous_secrets
            raise

        self._updated_at = datetime.now().isoformat(timespec="seconds")
        self._persist()
        self.apply()
        return self.view()

    def _value_for_validation(self, key: str) -> Any:
        spec = FIELD_MAP[key]
        return self._effective_value(spec)

    def _validate_notification_config(self) -> None:
        """Validate the cross-field requirements of the notification group."""
        if not bool(self._value_for_validation("notify.enabled")):
            return
        token = str(self._value_for_validation("notify.api_token") or "").strip()
        if not token:
            raise ConfigError("启用信号推送前必须配置发布 API Token")

        email_enabled = bool(self._value_for_validation("notify.email.enabled"))
        feishu_enabled = bool(self._value_for_validation("notify.feishu.enabled"))
        wecom_enabled = bool(self._value_for_validation("notify.wecom.enabled"))
        local_enabled = bool(self._value_for_validation("notify.local.enabled"))
        if not any((email_enabled, feishu_enabled, wecom_enabled, local_enabled)):
            raise ConfigError("启用信号推送时至少需要开启邮件、飞书、企业微信或本地信号盒子中的一个渠道")
        keep_days = int(self._value_for_validation("notify.local.keep_days") or 30)
        if keep_days < 1:
            raise ConfigError("本地信号盒子的消息保留天数必须大于 0")

        required_email = (
            ("notify.email.smtp_host", "SMTP 主机"),
            ("notify.email.from", "发件地址"),
            ("notify.email.recipients", "收件人"),
        )
        if email_enabled:
            missing = [
                label
                for key, label in required_email
                if not str(self._value_for_validation(key) or "").strip()
            ]
            if missing:
                raise ConfigError(f"启用邮件推送时缺少：{', '.join(missing)}")
        if feishu_enabled and not str(self._value_for_validation("notify.feishu.webhook_url") or "").strip():
            raise ConfigError("启用飞书推送时缺少机器人 Webhook")
        if wecom_enabled:
            wecom_value = str(
                self._value_for_validation("notify.wecom.webhook_url") or ""
            ).strip()
            if not wecom_value:
                raise ConfigError("启用企业微信推送时缺少机器人 Key")
            from app.services.notify.channels import (  # noqa: PLC0415
                NotificationError,
                parse_wecom_targets,
            )

            try:
                parse_wecom_targets(wecom_value)
            except NotificationError as exc:
                raise ConfigError(f"企业微信机器人配置无效：{exc}") from exc

    # ------------------------------------------------------------------ 生效
    def apply(self) -> None:
        """把已保存配置写入全局 settings，并让行情适配器 / 缓存失效。"""
        for spec in FIELDS:
            setattr(settings, spec.target, self._effective_value(spec))

        self._invalidate_runtime()

    def _effective_value(self, spec) -> Any:
        """已存配置 > 环境变量 > 启动基线。"""
        if self.has_stored(spec.key):
            raw = self.raw_value(spec.key)
            try:
                return coerce(spec, raw)
            except (TypeError, ValueError):
                return raw
        baseline = BASELINE.get(spec.target, spec.default)
        return spec.default if baseline is None else baseline

    @staticmethod
    def _invalidate_runtime() -> None:
        try:
            from app.core.cache import cache  # noqa: PLC0415

            cache.invalidate()
        except Exception as exc:  # noqa: BLE001
            logger.debug("清空缓存失败：{}", exc)
        try:
            from app.services.market.registry import reset_adapters  # noqa: PLC0415

            reset_adapters()
        except Exception as exc:  # noqa: BLE001
            logger.debug("重建行情适配器失败：{}", exc)
        try:
            from app.services.market import akshare_source  # noqa: PLC0415

            akshare_source._AK_CACHE.clear()
        except Exception as exc:  # noqa: BLE001
            logger.debug("清空 akshare 快照缓存失败：{}", exc)
        try:
            from app.services.market.auction import auction_service  # noqa: PLC0415

            auction_service.clear_cache()
        except Exception as exc:  # noqa: BLE001
            logger.debug("清空 Fuyao 竞价缓存失败：{}", exc)
        try:
            from app.services.agent.cache import invalidate_agent_cache  # noqa: PLC0415

            invalidate_agent_cache()
        except Exception as exc:  # noqa: BLE001
            logger.debug("重置 Agent 缓存失败：{}", exc)

    # ------------------------------------------------------------------ LLM
    def llm_config(self) -> dict[str, Any]:
        return {
            "provider": str(getattr(settings, "llm_provider", "custom") or "custom"),
            "base_url": str(getattr(settings, "llm_base_url", "") or "").strip(),
            "api_key": str(getattr(settings, "llm_api_key", "") or "").strip(),
            "model": str(getattr(settings, "llm_model", "") or "").strip(),
            "temperature": float(getattr(settings, "llm_temperature", 0.2) or 0.0),
            "max_tokens": int(getattr(settings, "llm_max_tokens", 4000) or 4000),
            "timeout": float(getattr(settings, "llm_timeout", 180.0) or 180.0),
        }

    def is_llm_configured(self) -> bool:
        config = self.llm_config()
        key_ok = bool(config["api_key"]) or not provider_requires_api_key(config["provider"])
        return bool(key_ok and config["model"])


def build_default_store() -> AppConfigStore:
    box = SecretBox(settings.secret_key_file, settings.secret_key)
    store = AppConfigStore(settings.settings_file, box)
    store.load()
    store.apply()
    return store


app_config = build_default_store()
