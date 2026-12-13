"""Admin desk sign-in.

The password is not stored. Only a scrypt hash is kept here, and the session
cookie is an HMAC over that hash. Nothing in this module prints a password.
"""

from __future__ import annotations

import hashlib
import hmac
import time

ADMIN_EMAIL = "ericnans@gmail.com"
_N = 16384
_R = 8
_P = 1
_SALT = bytes.fromhex("36572062eb6bb76616f917695de92ca4")
_HASH = bytes.fromhex("eebab217128897a921530cdf3218f12eac60a92c9237f23db91303e9ccf99099")
_COOKIE = "store_chief_admin"
_TTL = 12 * 60 * 60


def credentials_match(email: object, password: object) -> bool:
    """True when both the email and the password match. Always runs scrypt."""
    if isinstance(email, str):
        email_bytes = email.strip().lower().encode("utf-8")
    else:
        email_bytes = b""
    if isinstance(password, str) and len(password.encode("utf-8")) <= 200:
        password_bytes = password.encode("utf-8")
    else:
        password_bytes = b""
    email_ok = hmac.compare_digest(email_bytes, ADMIN_EMAIL.encode("utf-8"))
    try:
        digest = hashlib.scrypt(
            password_bytes,
            salt=_SALT,
            n=_N,
            r=_R,
            p=_P,
            dklen=len(_HASH),
            maxmem=32 * 1024 * 1024,
        )
    except (ValueError, TypeError):
        digest = b"\x00" * len(_HASH)
    password_ok = hmac.compare_digest(digest, _HASH)
    return bool(email_ok and password_ok)


def issue_session(now: float | None = None) -> str:
    exp = int((time.time() if now is None else now) + _TTL)
    payload = f"v1.{exp}"
    sig = hmac.new(_HASH, payload.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def session_ok(cookie_header: object, now: float | None = None) -> bool:
    if not isinstance(cookie_header, str) or not cookie_header:
        return False
    token = ""
    for part in cookie_header.split(";"):
        name, _, value = part.strip().partition("=")
        if name == _COOKIE and value:
            token = value.strip()
            break
    payload, dot, sig = token.rpartition(".")
    if not dot or not payload.startswith("v1.") or len(sig) != 64:
        return False
    expected = hmac.new(_HASH, payload.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return False
    try:
        exp = int(payload.split(".", 1)[1])
    except ValueError:
        return False
    current = time.time() if now is None else now
    return exp >= current


def cookie_name() -> str:
    return _COOKIE
