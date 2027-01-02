"""Self-service sign-up with an emailed code, and one-click guest access.

Sign-up creates an unverified account (username = email) and issues a
6-digit code. The account cannot sign in until the code is entered:
* only a hash of the code is stored, bound to the account;
* it expires after CODE_TTL_MINUTES and allows MAX_CODE_ATTEMPTS wrong tries;
* a new code can be sent only after RESEND_COOLDOWN_SECONDS.
Responses never reveal whether an address already has an account.

Guest access creates a temporary sample workspace per visitor. Guests can
practice the allowed workflow using local simulation even if operators use
live integrations. Both features are off unless enabled in settings.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.integrations.email import delivery_mode
from app.models.auth import (
    CREATED_VIA_GUEST,
    CREATED_VIA_SIGNUP,
    ROLE_GUEST,
    ROLE_VIEWER,
    ROLES,
    EmailVerification,
    User,
    UserSession,
)
from app.services.auth import (
    _aware,
    _event,
    _limit_peer,
    _now,
    hash_password,
    normalize_username,
    set_password,
    start_session,
    validate_new_password,
)
from app.services.guest_demo import provision_guest

CODE_TTL_MINUTES = 10
MAX_CODE_ATTEMPTS = 5
RESEND_COOLDOWN_SECONDS = 60
GUEST_PASSWORD_HASH = "!"  # not a valid hash: a guest can never sign in with a password
EMAIL_PATTERN = re.compile(r"^[^@\s]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,63}$")


class FeatureDisabled(Exception):
    pass


class DomainNotAllowed(Exception):
    pass


class VerificationFailed(Exception):
    pass


def normalize_email(email: str) -> str:
    value = normalize_username(email)
    if len(value) > 254 or not EMAIL_PATTERN.match(value):
        raise ValueError("Enter a valid email address.")
    return value


def signup_available() -> bool:
    return settings.self_signup_enabled and delivery_mode() != "disabled"


def _code_hash(user: User, code: str, *, recovery: bool = False) -> str:
    if recovery:
        # A password change (including one by the CLI) invalidates any
        # outstanding reset code. A signup code never authorizes a reset.
        return hmac.new(user.password_hash.encode(),
                        f"gtmflow-password-reset:{user.id}:{code}".encode(), hashlib.sha256).hexdigest()
    return hashlib.sha256(f"gtmflow-email-code:{user.id}:{code}".encode()).hexdigest()


def _lock_account(session: Session, address: str) -> User | None:
    # Serialize issue and consumption, including failed-attempt increments.
    # This uses the same portable row lock as login (SQLite ignores FOR UPDATE).
    return session.scalar(update(User).where(User.username == address)
                          .values(username=User.username).returning(User)
                          .execution_options(populate_existing=True))


def _eligible_account(session: Session, address: str, *, recovery: bool) -> User | None:
    user = _lock_account(session, address)
    if user is None or not user.is_active or user.created_via != CREATED_VIA_SIGNUP:
        return None
    return user if (user.email_verified_at is not None) == recovery else None


def _issue_code(session: Session, user: User, *, recovery: bool = False) -> str | None:
    """A new code for `user`, or None while the resend cooldown runs."""
    now = _now()
    row = session.get(EmailVerification, user.id)
    if row is not None and now - _aware(row.last_sent_at) < timedelta(seconds=RESEND_COOLDOWN_SECONDS):
        return None
    code = f"{secrets.randbelow(10**6):06d}"
    if row is None:
        row = EmailVerification(user_id=user.id)
        session.add(row)
    row.code_hash = _code_hash(user, code, recovery=recovery)
    row.expires_at = now + timedelta(minutes=CODE_TTL_MINUTES)
    row.attempts = 0
    row.last_sent_at = now
    _event(session, "auth_password_reset_requested" if recovery else "auth_verification_code_sent", user.id)
    return code


def register(session: Session, email: str, password: str, *, client_ip: str | None) -> tuple[str, str] | None:
    """Create or refresh an unverified account. Returns (email, code) when a
    code should be emailed, None when nothing should be sent."""
    if not signup_available():
        raise FeatureDisabled()
    _limit_peer(session, client_ip, "signup")
    address = normalize_email(email)
    domain = address.rsplit("@", 1)[1]
    if settings.signup_allowed_email_domains and domain not in settings.signup_allowed_email_domains:
        raise DomainNotAllowed()
    validate_new_password(password)
    existing = _lock_account(session, address)
    replacing = existing is not None
    if existing is not None and (
        existing.created_via != CREATED_VIA_SIGNUP or existing.email_verified_at is not None or not existing.is_active
    ):
        session.rollback()
        return None  # already a verified (or CLI) account: say nothing
    if existing is None:
        role = settings.self_signup_role if settings.self_signup_role in ROLES else ROLE_VIEWER
        existing = User(username=address, password_hash=hash_password(password), role=role, is_active=True,
                        failed_login_count=0, password_changed_at=_now(), created_via=CREATED_VIA_SIGNUP)
        session.add(existing)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()  # a simultaneous sign-up for the same address won
            return None
        _event(session, "auth_user_signed_up", existing.id, role=role)
    code = _issue_code(session, existing)
    if code and replacing:
        # Only a newly issued code can accompany a replacement password.
        # A second registration during cooldown leaves the original pair intact.
        existing.password_hash = hash_password(password)
        existing.password_changed_at = _now()
    session.commit()
    return (address, code) if code else None


def resend_code(session: Session, email: str, *, client_ip: str | None) -> tuple[str, str] | None:
    if not signup_available():
        raise FeatureDisabled()
    _limit_peer(session, client_ip, "signup")
    try:
        address = normalize_email(email)
    except ValueError:
        return None
    user = _eligible_account(session, address, recovery=False)
    code = _issue_code(session, user) if user is not None else None
    session.commit()
    return (address, code) if code else None


def _consume_code(session: Session, email: str, code: str, *, recovery: bool) -> User:
    try:
        address = normalize_email(email)
    except ValueError:
        raise VerificationFailed() from None
    user = _eligible_account(session, address, recovery=recovery)
    row = session.get(EmailVerification, user.id) if user is not None else None
    if user is None or row is None or _aware(row.expires_at) <= _now() or row.attempts >= MAX_CODE_ATTEMPTS:
        session.rollback()
        raise VerificationFailed()
    if not hmac.compare_digest(_code_hash(user, code.strip(), recovery=recovery), row.code_hash):
        row.attempts += 1
        session.commit()
        raise VerificationFailed()
    # Delete in the same transaction as verifying the account or changing
    # the password. The account lock prevents concurrent reuse.
    session.delete(row)
    return user


def verify(session: Session, email: str, code: str, *, client_ip: str | None, user_agent: str | None,
           previous_token: str | None = None) -> tuple[User, str, UserSession]:
    if not signup_available():
        raise FeatureDisabled()
    _limit_peer(session, client_ip, "verify")
    user = _consume_code(session, email, code, recovery=False)
    now = _now()
    user.email_verified_at = now
    user.last_login_at = now
    _event(session, "auth_email_verified", user.id)
    token, session_row = start_session(session, user, client_ip=client_ip, user_agent=user_agent,
                                       previous_token=previous_token, now=now)
    return user, token, session_row


def forgot_password(session: Session, email: str, *, client_ip: str | None) -> tuple[str, str] | None:
    """Issue a one-time reset code for an active, verified signup mailbox."""
    if delivery_mode() == "disabled":
        raise FeatureDisabled()
    _limit_peer(session, client_ip, "password-request")
    try:
        address = normalize_email(email)
    except ValueError:
        return None
    user = _eligible_account(session, address, recovery=True)
    code = _issue_code(session, user, recovery=True) if user is not None else None
    session.commit()
    return (address, code) if code else None


def reset_password(session: Session, email: str, code: str, password: str, *, client_ip: str | None) -> None:
    if delivery_mode() == "disabled":
        raise FeatureDisabled()
    _limit_peer(session, client_ip, "password-reset")
    validate_new_password(password)
    user = _consume_code(session, email, code, recovery=True)
    set_password(session, user, password)  # also clears lockout and revokes every prior session
    session.commit()


def create_guest(session: Session, *, client_ip: str | None, user_agent: str | None,
                 previous_token: str | None = None) -> tuple[User, str, UserSession]:
    if not settings.guest_access_enabled:
        raise FeatureDisabled()
    _limit_peer(session, client_ip, "guest")
    now = _now()
    user = User(username=f"guest-{secrets.token_hex(5)}", password_hash=GUEST_PASSWORD_HASH, role=ROLE_GUEST,
                is_active=True, failed_login_count=0, password_changed_at=now, created_via=CREATED_VIA_GUEST,
                last_login_at=now)
    session.add(user)
    session.flush()
    _event(session, "auth_guest_created", user.id)
    # start_session commits. Prepare the workspace first so a failed seed
    # also rolls back this account and leaves the previous session intact.
    provision_guest(session, user)
    token, row = start_session(session, user, client_ip=client_ip, user_agent=user_agent,
                               previous_token=previous_token, hours=settings.guest_session_hours, now=now)
    return user, token, row
