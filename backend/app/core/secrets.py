"""本地配置的密钥派生与对称加密。

设计目标（单机部署场景）：

- 落盘的敏感字段（数据源 API Key、大模型 API Key）一律为 Fernet 密文，
  明文只存在于进程内存与请求体里；
- 主密钥优先取环境变量 ``QUANT_SECRET_KEY``（容器 / 生产环境推荐），
  否则退化为本地密钥文件 ``data/.settings.key``，首次启动自动生成并尽量设为仅当前用户可读；
- 主密钥缺失时无法解密历史密文，此时视为「未配置」，不会崩溃。

注意：这是「本地文件级」保护，用于避免密钥以明文形式散落在配置文件中。
生产环境应改为 KMS / 系统钥匙串托管主密钥。密钥文件一旦删除，已存的密文不可恢复。
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import secrets as _secrets
import stat
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


class SecretKeyError(RuntimeError):
    """主密钥不可用。"""


def _derive_fernet_key(raw: str) -> bytes:
    """把任意长度的密钥口令派生成合法的 Fernet key（32 字节 + urlsafe base64）。"""
    digest = hashlib.sha256(raw.encode("utf-8")).digest()
    return base64.urlsafe_b64encode(digest)


def mask_secret(value: str, *, keep_head: int = 4, keep_tail: int = 4) -> str:
    """把密钥渲染成可安全展示的形式，例如 ``sk-a****9f2c``。"""
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) <= keep_head + keep_tail:
        return "*" * len(text)
    return f"{text[:keep_head]}{'*' * 4}{text[-keep_tail:]}"


class SecretBox:
    """基于 Fernet 的加解密器。"""

    def __init__(self, key_file: Path, master_key: str = "") -> None:
        self.key_file = Path(key_file)
        self._master_key = (master_key or "").strip()
        self.key_source = "env" if self._master_key else "file"
        self._fernet = Fernet(self._resolve_key())

    # ------------------------------------------------------------------ key
    def _resolve_key(self) -> bytes:
        if self._master_key:
            return _derive_fernet_key(self._master_key)
        stored = self._read_key_file()
        if stored:
            return stored
        generated = Fernet.generate_key()
        self._write_key_file(generated)
        return generated

    def _read_key_file(self) -> bytes | None:
        if not self.key_file.exists():
            return None
        raw = self.key_file.read_bytes().strip()
        if not raw:
            return None
        try:
            Fernet(raw)  # 校验格式
        except (ValueError, TypeError):
            raise SecretKeyError(
                f"密钥文件格式非法：{self.key_file}。请删除该文件后重新保存配置。"
            ) from None
        return raw

    def _write_key_file(self, key: bytes) -> None:
        self.key_file.parent.mkdir(parents=True, exist_ok=True)
        self.key_file.write_bytes(key)
        # Windows 上 chmod 语义有限，尽力而为
        with contextlib.suppress(OSError):
            os.chmod(self.key_file, stat.S_IRUSR | stat.S_IWUSR)

    def rotate_key(self) -> bytes:
        """重新生成主密钥（会作废已有密文）。"""
        generated = Fernet.generate_key()
        if not self._master_key:
            self._write_key_file(generated)
        self._fernet = Fernet(generated)
        return generated

    # ------------------------------------------------------------------ crypt
    def encrypt(self, plaintext: str) -> str:
        return self._fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        if not token:
            return ""
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, ValueError):
            return ""

    @staticmethod
    def new_token() -> str:
        return _secrets.token_urlsafe(24)
