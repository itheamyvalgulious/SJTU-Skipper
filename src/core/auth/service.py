"""Authentication service: Canvas Token verification, token storage, and sessions."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2
from joserfc import jwt
from joserfc.errors import JoseError
from joserfc.jwe import JWERegistry
from joserfc.jwk import OctKey

from core.db.central import (
    DEFAULT_INITIAL_LLM_CREDITS,
    DEFAULT_INITIAL_STT_SECONDS,
    CentralDB,
)
from core.permissions import PermissionService
from integrations.sjtu_canvas_assistant.config import _clean_base_url
from integrations.sjtu_canvas_assistant.exceptions import ConfigError

from .email_sender import EmailSender, SmtpConfig, build_smtp_sender

SESSION_COOKIE_NAME = "skipper_session"
DEFAULT_CANVAS_BASE_URL = "https://oc.sjtu.edu.cn"
_TOKEN_JWE = JWERegistry(algorithms=["dir", "A256GCM"])
_TOKEN_CLAIMS = jwt.JWTClaimsRegistry(sub={"essential": True}, exp={"essential": True})
_SJTU_EMAIL_RE = re.compile(r"^[a-z0-9._%+-]+@sjtu\.edu\.cn$")


class AuthError(RuntimeError):
    """Authentication or authorization error carrying an HTTP status code."""

    def __init__(self, message: str, *, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


class RateLimitError(AuthError):
    """Raised when verification code requests exceed the per-email cooldown."""

    def __init__(self, message: str = "验证码发送过于频繁，请稍后再试。") -> None:
        super().__init__(message, status_code=429)


class ScopeForbiddenError(AuthError):
    """Raised when a user accesses a resource owned by another user."""

    def __init__(self, message: str = "无权访问该资源。") -> None:
        super().__init__(message, status_code=403)


def normalize_sjtu_email(email: str) -> str:
    normalized = (email or "").strip().lower()
    if not normalized or not _SJTU_EMAIL_RE.match(normalized):
        raise AuthError("仅支持 @sjtu.edu.cn 后缀的邮箱。", status_code=400)
    return normalized


def hash_email_code(email: str, code: str) -> str:
    payload = f"{email.strip().lower()}:{code.strip()}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class CanvasIdentity:
    canvas_user_id: str
    login_id: str
    display_name: str
    email: str = ""


CanvasVerifier = Callable[[str, str], CanvasIdentity]


def verify_canvas_token_http(
    canvas_token: str,
    base_url: str = DEFAULT_CANVAS_BASE_URL,
    *,
    timeout: float = 15.0,
    transport: httpx2.BaseTransport | None = None,
) -> CanvasIdentity:
    """Verify *canvas_token* against ``GET /api/v1/users/self`` on Canvas."""
    token = canvas_token.strip()
    if not token:
        raise AuthError("请填写 Canvas Token。", status_code=400)
    clean_url = _clean_base_url(base_url or DEFAULT_CANVAS_BASE_URL)
    url = f"{clean_url}/api/v1/users/self"
    try:
        with httpx2.Client(
            timeout=timeout,
            follow_redirects=True,
            transport=transport,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json",
                "User-Agent": "sjtu-skipper/0.2",
            },
        ) as client:
            response = client.get(url)
    except httpx2.HTTPError as exc:
        raise AuthError(f"无法连接 Canvas 验证服务器：{exc}", status_code=502) from exc

    if response.status_code in (401, 403):
        raise AuthError("Canvas Token 无效或已过期。", status_code=401)
    if not response.is_success:
        raise AuthError(
            f"Canvas 身份校验失败（HTTP {response.status_code}）。", status_code=502
        )
    try:
        payload = response.json()
    except ValueError as exc:
        raise AuthError("Canvas 返回了无效的用户信息 JSON。", status_code=502) from exc
    if not isinstance(payload, dict) or not payload.get("id"):
        raise AuthError("Canvas 用户信息缺少唯一 id。", status_code=502)

    canvas_uid = str(payload["id"]).strip()
    login_id = str(
        payload.get("login_id")
        or payload.get("sis_user_id")
        or payload.get("short_name")
        or canvas_uid
    ).strip()
    display_name = str(
        payload.get("name")
        or payload.get("sortable_name")
        or payload.get("short_name")
        or login_id
    ).strip()
    email = str(payload.get("email") or payload.get("primary_email") or "").strip()
    return CanvasIdentity(
        canvas_user_id=canvas_uid,
        login_id=login_id,
        display_name=display_name,
        email=email,
    )


def _load_or_create_token_key(path: Path) -> OctKey:
    """Load the persisted 256-bit JWE session key or generate one with 0o600 permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            key = OctKey.import_key(data)
            if isinstance(key, OctKey) and len(key.raw_value) == 32:
                return key
            raise ValueError("Invalid JWE session key size or type")
        except (OSError, ValueError, TypeError, JoseError) as exc:
            logging.getLogger(__name__).warning(
                "Regenerating unreadable JWE session key at %s: %s", path, exc
            )
    key = OctKey.generate_key(256)
    tmp = path.parent / f".{path.name}.{secrets.token_hex(8)}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(key.as_dict()))
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    return key


