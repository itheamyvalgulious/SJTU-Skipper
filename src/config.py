from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from applog import LogLevel, parse_log_level

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data" / "agent"

# Shared HTTP drain and plugin teardown deadline, in seconds.
SHUTDOWN_TIMEOUT = 5


def _load_env() -> None:
    for candidate in (PROJECT_ROOT / ".env",):
        if candidate.exists():
            load_dotenv(candidate, override=False)


@dataclass(slots=True)
class AppConfig:
    """Runtime configuration.

    Values here are process-level; per-user editable runtime settings live in
    ``data_dir/users/<user_id>/settings.json`` and are managed by the settings plugin.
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
    master_key: str = ""
    cookie_secure: bool = True
    session_ttl_seconds: float = 7 * 86400.0
    initial_stt_credits: int = 36000
    initial_llm_credits: int = 1_000_000
    canvas_base_url: str = "https://oc.sjtu.edu.cn"
    platform_llm_base_url: str = "https://models.sjtu.edu.cn/api/v1"
    platform_llm_api_key: str = ""
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_ssl: bool = True
    email_dev_mode: bool = False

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


def load_config(
    *,
    data_dir: str | Path | None = None,
    host: str | None = None,
    port: int | None = None,
    config_file: str | Path | None = None,
) -> AppConfig:
    """Build an :class:`AppConfig` from env vars and an optional TOML file."""

    _load_env()
    cfg = AppConfig()
    candidate = Path(config_file) if config_file else PROJECT_ROOT / "agent.toml"
    if candidate.exists():
        with candidate.open("rb") as fh:
            raw = tomllib.load(fh)
        section = raw.get("agent", raw)
        auth_section = raw.get("auth", {}) if isinstance(raw.get("auth"), dict) else {}
        quota_section = (
            raw.get("quota", {}) if isinstance(raw.get("quota"), dict) else {}
        )
        llm_section = raw.get("llm", {}) if isinstance(raw.get("llm"), dict) else {}
        email_section = (
            raw.get("email", {}) if isinstance(raw.get("email"), dict) else {}
        )
        cfg.data_dir = Path(section.get("data_dir", cfg.data_dir))
        cfg.host = str(section.get("host", cfg.host))
        cfg.port = int(section.get("port", cfg.port))
        cfg.log_level = parse_log_level(section.get("log_level", cfg.log_level))
        cfg.plugins = list(section.get("plugins", cfg.plugins))
        cfg.enable_input = _coerce_bool(section.get("enable_input"), cfg.enable_input)
        cfg.enable_stt = _coerce_bool(section.get("enable_stt"), cfg.enable_stt)
        cfg.enable_vlm = _coerce_bool(section.get("enable_vlm"), cfg.enable_vlm)
        cfg.enable_notes = _coerce_bool(section.get("enable_notes"), cfg.enable_notes)
        cfg.enable_semester = _coerce_bool(
            section.get("enable_semester"), cfg.enable_semester
        )
        cfg.cookie_secure = _coerce_bool(
            auth_section.get("cookie_secure", section.get("cookie_secure")),
            cfg.cookie_secure,
        )
        if "session_ttl_seconds" in auth_section:
            cfg.session_ttl_seconds = float(auth_section["session_ttl_seconds"])
        if "canvas_base_url" in auth_section:
            cfg.canvas_base_url = str(auth_section["canvas_base_url"])
        if "initial_stt_credits" in quota_section:
            cfg.initial_stt_credits = int(quota_section["initial_stt_credits"])
        if "initial_llm_credits" in quota_section:
            cfg.initial_llm_credits = int(quota_section["initial_llm_credits"])
        if "platform_base_url" in llm_section:
            cfg.platform_llm_base_url = str(llm_section["platform_base_url"]).strip()
        if "platform_api_key" in llm_section:
            cfg.platform_llm_api_key = str(llm_section["platform_api_key"]).strip()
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
        if "smtp_use_ssl" in email_section:
            cfg.smtp_use_ssl = _coerce_bool(
                email_section["smtp_use_ssl"], cfg.smtp_use_ssl
            )
        if "dev_mode" in email_section:
            cfg.email_dev_mode = _coerce_bool(
                email_section["dev_mode"], cfg.email_dev_mode
            )
        cfg.config_file = candidate

    if data_dir is not None:
        cfg.data_dir = Path(data_dir)
    if host is not None:
        cfg.host = host
    if port is not None:
        cfg.port = port
    cfg.data_dir = Path(os.environ.get("LECTURE_AGENT_DATA_DIR", cfg.data_dir))
    cfg.host = os.environ.get("LECTURE_AGENT_HOST", cfg.host)
    cfg.port = int(os.environ.get("LECTURE_AGENT_PORT", cfg.port))
    cfg.log_level = parse_log_level(
        os.environ.get("LECTURE_AGENT_LOG_LEVEL", cfg.log_level)
    )
    cfg.master_key = (
        os.environ.get("SKIPPER_MASTER_KEY")
        or os.environ.get("LECTURE_AGENT_MASTER_KEY")
        or cfg.master_key
    ).strip()
    if "SKIPPER_COOKIE_SECURE" in os.environ:
        cfg.cookie_secure = _coerce_bool(
            os.environ["SKIPPER_COOKIE_SECURE"], cfg.cookie_secure
        )
    if "SKIPPER_INITIAL_STT_CREDITS" in os.environ:
        cfg.initial_stt_credits = int(os.environ["SKIPPER_INITIAL_STT_CREDITS"])
    if "SKIPPER_INITIAL_LLM_CREDITS" in os.environ:
        cfg.initial_llm_credits = int(os.environ["SKIPPER_INITIAL_LLM_CREDITS"])
    if "CANVAS_BASE_URL" in os.environ and os.environ["CANVAS_BASE_URL"].strip():
        cfg.canvas_base_url = os.environ["CANVAS_BASE_URL"].strip()
    if (
        "SKIPPER_PLATFORM_LLM_BASE_URL" in os.environ
        and os.environ["SKIPPER_PLATFORM_LLM_BASE_URL"].strip()
    ):
        cfg.platform_llm_base_url = os.environ["SKIPPER_PLATFORM_LLM_BASE_URL"].strip()
    if (
        "SKIPPER_PLATFORM_LLM_API_KEY" in os.environ
        and os.environ["SKIPPER_PLATFORM_LLM_API_KEY"].strip()
    ):
        cfg.platform_llm_api_key = os.environ["SKIPPER_PLATFORM_LLM_API_KEY"].strip()
    if "SKIPPER_SMTP_HOST" in os.environ and os.environ["SKIPPER_SMTP_HOST"].strip():
        cfg.smtp_host = os.environ["SKIPPER_SMTP_HOST"].strip()
    if "SKIPPER_SMTP_PORT" in os.environ and os.environ["SKIPPER_SMTP_PORT"].strip():
        cfg.smtp_port = int(os.environ["SKIPPER_SMTP_PORT"])
    if "SKIPPER_SMTP_USER" in os.environ and os.environ["SKIPPER_SMTP_USER"].strip():
        cfg.smtp_user = os.environ["SKIPPER_SMTP_USER"].strip()
    if "SKIPPER_SMTP_PASSWORD" in os.environ and os.environ["SKIPPER_SMTP_PASSWORD"]:
        cfg.smtp_password = os.environ["SKIPPER_SMTP_PASSWORD"]
    if "SKIPPER_SMTP_FROM" in os.environ and os.environ["SKIPPER_SMTP_FROM"].strip():
        cfg.smtp_from = os.environ["SKIPPER_SMTP_FROM"].strip()
    if "SKIPPER_SMTP_USE_SSL" in os.environ:
        cfg.smtp_use_ssl = _coerce_bool(
            os.environ["SKIPPER_SMTP_USE_SSL"], cfg.smtp_use_ssl
        )
    if "SKIPPER_EMAIL_DEV_MODE" in os.environ:
        cfg.email_dev_mode = _coerce_bool(
            os.environ["SKIPPER_EMAIL_DEV_MODE"], cfg.email_dev_mode
        )
    cfg.resolve()
    cfg.ensure_dirs()
    return cfg
