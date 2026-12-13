"""Authentication service: Canvas Token verification, token storage, and sessions."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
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
from integrations.sjtu_canvas_assistant.config import _clean_base_url

from .email_sender import EmailSender, SmtpConfig, build_smtp_sender

SESSION_COOKIE_NAME = "skipper_session"
ADMIN_SESSION_COOKIE_NAME = "skipper_admin_session"
DEFAULT_CANVAS_BASE_URL = "https://oc.sjtu.edu.cn"
_TOKEN_JWE = JWERegistry(algorithms=["dir", "A256GCM"])
_TOKEN_CLAIMS = jwt.JWTClaimsRegistry(sub={"essential": True}, exp={"essential": True})
_ADMIN_CLAIMS = jwt.JWTClaimsRegistry(
    sub={"essential": True},
    role={"essential": True, "value": "admin"},
    exp={"essential": True},
)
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


class AuthService:
    """Coordinates Canvas authentication, sessions, and ownership checks."""

    def __init__(
        self,
        db: CentralDB,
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
        admin_username: str = "admin",
        admin_password: str = "",
    ) -> None:
        self.db = db
        self._verifier = verifier or (
            lambda token, base_url: verify_canvas_token_http(token, base_url)
        )
        self._token_key = OctKey.generate_key(256)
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
        self.admin_username = (admin_username or "admin").strip() or "admin"
        self.admin_password = str(admin_password or "")

    def set_email_sender(self, sender: EmailSender) -> None:
        self._email_sender = sender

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
        base_url = _clean_base_url(canvas_base_url or self.default_canvas_base_url)
        identity = self._verifier(token, base_url)
        user = self.db.upsert_canvas_user(
            identity.canvas_user_id,
            login_id=identity.login_id,
            display_name=identity.display_name,
            canvas_base_url=base_url,
            canvas_token=token,
            initial_stt=self.initial_stt_credits,
            initial_llm=self.initial_llm_credits,
        )
        if user.get("status") != "active":
            raise AuthError("该账号已被禁用。", status_code=403)
        raw_session = self.issue_token(user["id"])
        credits = self.db.get_balances(user["id"])
        return raw_session, {
            "user": user,
            "credits": credits,
        }

    def send_email_code(
        self,
        email: str,
        *,
        now: float | None = None,
    ) -> dict[str, Any]:
        normalized = normalize_sjtu_email(email)
        ts = time.time() if now is None else float(now)
        existing = self.db.get_email_code(normalized)
        if (
            existing is not None
            and ts - existing["last_sent_at"] < self.email_resend_cooldown_seconds
        ):
            raise RateLimitError("验证码发送过于频繁，请稍后再试。")
        code = f"{secrets.randbelow(1_000_000):06d}"
        ttl_minutes = max(1, int(self.email_code_ttl_seconds // 60))
        subject = self.email_subject
        body = (
            f"您的 SJTU-Skipper 登录验证码为：{code}\n"
            f"验证码 {ttl_minutes} 分钟内有效，请勿泄露给他人。"
        )
        self._email_sender(normalized, subject, body)
        self.db.save_email_code(
            normalized,
            hash_email_code(normalized, code),
            expires_at=ts + self.email_code_ttl_seconds,
            now=ts,
        )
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
        record = self.db.get_email_code(normalized)
        if record is None or ts > record["expires_at"]:
            if record is not None:
                self.db.delete_email_code(normalized)
            raise AuthError("验证码无效或已过期，请重新获取。", status_code=401)
        if record["attempts"] >= self.email_max_attempts:
            self.db.delete_email_code(normalized)
            raise AuthError("验证码错误次数过多，请重新获取。", status_code=401)
        expected_hash = hash_email_code(normalized, clean_code)
        if not hmac.compare_digest(record["code_hash"], expected_hash):
            attempts = self.db.increment_email_code_attempts(normalized)
            if attempts >= self.email_max_attempts:
                self.db.delete_email_code(normalized)
                raise AuthError("验证码错误次数过多，请重新获取。", status_code=401)
            raise AuthError("验证码错误，请重新输入。", status_code=401)

        self.db.delete_email_code(normalized)
        user = self.db.upsert_email_user(
            normalized,
            initial_stt=self.initial_stt_credits,
            initial_llm=self.initial_llm_credits,
        )
        if user.get("status") != "active":
            raise AuthError("该账号已被禁用。", status_code=403)
        raw_session = self.issue_token(user["id"])
        credits = self.db.get_balances(user["id"])
        return raw_session, {
            "user": user,
            "credits": credits,
        }

    def authenticate_token(self, raw_token: str | None) -> dict[str, Any] | None:
        if not raw_token:
            return None
        try:
            token = jwt.decode(raw_token, self._token_key, registry=_TOKEN_JWE)
            _TOKEN_CLAIMS.validate(token.claims)
        except (JoseError, ValueError):
            return None
        user = self.db.get_user(token.claims["sub"])
        if user is None or user["status"] != "active":
            return None
        return user

    def login_admin(self, username: str, password: str) -> tuple[str, str]:
        if not self.admin_password:
            raise AuthError(
                "管理员密码未配置，请在 ./config.yaml 的 admin.password 中设置。",
                status_code=503,
            )
        clean_user = (username or "").strip()
        if not clean_user or not password:
            raise AuthError("请输入管理员用户名和密码。", status_code=400)
        if not (
            hmac.compare_digest(clean_user, self.admin_username)
            and hmac.compare_digest(password, self.admin_password)
        ):
            raise AuthError("管理员用户名或密码错误。", status_code=401)
        token = jwt.encode(
            {"alg": "dir", "enc": "A256GCM", "typ": "JWT"},
            {
                "sub": self.admin_username,
                "role": "admin",
                "exp": int(time.time()) + self.session_ttl_seconds,
            },
            self._token_key,
            registry=_TOKEN_JWE,
        )
        return token, self.admin_username

    def authenticate_admin_token(self, raw_token: str | None) -> str | None:
        if not raw_token:
            return None
        try:
            token = jwt.decode(raw_token, self._token_key, registry=_TOKEN_JWE)
            _ADMIN_CLAIMS.validate(token.claims)
        except (JoseError, ValueError):
            return None
        subject = str(token.claims.get("sub") or "")
        if not subject or not hmac.compare_digest(subject, self.admin_username):
            return None
        return subject

    def get_user_status(self, user_id: str) -> dict[str, Any]:
        user = self.db.get_user(user_id)
        if user is None:
            raise AuthError("用户不存在。", status_code=401)
        return {
            "user": user,
            "credits": self.db.get_balances(user_id),
        }

    def assert_scope_access(self, user_id: str, scope_kind: str, scope_id: str) -> None:
        if self.db.scope_owned_by_others(user_id, scope_kind, scope_id):
            raise ScopeForbiddenError("无权访问其他用户的课程或课次资源。")


__all__ = [
    "ADMIN_SESSION_COOKIE_NAME",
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
