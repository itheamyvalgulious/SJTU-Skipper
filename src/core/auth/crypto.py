"""Symmetric AEAD encryption for stored user credentials (Canvas tokens & BYOK keys)."""

from __future__ import annotations

import base64
import hashlib
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_CIPHER_PREFIX = "enc:v1:"
MIN_MASTER_KEY_LEN = 16


class MasterKeyError(RuntimeError):
    """Raised when the platform master encryption key is missing or too short."""


class SecretDecryptionError(RuntimeError):
    """Raised when an encrypted credential cannot be authenticated or decrypted."""


def resolve_master_key(explicit: str | None = None, *, required: bool = True) -> str:
    """Resolve and validate the platform master key from argument or environment."""
    raw = (
        explicit
        if explicit is not None
        else (
            os.environ.get("SKIPPER_MASTER_KEY")
            or os.environ.get("LECTURE_AGENT_MASTER_KEY")
            or ""
        )
    ).strip()
    if not raw:
        if required:
            raise MasterKeyError(
                "SKIPPER_MASTER_KEY 环境变量未配置；多用户凭据加密要求启动前配置长度不少于 16 位的主密钥。"
            )
        return ""
    if len(raw) < MIN_MASTER_KEY_LEN:
        raise MasterKeyError(
            f"SKIPPER_MASTER_KEY 长度不足（至少需要 {MIN_MASTER_KEY_LEN} 个字符）。"
        )
    return raw


class SecretBox:
    """AES-256-GCM authenticated encryption box derived from the platform master key."""

    def __init__(self, master_key: str) -> None:
        validated = resolve_master_key(master_key, required=True)
        key_bytes = hashlib.sha256(
            b"sjtu-skipper:secretbox:v1:" + validated.encode("utf-8")
        ).digest()
        self._aesgcm = AESGCM(key_bytes)

    def encrypt(self, plaintext: str, *, aad: str = "") -> str:
        if not isinstance(plaintext, str):
            raise TypeError("SecretBox.encrypt expects a string")
        nonce = os.urandom(12)
        aad_bytes = aad.encode("utf-8") if aad else None
        ciphertext = self._aesgcm.encrypt(nonce, plaintext.encode("utf-8"), aad_bytes)
        blob = base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")
        return f"{_CIPHER_PREFIX}{blob}"

    def decrypt(self, token: str, *, aad: str = "") -> str:
        if not isinstance(token, str) or not token.startswith(_CIPHER_PREFIX):
            raise SecretDecryptionError("Invalid ciphertext header")
        encoded = token[len(_CIPHER_PREFIX) :]
        try:
            raw = base64.urlsafe_b64decode(encoded.encode("ascii"))
        except Exception as exc:
            raise SecretDecryptionError("Malformed base64 ciphertext") from exc
        if len(raw) <= 12 + 16:
            raise SecretDecryptionError("Ciphertext truncated")
        nonce, ciphertext = raw[:12], raw[12:]
        aad_bytes = aad.encode("utf-8") if aad else None
        try:
            plaintext = self._aesgcm.decrypt(nonce, ciphertext, aad_bytes)
        except InvalidTag as exc:
            raise SecretDecryptionError(
                "Credential decryption failed (master key mismatch or tampered data)"
            ) from exc
        return plaintext.decode("utf-8")

    @staticmethod
    def is_encrypted(value: str) -> bool:
        return isinstance(value, str) and value.startswith(_CIPHER_PREFIX)


__all__ = [
    "MIN_MASTER_KEY_LEN",
    "MasterKeyError",
    "SecretBox",
    "SecretDecryptionError",
    "resolve_master_key",
]
