"""Account email. Local test codes require explicit development settings."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from typing import Literal

from app.core.config import settings

logger = logging.getLogger("gtmflow.email")
DeliveryMode = Literal["disabled", "smtp", "mock"]


class EmailDeliveryError(Exception):
    pass


def delivery_mode() -> DeliveryMode:
    if settings.smtp_host:
        return "smtp" if (settings.email_from or settings.smtp_username).strip() else "disabled"
    if settings.allow_test_email and not settings.session_cookie_secure:
        return "mock"
    return "disabled"


def send_verification_code(to: str, code: str, expires_minutes: int) -> None:
    _send_code(to, code, expires_minutes, "verification", "create an account")


def send_password_reset_code(to: str, code: str, expires_minutes: int) -> None:
    _send_code(to, code, expires_minutes, "password reset", "reset your password")


def _send_code(to: str, code: str, expires_minutes: int, purpose: str, action: str) -> None:
    mode = delivery_mode()
    if mode == "disabled":
        raise EmailDeliveryError("Email delivery is unavailable.")
    if mode == "mock":
        print(f"[mock email] {purpose} code for {to}: {code}", flush=True)
        return
    try:
        message = EmailMessage()
        message["From"] = settings.email_from or settings.smtp_username
        message["To"] = to
        message["Subject"] = f"Your GTMFlow {purpose} code"
        message.set_content(
            f"Your GTMFlow {purpose} code is {code}.\n\n"
            f"It expires in {expires_minutes} minutes. If you did not try to {action}, ignore this email.\n"
        )
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as smtp:
            if settings.smtp_starttls:
                smtp.starttls(context=ssl.create_default_context())
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password)
            smtp.send_message(message)
    except (OSError, smtplib.SMTPException, ValueError) as error:
        # Neither message contents nor the SMTP server's error text belongs
        # in logs or public responses.
        logger.warning("Account email delivery failed (%s)", type(error).__name__)
        raise EmailDeliveryError("The email could not be sent.") from None
