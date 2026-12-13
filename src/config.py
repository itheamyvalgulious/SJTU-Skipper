from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from applog import LogLevel, parse_log_level

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data" / "agent"

# Shared HTTP drain and plugin teardown deadline, in seconds.
SHUTDOWN_TIMEOUT = 5


@dataclass(slots=True)
class AppConfig:
    """Runtime configuration loaded from ``./config.yaml``.

    Per-user editable preferences live in ``data_dir/users/<user_id>/settings.json``;
    runtime-editable server settings live in ``data_dir/server_settings.json``.
    """

    data_dir: Path = DATA_DIR
    host: str = "127.0.0.1"
    port: int = 8765
    log_level: LogLevel = LogLevel.INFO
    plugins: list[str] = field(default_factory=list)
    enable_input: bool = True
    enable_stt: bool = True
    enable_vlm: bool = True
    enable_notes: bool = True
    enable_semester: bool = True
    config_file: Path | None = None
    admin_username: str = "admin"
    admin_password: str = ""
    cookie_secure: bool = True
    session_ttl_seconds: float = 7 * 86400.0
    initial_stt_credits: int = 36000
    initial_llm_credits: int = 1_000_000
    canvas_base_url: str = "https://oc.sjtu.edu.cn"
    email_code_ttl_seconds: float = 600.0
    email_resend_cooldown_seconds: float = 60.0
    email_max_attempts: int = 5
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_from_name: str = "SJTU-Skipper"
    email_subject: str = "SJTU-Skipper 登录验证码"
    smtp_use_ssl: bool = True
    email_dev_mode: bool = False
    telemetry: dict[str, Any] = field(default_factory=dict)
    platform_llm: dict[str, Any] = field(default_factory=dict)
    server_settings: dict[str, Any] = field(default_factory=dict)
    user_defaults: dict[str, Any] = field(default_factory=dict)

    def resolve(self) -> AppConfig:
        self.data_dir = Path(self.data_dir).expanduser().resolve()
        return self

    @property
    def central_db_path(self) -> Path:
        return self.data_dir / "central.sqlite3"

    @property
    def users_dir(self) -> Path:
        return self.data_dir / "users"

    @property
    def server_settings_path(self) -> Path:
        return self.data_dir / "server_settings.json"

    @property
    def runtime_dir(self) -> Path:
        return self.data_dir / "runtime"

    @property
    def settings_path(self) -> Path:
        from core.context import get_current_user_id

        uid = get_current_user_id()
        return self.users_dir / str(uid) / "settings.json"

    @property
    def classes_dir(self) -> Path:
        from core.context import get_current_user_id

        uid = get_current_user_id()
        return self.users_dir / str(uid) / "classes"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.users_dir, self.cache_dir):
            path.mkdir(parents=True, exist_ok=True)
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.runtime_dir, 0o700)
        except OSError:
            pass


def _coerce_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"1", "true", "yes", "on", "y"}


def _as_dict(raw: Mapping[str, Any], key: str) -> dict[str, Any]:
    val = raw.get(key)
    return dict(val) if isinstance(val, Mapping) else {}


