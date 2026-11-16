"""应用配置（数据源密钥 / 大模型 / Agent）的安全存储与热生效。"""

from app.services.appconfig.schema import FIELD_MAP, FIELDS, GROUPS, FieldSpec
from app.services.appconfig.store import AppConfigStore, app_config

__all__ = [
    "AppConfigStore",
    "app_config",
    "FIELD_MAP",
    "FIELDS",
    "GROUPS",
    "FieldSpec",
]
