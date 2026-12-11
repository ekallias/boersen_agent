"""Owner login for the web view: scrypt password hash, signed session token, login rate limit.

The password hash comes from the environment variable BOERSEN_WEB_PASSWORD_HASH (never from the repo).
Create one with: python -m boersen_agent.web hash-password
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import time
from collections import defaultdict, deque

log = logging.getLogger(__name__)
COOKIE = "ba_session"
COOKIE_SECURE_ENV = "BOERSEN_WEB_COOKIE_SECURE"
SESSION_SECONDS = 12 * 3600
WINDOW_SECONDS = 600
MAX_FAILURES = 5


COOKIE_SECURE_ON = ("1", "true", "yes", "on")
COOKIE_SECURE_OFF = ("", "0", "false", "no", "off")


def cookie_secure_from_env() -> bool:
    """The Secure switch: off unless BOERSEN_WEB_COOKIE_SECURE is 1 (turn it on once HTTPS is in place).

    An unknown value stays off and logs a warning, so a typo is visible in the log.
    """
    raw = os.environ.get(COOKIE_SECURE_ENV, "").strip().lower()
    if raw in COOKIE_SECURE_ON:
        return True
    if raw not in COOKIE_SECURE_OFF:
        log.warning("%s has an unknown value; the cookie Secure flag stays off. Use 1 or 0.", COOKIE_SECURE_ENV)
    return False


def set_session_cookie(response, token: str, secure: bool) -> None:
    response.set_cookie(COOKIE, token, httponly=True, samesite="lax", max_age=SESSION_SECONDS, path="/",
                        secure=secure)


def hash_password(password: str, n: int = 2 ** 14, r: int = 8, p: int = 1) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    return f"scrypt${n}${r}${p}${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str | None) -> bool:
    if not stored:
        return False
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        candidate = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r),
                                   p=int(p), dklen=32)
        return hmac.compare_digest(candidate, bytes.fromhex(digest))
    except (ValueError, TypeError):
        return False


class Sessions:
    """Stateless signed tokens: '<expiry unix time>.<hmac>'. Restarting the service signs everyone out
    only when no fixed secret is set in BOERSEN_WEB_SECRET."""

    def __init__(self, secret: bytes):
        self.secret = secret

    def _sig(self, exp: str) -> str:
        return hmac.new(self.secret, exp.encode(), hashlib.sha256).hexdigest()

    def issue(self, now: float | None = None) -> str:
        exp = str(int((time.time() if now is None else now) + SESSION_SECONDS))
        return f"{exp}.{self._sig(exp)}"

    def valid(self, token: str | None, now: float | None = None) -> bool:
        if not token or "." not in token:
            return False
        exp_s, sig = token.split(".", 1)
        if not exp_s.isdigit() or not hmac.compare_digest(sig, self._sig(exp_s)):
            return False
        return int(exp_s) > (time.time() if now is None else now)

    def csrf_token(self, session: str | None) -> str:
        """The token a form must send (#68): an HMAC of the session cookie under the server secret. A page on
        another site cannot read the cookie or the token, so it cannot send a valid form."""
        if not session:
            return ""
        return hmac.new(self.secret, ("csrf:" + session).encode(), hashlib.sha256).hexdigest()

    def csrf_valid(self, session: str | None, given: str | None) -> bool:
        expected = self.csrf_token(session)
        if not expected or not given:
            return False
        return hmac.compare_digest(expected.encode(), given.encode("utf-8", "replace"))


class LoginLimiter:
    """Blocks an address after MAX_FAILURES failed logins within WINDOW_SECONDS."""

    def __init__(self):
        self.failures: dict[str, deque] = defaultdict(deque)

    def _trim(self, ip: str, now: float) -> deque:
        dq = self.failures[ip]
        while dq and dq[0] <= now - WINDOW_SECONDS:
            dq.popleft()
        return dq

    def blocked(self, ip: str, now: float | None = None) -> bool:
        t = time.time() if now is None else now
        return len(self._trim(ip, t)) >= MAX_FAILURES

    def fail(self, ip: str, now: float | None = None) -> None:
        t = time.time() if now is None else now
        self._trim(ip, t).append(t)

    def reset(self, ip: str) -> None:
        self.failures.pop(ip, None)