def load_config(
    *,
    data_dir: str | Path | None = None,
    host: str | None = None,
    port: int | None = None,
    config_file: str | Path | None = None,
) -> AppConfig:
    """Build an :class:`AppConfig` exclusively from ``./config.yaml`` (or *config_file*)."""

    cfg = AppConfig()
    candidate = Path(config_file) if config_file else PROJECT_ROOT / "config.yaml"
    if candidate.exists():
        loaded = yaml.safe_load(candidate.read_text(encoding="utf-8"))
        if loaded is None:
            loaded = {}
        if not isinstance(loaded, Mapping):
            raise ValueError(f"{candidate} must contain a YAML mapping")

        server_section = _as_dict(loaded, "server")
        admin_section = _as_dict(loaded, "admin")
        auth_section = _as_dict(loaded, "auth")
        quota_section = _as_dict(loaded, "quota")
        email_section = _as_dict(loaded, "email")

        if "data_dir" in server_section:
            cfg.data_dir = Path(server_section["data_dir"])
        if "host" in server_section:
            cfg.host = str(server_section["host"])
        if "port" in server_section:
            cfg.port = int(server_section["port"])
        if "log_level" in server_section:
            cfg.log_level = parse_log_level(server_section["log_level"])
        if "plugins" in server_section and isinstance(server_section["plugins"], list):
            cfg.plugins = [str(item) for item in server_section["plugins"]]
        cfg.enable_input = _coerce_bool(
            server_section.get("enable_input"), cfg.enable_input
        )
        cfg.enable_stt = _coerce_bool(server_section.get("enable_stt"), cfg.enable_stt)
        cfg.enable_vlm = _coerce_bool(server_section.get("enable_vlm"), cfg.enable_vlm)
        cfg.enable_notes = _coerce_bool(
            server_section.get("enable_notes"), cfg.enable_notes
        )
        cfg.enable_semester = _coerce_bool(
            server_section.get("enable_semester"), cfg.enable_semester
        )

        if "username" in admin_section:
            cfg.admin_username = str(admin_section["username"]).strip() or "admin"
        if "password" in admin_section:
            cfg.admin_password = str(admin_section["password"])

        cfg.cookie_secure = _coerce_bool(
            auth_section.get("cookie_secure"), cfg.cookie_secure
        )
        if "session_ttl_seconds" in auth_section:
            cfg.session_ttl_seconds = float(auth_section["session_ttl_seconds"])
        if "canvas_base_url" in auth_section:
            cfg.canvas_base_url = str(auth_section["canvas_base_url"]).strip()
        if "email_code_ttl_seconds" in auth_section:
            cfg.email_code_ttl_seconds = float(auth_section["email_code_ttl_seconds"])
        if "email_resend_cooldown_seconds" in auth_section:
            cfg.email_resend_cooldown_seconds = float(
                auth_section["email_resend_cooldown_seconds"]
            )
        if "email_max_attempts" in auth_section:
            cfg.email_max_attempts = int(auth_section["email_max_attempts"])

        if "initial_stt_credits" in quota_section:
            cfg.initial_stt_credits = int(quota_section["initial_stt_credits"])
        if "initial_llm_credits" in quota_section:
            cfg.initial_llm_credits = int(quota_section["initial_llm_credits"])

        if "smtp_host" in email_section:
            cfg.smtp_host = str(email_section["smtp_host"]).strip()
        if "smtp_port" in email_section:
            cfg.smtp_port = int(email_section["smtp_port"])
        if "smtp_user" in email_section:
            cfg.smtp_user = str(email_section["smtp_user"]).strip()
        if "smtp_password" in email_section:
            cfg.smtp_password = str(email_section["smtp_password"])
        if "smtp_from" in email_section:
            cfg.smtp_from = str(email_section["smtp_from"]).strip()
        if "smtp_from_name" in email_section:
            cfg.smtp_from_name = str(email_section["smtp_from_name"]).strip()
        if "subject" in email_section:
            cfg.email_subject = (
                str(email_section["subject"]).strip() or cfg.email_subject
            )
        if "smtp_use_ssl" in email_section:
            cfg.smtp_use_ssl = _coerce_bool(
                email_section["smtp_use_ssl"], cfg.smtp_use_ssl
            )
        if "dev_mode" in email_section:
            cfg.email_dev_mode = _coerce_bool(
                email_section["dev_mode"], cfg.email_dev_mode
            )

        cfg.telemetry = _as_dict(loaded, "telemetry")
        cfg.platform_llm = _as_dict(loaded, "platform_llm")
        cfg.server_settings = _as_dict(loaded, "server_settings")
        cfg.user_defaults = _as_dict(loaded, "user_defaults")
        cfg.config_file = candidate

    if data_dir is not None:
        cfg.data_dir = Path(data_dir)
    if host is not None:
        cfg.host = host
    if port is not None:
        cfg.port = port

    cfg.resolve()
    cfg.ensure_dirs()
    return cfg
