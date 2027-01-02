"""Version 1 contact matching and contact preferences (also used by 0017)."""
from hashlib import sha256
import json
import re
from unicodedata import normalize
from urllib.parse import urlsplit


BLOCKED = frozenset({"do_not_contact", "unsubscribed", "disqualified", "needs_review"})


def _fold(value: str | None) -> str:
    return " ".join(normalize("NFKC", value or "").casefold().split())


def normalize_email(value: str | None) -> str | None:
    if not value or not value.strip():
        return None
    email = _fold(value)
    local, _, domain = email.partition("@")
    if (len(email) > 254 or not 1 <= len(local) <= 64 or "." not in domain
            or local.startswith(".") or local.endswith(".") or ".." in local
            or not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+", local)
            or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part)
                       for part in domain.split("."))):
        raise ValueError("Enter a valid contact email, such as sam@example.com.")
    return email


def contact_key(*, company_name: str, website: str | None = None, contact_email: str | None = None,
                contact_name: str | None = None) -> str:
    """Email wins. Without email, never conflate two different named contacts."""
    email = _fold(contact_email)
    if email:
        identity = ["email", email]
    else:
        url = _fold(website)
        try:
            host = urlsplit(url if "://" in url else "//" + url).hostname or ""
        except ValueError:
            host = url
        identity = ["company", _fold(company_name), host.removeprefix("www.").rstrip("."), _fold(contact_name)]
    return sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()


def normalize_status(value: str | None) -> str:
    key = re.sub(r"[\s_-]+", "", _fold(value))
    if key in {"", "new", "active", "subscribed", "optin", "optedin", "contactable", "oktocontact"}:
        return "new"
    if key in {"donotcontact", "dontcontact", "dnc", "nocontact", "donotemail", "blocked", "suppress", "suppressed"}:
        return "do_not_contact"
    if key in {"unsubscribe", "unsubscribed", "optout", "optedout"}:
        return "unsubscribed"
    if key == "disqualified":
        return "disqualified"
    return "needs_review"