class AuthService:
    """Coordinates Canvas authentication, sessions, and ownership checks."""

    def __init__(
        self,
        db: CentralDB,
        permissions: PermissionService,
        *,
        verifier: CanvasVerifier | None = None,
        session_ttl_seconds: float = 7 * 86400.0,
        initial_stt_credits: int = DEFAULT_INITIAL_STT_SECONDS,
        initial_llm_credits: int = DEFAULT_INITIAL_LLM_CREDITS,
        default_canvas_base_url: str = DEFAULT_CANVAS_BASE_URL,
        email_sender: EmailSender | None = None,
        email_subject: str = "SJTU-Skipper 登录验证码",
        email_code_ttl_seconds: float = 600.0,
        email_resend_cooldown_seconds: float = 60.0,
        email_max_attempts: int = 5,
        token_key_path: Path | None = None,
    ) -> None:
        self.db = db
        self.permissions = permissions
        self._verifier = verifier or (
            lambda token, base_url: verify_canvas_token_http(token, base_url)
        )
        self._token_key = (
            _load_or_create_token_key(token_key_path)
            if token_key_path is not None
            else OctKey.generate_key(256)
        )
        self.session_ttl_seconds = max(1, int(session_ttl_seconds))
        self.initial_stt_credits = int(initial_stt_credits)
        self.initial_llm_credits = int(initial_llm_credits)
        self.default_canvas_base_url = _clean_base_url(
            default_canvas_base_url or DEFAULT_CANVAS_BASE_URL
        )
        self._email_sender = email_sender or build_smtp_sender(SmtpConfig())
        self.email_subject = email_subject.strip() or "SJTU-Skipper 登录验证码"
        self.email_code_ttl_seconds = float(email_code_ttl_seconds)
        self.email_resend_cooldown_seconds = float(email_resend_cooldown_seconds)
        self.email_max_attempts = max(1, int(email_max_attempts))

    def set_email_sender(self, sender: EmailSender) -> None:
        self._email_sender = sender

    def _authorize_login(self, roles: frozenset[str]) -> None:
        if not self.permissions.resolve(roles, "account.login").allowed:
            raise AuthError("无登录权限．", status_code=403)

    def _session(self, user: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        granted = self.permissions.granted(frozenset(user["roles"]))
        return self.issue_token(user["id"]), {
            "user": user,
            "permissions": sorted(granted),
            "credits": self.db.get_balances(user["id"])
            if "account.quota.read" in granted
            else None,
        }

    def issue_token(self, user_id: str) -> str:
        return jwt.encode(
            {"alg": "dir", "enc": "A256GCM", "typ": "JWT"},
            {"sub": user_id, "exp": int(time.time()) + self.session_ttl_seconds},
            self._token_key,
            registry=_TOKEN_JWE,
        )

    def login(
        self,
        canvas_token: str,
        *,
        canvas_base_url: str = "",
    ) -> tuple[str, dict[str, Any]]:
        token = (canvas_token or "").strip()
        if not token:
            raise AuthError("请填写 Canvas Token。", status_code=400)
        try:
            base_url = _clean_base_url(canvas_base_url or self.default_canvas_base_url)
        except ConfigError as exc:
            raise AuthError(str(exc), status_code=400) from exc
        identity = self._verifier(token, base_url)
        with self.permissions.lock:
            user = self.db.upsert_canvas_user(
                identity.canvas_user_id,
                login_id=identity.login_id,
                display_name=identity.display_name,
                canvas_base_url=base_url,
                canvas_token=token,
                authorize=self._authorize_login,
                initial_stt=self.initial_stt_credits,
                initial_llm=self.initial_llm_credits,
            )
            return self._session(user)

    def send_email_code(
        self,
        email: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        normalized = normalize_sjtu_email(email)
        ts = time.time() if now is None else float(now)
        code = f"{secrets.randbelow(1_000_000):06d}"
        digest = hash_email_code(normalized, code)
        if not self.db.save_email_code(
            normalized,
            digest,
            expires_at=ts + self.email_code_ttl_seconds,
            now=ts,
            cooldown=self.email_resend_cooldown_seconds,
        ):
            raise RateLimitError()
        ttl_minutes = max(1, int(self.email_code_ttl_seconds // 60))
        subject = self.email_subject
        body = (
            f"您的 SJTU-Skipper 登录验证码为：{code}\n"
            f"验证码 {ttl_minutes} 分钟内有效，请勿泄露给他人。"
        )
        try:
            self._email_sender(normalized, subject, body)
        except Exception:
            self.db.cancel_email_delivery(normalized, digest, ts)
            raise
        return {
            "ok": True,
            "email": normalized,
            "expires_in": int(self.email_code_ttl_seconds),
            "cooldown": int(self.email_resend_cooldown_seconds),
        }

    def login_with_email(
        self,
        email: str,
        code: str,
        *,
        now: float | None = None,
    ) -> tuple[str, dict[str, Any]]:
        normalized = normalize_sjtu_email(email)
        clean_code = (code or "").strip()
        if not clean_code:
            raise AuthError("请输入邮箱验证码。", status_code=400)
        ts = time.time() if now is None else float(now)
        if not self.db.consume_email_code(
            normalized,
            hash_email_code(normalized, clean_code),
            now=ts,
            max_attempts=self.email_max_attempts,
        ):
            raise AuthError("验证码无效或已过期，请重新获取．", status_code=401)
        with self.permissions.lock:
            user = self.db.upsert_email_user(
                normalized,
                authorize=self._authorize_login,
                initial_stt=self.initial_stt_credits,
                initial_llm=self.initial_llm_credits,
            )
            return self._session(user)

    def session_identity(self, raw_token: str | None) -> tuple[str, int] | None:
        if not raw_token:
            return None
        try:
            token = jwt.decode(raw_token, self._token_key, registry=_TOKEN_JWE)
            _TOKEN_CLAIMS.validate(token.claims)
        except (JoseError, ValueError):
            return None
        subject = token.claims["sub"]
        if not isinstance(subject, str) or not subject:
            return None
        return subject, token.claims["exp"]

    def authenticate_token(self, raw_token: str | None) -> dict[str, Any] | None:
        identity = self.session_identity(raw_token)
        return self.db.get_user(identity[0]) if identity else None

    def assert_scope_access(self, user_id: str, scope_kind: str, scope_id: str) -> None:
        if self.db.scope_owned_by_others(user_id, scope_kind, scope_id):
            raise ScopeForbiddenError("无权访问其他用户的课程或课次资源。")


__all__ = [
    "DEFAULT_CANVAS_BASE_URL",
    "SESSION_COOKIE_NAME",
    "AuthError",
    "AuthService",
    "CanvasIdentity",
    "CanvasVerifier",
    "EmailSender",
    "RateLimitError",
    "ScopeForbiddenError",
    "SmtpConfig",
    "build_smtp_sender",
    "hash_email_code",
    "normalize_sjtu_email",
    "verify_canvas_token_http",
]
