"""Owner login for the web view: scrypt password hash, signed session token, login rate limit.

The password hash comes from the environment variable BOERSEN_WEB_PASSWORD_HASH (never from the repo).
Create one with: python -m boersen_agent.web hash-password
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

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


REVOKED_FILENAME = "revoked-sessions.json"


def _revoke_key(sid: str) -> str:
    """One-way key stored in the sign-out record so the record holds nothing usable to forge or replay a cookie."""
    return hashlib.sha256(sid.encode()).hexdigest()


class Sessions:
    """Signed session tokens '<expiry unix time>.<session id>.<hmac>' with a persistent sign-out record.

    Signing out revokes only that session id; other signed-in sessions stay valid. When a fixed secret is set in
    BOERSEN_WEB_SECRET and revoked_path is given, signed-out sessions remain refused across restarts.
    """

    def __init__(self, secret: bytes, revoked_path: Path | None = None, now: float | None = None):
        self.secret = secret
        self.revoked_path = revoked_path
        self._lock = threading.Lock()
        self._revoked: dict[str, int] = {}
        self._not_before: int | None = None
        self._fresh_keys: set[str] = set()
        if revoked_path is not None:
            self._load(time.time() if now is None else now)

    def _load(self, now: float) -> None:
        try:
            raw = self.revoked_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return
        except UnicodeDecodeError as exc:
            log.warning("Sign-out record %s is damaged (%s); treating earlier sessions as signed out.",
                        self.revoked_path, exc.reason)
            self._not_before = int(now)
            return
        except OSError as exc:
            log.warning("Could not read sign-out record %s (%s); treating earlier sessions as signed out.",
                        self.revoked_path, exc)
            self._not_before = int(now)
            return
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("sign-out record must be a JSON object")
            revoked_raw = data.get("revoked", {})
            if not isinstance(revoked_raw, dict):
                raise ValueError("revoked field must be a JSON object")
            revoked: dict[str, int] = {}
            for key, exp in revoked_raw.items():
                if not isinstance(key, str) or isinstance(exp, bool) or not isinstance(exp, int):
                    raise ValueError("invalid entry in sign-out record")
                if exp > now:
                    revoked[key] = exp
            not_before = data.get("not_before")
            if not_before is not None and (isinstance(not_before, bool) or not isinstance(not_before, int)):
                raise ValueError("invalid not_before in sign-out record")
            self._revoked = revoked
            self._not_before = not_before
        except (ValueError, TypeError) as exc:
            log.warning("Sign-out record %s is damaged (%s); treating earlier sessions as signed out.",
                        self.revoked_path, exc)
            self._not_before = int(now)

    def _save(self) -> None:
        if self.revoked_path is None:
            return
        payload: dict[str, object] = {"revoked": self._revoked}
        if self._not_before is not None:
            payload["not_before"] = self._not_before
        tmp = self.revoked_path.with_name(f".{self.revoked_path.name}.{secrets.token_hex(6)}.tmp")
        try:
            self.revoked_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(payload, sort_keys=True), encoding="utf-8")
            os.replace(tmp, self.revoked_path)
        except OSError as exc:
            log.warning("Could not write sign-out record %s (%s); sign-out holds until restart.",
                        self.revoked_path, exc)
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def _sig(self, payload: str) -> str:
        return hmac.new(self.secret, payload.encode(), hashlib.sha256).hexdigest()

    def _parse(self, token: str | None) -> tuple[int, str] | None:
        if not token:
            return None
        parts = token.split(".")
        if len(parts) != 3:
            return None
        exp_s, sid, sig = parts
        if not exp_s.isdigit() or not sid or not hmac.compare_digest(sig, self._sig(f"{exp_s}.{sid}")):
            return None
        return int(exp_s), sid

    def issue(self, now: float | None = None) -> str:
        t = time.time() if now is None else now
        exp = str(int(t + SESSION_SECONDS))
        sid = secrets.token_hex(16)
        with self._lock:
            if self._not_before is not None:
                self._fresh_keys.add(_revoke_key(sid))
        return f"{exp}.{sid}.{self._sig(f'{exp}.{sid}')}"

    def valid(self, token: str | None, now: float | None = None) -> bool:
        parsed = self._parse(token)
        if parsed is None:
            return False
        exp, sid = parsed
        t = time.time() if now is None else now
        if exp <= t:
            return False
        rkey = _revoke_key(sid)
        with self._lock:
            if rkey in self._revoked:
                return False
            if self._not_before is not None:
                issued_at = exp - SESSION_SECONDS
                if issued_at <= self._not_before and rkey not in self._fresh_keys:
                    return False
        return True

    def revoke(self, token: str | None, now: float | None = None) -> bool:
        """End one session. Returns True if the token was valid and revoked; no-op otherwise."""
        t = time.time() if now is None else now
        parsed = self._parse(token)
        if parsed is None:
            return False
        exp, sid = parsed
        if exp <= t:
            return False
        rkey = _revoke_key(sid)
        with self._lock:
            if rkey in self._revoked:
                return False
            if self._not_before is not None and (exp - SESSION_SECONDS) <= self._not_before and rkey not in self._fresh_keys:
                return False
            self._revoked = {k: v for k, v in self._revoked.items() if v > t}
            self._revoked[rkey] = exp
            self._fresh_keys.discard(rkey)
            self._save()
        return True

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
