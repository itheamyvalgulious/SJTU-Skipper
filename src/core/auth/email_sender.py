"""Free SMTP email sender and dev-mode logger for verification code delivery."""

from __future__ import annotations

import logging
import smtplib
from collections.abc import Callable
from dataclasses import dataclass
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import parseaddr

logger = logging.getLogger("lecture_agent.auth")

EmailSender = Callable[[str, str, str], None]


@dataclass(frozen=True, slots=True)
class SmtpConfig:
    """SMTP delivery settings for email verification codes."""

    host: str = ""
    port: int = 465
    username: str = ""
    password: str = ""
    from_addr: str = ""
    from_name: str = ""
    use_ssl: bool = True
    dev_mode: bool = False
    timeout: float = 15.0


def build_smtp_sender(config: SmtpConfig) -> EmailSender:
    """Build an :data:`EmailSender` from *config* (SMTP or local dev log)."""
    host = config.host.strip()
    port = int(config.port or (465 if config.use_ssl else 587))
    username = config.username.strip()
    password = config.password
    from_addr = (config.from_addr or username).strip()
    parsed_name, parsed_addr = parseaddr(from_addr or "noreply@sjtu-skipper.local")
    display_name = config.from_name.strip() or parsed_name.strip()
    addr_spec = parsed_addr.strip() or "noreply@sjtu-skipper.local"
    from_header: str | Address = (
        Address(display_name=display_name, addr_spec=addr_spec)
        if display_name
        else addr_spec
    )

    def _send(to_email: str, subject: str, body: str) -> None:
        from .service import AuthError

        if not host:
            if config.dev_mode:
                logger.warning(
                    "[DEV EMAIL] From=%s | To=%s | Subject=%s | Body=%s",
                    from_header,
                    to_email,
                    subject,
                    body,
                )
                return
            raise AuthError(
                "邮件服务未配置，请联系管理员在 agent.toml [email] 或环境变量 SKIPPER_SMTP_* 中配置免费 SMTP（如 QQ/163/Gmail/Brevo）。",
                status_code=503,
            )

        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = from_header
        msg["To"] = to_email
        msg.set_content(body, charset="utf-8")

        try:
            if config.use_ssl:
                with smtplib.SMTP_SSL(host, port, timeout=config.timeout) as smtp:
                    if username and password:
                        smtp.login(username, password)
                    smtp.send_message(msg)
            else:
                with smtplib.SMTP(host, port, timeout=config.timeout) as smtp:
                    smtp.ehlo()
                    smtp.starttls()
                    smtp.ehlo()
                    if username and password:
                        smtp.login(username, password)
                    smtp.send_message(msg)
        except (OSError, smtplib.SMTPException) as exc:
            logger.exception("Failed to send verification email to %s", to_email)
            raise AuthError(
                "验证码邮件发送失败，请稍后重试。", status_code=502
            ) from exc

    return _send


__all__ = [
    "EmailSender",
    "SmtpConfig",
    "build_smtp_sender",
]
