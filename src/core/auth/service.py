"""Authentication service: Canvas Token verification, encrypted storage, sessions, and rate limits."""

from __future__ import annotations

import collections
import hashlib
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import httpx2

from core.db.central import (
    DEFAULT_INITIAL_LLM_CREDITS,
    DEFAULT_INITIAL_STT_SECONDS,
    CentralDB,
)
from integrations.sjtu_canvas_assistant.config import _clean_base_url

from .crypto import SecretBox

SESSION_COOKIE_NAME = "skipper_session"
DEFAULT_CANVAS_BASE_URL = "https://oc.sjtu.edu.cn"


class AuthError(RuntimeError):
    """Authentication or authorization error carrying an HTTP status code."""

    def __init__(self, message: str, *, status_code: int = 401) -> None:
        super().__init__(message)
        self.status_code = status_code


class RateLimitError(AuthError):
    """Raised when login attempts from a client IP exceed the sliding window limit."""

    def __init__(self, message: str = "登录请求过于频繁，请稍后再试。") -> None:
        super().__init__(message, status_code=429)


class ScopeForbiddenError(AuthError):
    """Raised when a user accesses a resource owned by another user."""

    def __init__(self, message: str = "无权访问该资源。") -> None:
        super().__init__(message, status_code=403)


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


class LoginRateLimiter:
    """Thread-safe per-IP sliding window rate limiter for ``/api/auth/login``."""

    def __init__(self, *, max_attempts: int = 10, window_seconds: float = 60.0) -> None:
        self.max_attempts = max(1, int(max_attempts))
        self.window_seconds = max(1.0, float(window_seconds))
        self._lock = threading.Lock()
        self._attempts: dict[str, collections.deque[float]] = {}

    def check_and_record(self, ip: str, *, now: float | None = None) -> None:
        ts = time.monotonic() if now is None else float(now)
        key = ip or "unknown"
        cutoff = ts - self.window_seconds
        with self._lock:
            dq = self._attempts.setdefault(key, collections.deque())
            while dq and dq[0] <= cutoff:
                dq.popleft()
            if len(dq) >= self.max_attempts:
                raise RateLimitError()
            dq.append(ts)

    def reset(self, ip: str | None = None) -> None:
        with self._lock:
            if ip is None:
                self._attempts.clear()
            else:
                self._attempts.pop(ip, None)


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


class AuthService:
    """Coordinates Canvas authentication, secret encryption, sessions, and ownership checks."""

    def __init__(
        self,
        db: CentralDB,
        secret_box: SecretBox,
        *,
        verifier: CanvasVerifier | None = None,
        rate_limiter: LoginRateLimiter | None = None,
        session_ttl_seconds: float = 7 * 86400.0,
        initial_stt_credits: int = DEFAULT_INITIAL_STT_SECONDS,
        initial_llm_credits: int = DEFAULT_INITIAL_LLM_CREDITS,
        default_canvas_base_url: str = DEFAULT_CANVAS_BASE_URL,
    ) -> None:
        self.db = db
        self.secret_box = secret_box
        self._verifier = verifier or (
            lambda token, base_url: verify_canvas_token_http(token, base_url)
        )
        self.rate_limiter = rate_limiter or LoginRateLimiter()
        self.session_ttl_seconds = float(session_ttl_seconds)
        self.initial_stt_credits = int(initial_stt_credits)
        self.initial_llm_credits = int(initial_llm_credits)
        self.default_canvas_base_url = _clean_base_url(
            default_canvas_base_url or DEFAULT_CANVAS_BASE_URL
        )

    def set_verifier(self, verifier: CanvasVerifier) -> None:
        self._verifier = verifier

    def login(
        self,
        canvas_token: str,
        *,
        canvas_base_url: str = "",
        client_ip: str = "127.0.0.1",
    ) -> tuple[str, dict[str, Any]]:
        self.rate_limiter.check_and_record(client_ip)
        token = (canvas_token or "").strip()
        if not token:
            raise AuthError("请填写 Canvas Token。", status_code=400)
        base_url = _clean_base_url(canvas_base_url or self.default_canvas_base_url)
        identity = self._verifier(token, base_url)
        encrypted = self.secret_box.encrypt(
            token, aad=f"canvas:{identity.canvas_user_id}"
        )
        user = self.db.upsert_canvas_user(
            identity.canvas_user_id,
            login_id=identity.login_id,
            display_name=identity.display_name,
            encrypted_token=encrypted,
            initial_stt=self.initial_stt_credits,
            initial_llm=self.initial_llm_credits,
        )
        if user.get("status") != "active":
            raise AuthError("该账号已被禁用。", status_code=403)
        raw_session = secrets.token_urlsafe(32)
        self.db.create_session(
            hash_session_token(raw_session),
            user["id"],
            ttl_seconds=self.session_ttl_seconds,
        )
        credits = self.db.get_balances(user["id"])
        return raw_session, {
            "user": user,
            "credits": credits,
            "canvas_base_url": base_url,
        }

    def authenticate_session(self, raw_token: str | None) -> dict[str, Any] | None:
        if not raw_token or not isinstance(raw_token, str):
            return None
        return self.db.get_session_user(hash_session_token(raw_token))

    def logout(self, raw_token: str | None) -> bool:
        if not raw_token:
            return False
        return self.db.delete_session(hash_session_token(raw_token))

    def get_decrypted_canvas_token(self, user_id: str) -> str:
        user = self.db.get_user(user_id)
        if user is None:
            return ""
        encrypted = self.db.get_encrypted_canvas_token(user_id)
        if not encrypted:
            return ""
        return self.secret_box.decrypt(
            encrypted, aad=f"canvas:{user['canvas_user_id']}"
        )

    def get_user_status(self, user_id: str) -> dict[str, Any]:
        user = self.db.get_user(user_id)
        if user is None:
            raise AuthError("用户不存在。", status_code=401)
        return {
            "user": user,
            "credits": self.db.get_balances(user_id),
        }

    def assert_scope_access(
        self, user_id: str, scope_kind: str, scope_id: str
    ) -> None:
        if self.db.scope_owned_by_others(user_id, scope_kind, scope_id):
            raise ScopeForbiddenError("无权访问其他用户的课程或课次资源。")


__all__ = [
    "AuthError",
    "AuthService",
    "CanvasIdentity",
    "CanvasVerifier",
    "DEFAULT_CANVAS_BASE_URL",
    "LoginRateLimiter",
    "RateLimitError",
    "SESSION_COOKIE_NAME",
    "ScopeForbiddenError",
    "hash_session_token",
    "verify_canvas_token_http",
]
