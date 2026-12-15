"""Owner login: password hashing, signed session tokens, login rate limit, cookie Secure switch."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

# So that `python tests/test_auth.py` finds the package: put the repo root on the path first.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from boersen_agent.web import auth  # noqa: E402


class PasswordHashTests(unittest.TestCase):
    def test_round_trip(self):
        stored = auth.hash_password("pw-one", n=2 ** 10)
        self.assertTrue(stored.startswith("scrypt$"))
        self.assertTrue(auth.check_password("pw-one", stored))

    def test_wrong_password_rejected(self):
        stored = auth.hash_password("pw-one", n=2 ** 10)
        self.assertFalse(auth.check_password("pw-two", stored))

    def test_salt_differs_per_hash(self):
        self.assertNotEqual(auth.hash_password("same", n=2 ** 10), auth.hash_password("same", n=2 ** 10))

    def test_missing_or_malformed_hash_never_matches(self):
        self.assertFalse(auth.check_password("anything", None))
        self.assertFalse(auth.check_password("anything", ""))
        self.assertFalse(auth.check_password("anything", "scrypt$1$2"))
        self.assertFalse(auth.check_password("anything", "bcrypt$16$8$1$00$00"))
        self.assertFalse(auth.check_password("anything", "scrypt$x$8$1$00$00"))


class SessionTests(unittest.TestCase):
    def setUp(self):
        self.sessions = auth.Sessions(b"unit-test-secret")

    def test_issued_token_is_valid(self):
        self.assertTrue(self.sessions.valid(self.sessions.issue(now=1000.0), now=1001.0))

    def test_expired_token_is_rejected(self):
        token = self.sessions.issue(now=1000.0)
        self.assertFalse(self.sessions.valid(token, now=1000.0 + auth.SESSION_SECONDS + 1))

    def test_tampered_expiry_is_rejected(self):
        token = self.sessions.issue(now=1000.0)
        _, sid, sig = token.split(".", 2)
        forged = f"{10 ** 12}.{sid}.{sig}"
        self.assertFalse(self.sessions.valid(forged, now=1001.0))

    def test_token_from_other_secret_is_rejected(self):
        other = auth.Sessions(b"another-secret")
        self.assertFalse(self.sessions.valid(other.issue(now=1000.0), now=1001.0))

    def test_missing_or_garbage_token_is_rejected(self):
        for token in (None, "", "no-dot-here", "abc.def", "123.sid.bad"):
            self.assertFalse(self.sessions.valid(token, now=1001.0))

    def test_two_sign_ins_at_same_time_stay_separate(self):
        t1 = self.sessions.issue(now=1000.0)
        t2 = self.sessions.issue(now=1000.0)
        self.assertNotEqual(t1, t2)
        self.assertTrue(self.sessions.revoke(t1, now=1001.0))
        self.assertFalse(self.sessions.valid(t1, now=1002.0))
        self.assertTrue(self.sessions.valid(t2, now=1002.0))

    def test_revoke_invalid_or_already_revoked_is_noop(self):
        with tempfile.TemporaryDirectory() as tmp:
            rec = Path(tmp) / auth.REVOKED_FILENAME
            s = auth.Sessions(b"unit-test-secret", revoked_path=rec, now=1000.0)
            self.assertFalse(s.revoke(None, now=1001.0))
            self.assertFalse(s.revoke("garbage", now=1001.0))
            self.assertFalse(rec.exists())
            tok = s.issue(now=1000.0)
            self.assertTrue(s.revoke(tok, now=1001.0))
            self.assertFalse(s.revoke(tok, now=1002.0))


class RevokedRecordTests(unittest.TestCase):
    """Persistent sign-out record (#194): survives restart, prunes expired entries, handles damage and write errors."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data_dir = Path(self.tmp.name)
        self.rec = self.data_dir / auth.REVOKED_FILENAME
        self.secret = b"fixed-restart-secret"

    def test_first_start_without_record_logs_no_warning(self):
        with self.assertNoLogs("boersen_agent.web.auth", level="WARNING"):
            s = auth.Sessions(self.secret, revoked_path=self.rec, now=1000.0)
        self.assertTrue(s.valid(s.issue(now=1000.0), now=1001.0))

    def test_signed_out_cookie_stays_refused_across_restart_while_other_stays_valid(self):
        s1 = auth.Sessions(self.secret, revoked_path=self.rec, now=1000.0)
        revoked_tok = s1.issue(now=1000.0)
        kept_tok = s1.issue(now=1000.0)
        self.assertTrue(s1.revoke(revoked_tok, now=1001.0))

        s2 = auth.Sessions(self.secret, revoked_path=self.rec, now=1002.0)
        self.assertFalse(s2.valid(revoked_tok, now=1002.0))
        self.assertTrue(s2.valid(kept_tok, now=1002.0))

    def test_record_holds_no_signin_material_and_prunes_expired_entries(self):
        s = auth.Sessions(self.secret, revoked_path=self.rec, now=1000.0)
        t_old = s.issue(now=1000.0)
        self.assertTrue(s.revoke(t_old, now=1001.0))
        raw = self.rec.read_text(encoding="utf-8")
        _, sid_old, sig_old = t_old.split(".", 2)
        self.assertNotIn(t_old, raw)
        self.assertNotIn(sid_old, raw)
        self.assertNotIn(sig_old, raw)

        # Move clock past t_old's expiry and revoke a newer token: the expired entry is pruned.
        later = 1000.0 + auth.SESSION_SECONDS + 10.0
        t_new = s.issue(now=later)
        self.assertTrue(s.revoke(t_new, now=later + 1.0))
        stored = json.loads(self.rec.read_text(encoding="utf-8"))
        self.assertEqual(len(stored["revoked"]), 1)

    def test_damaged_record_never_revives_signed_out_cookie_and_allows_new_signin(self):
        s1 = auth.Sessions(self.secret, revoked_path=self.rec, now=1000.0)
        old_tok = s1.issue(now=1000.0)
        self.assertTrue(s1.revoke(old_tok, now=1001.0))
        self.rec.write_text("{not valid json", encoding="utf-8")

        with self.assertLogs("boersen_agent.web.auth", level="WARNING") as logs:
            s2 = auth.Sessions(self.secret, revoked_path=self.rec, now=1002.0)
        self.assertNotIn(old_tok, "\n".join(logs.output))
        self.assertFalse(s2.valid(old_tok, now=1002.0))
        new_tok = s2.issue(now=1002.0)
        self.assertTrue(s2.valid(new_tok, now=1003.0))

    def test_non_utf8_record_starts_app_refuses_signed_out_cookie_and_allows_new_signin(self):
        s1 = auth.Sessions(self.secret, revoked_path=self.rec, now=1000.0)
        old_tok = s1.issue(now=1000.0)
        self.assertTrue(s1.revoke(old_tok, now=1001.0))
        self.rec.write_bytes(b"\xff\xfe\x80")

        with self.assertLogs("boersen_agent.web.auth", level="WARNING") as logs:
            s2 = auth.Sessions(self.secret, revoked_path=self.rec, now=1002.0)
        self.assertNotIn(old_tok, "\n".join(logs.output))
        self.assertFalse(s2.valid(old_tok, now=1002.0))
        new_tok = s2.issue(now=1002.0)
        self.assertTrue(s2.valid(new_tok, now=1003.0))

    def test_unreadable_record_never_revives_signed_out_cookie_and_allows_new_signin(self):
        s1 = auth.Sessions(self.secret, revoked_path=self.rec, now=1000.0)
        old_tok = s1.issue(now=1000.0)
        self.assertTrue(s1.revoke(old_tok, now=1001.0))
        os.chmod(self.rec, 0o000)
        self.addCleanup(os.chmod, self.rec, 0o600)

        with self.assertLogs("boersen_agent.web.auth", level="WARNING") as logs:
            s2 = auth.Sessions(self.secret, revoked_path=self.rec, now=1002.0)
        self.assertNotIn(old_tok, "\n".join(logs.output))
        self.assertFalse(s2.valid(old_tok, now=1002.0))
        new_tok = s2.issue(now=1002.0)
        self.assertTrue(s2.valid(new_tok, now=1003.0))

    def test_unwritable_record_still_refuses_session_in_process_and_warns(self):
        # Point revoked_path at a directory so os.replace / write fails with OSError.
        self.rec.mkdir()
        s = auth.Sessions(self.secret, revoked_path=self.rec, now=1000.0)
        tok = s.issue(now=1000.0)
        with self.assertLogs("boersen_agent.web.auth", level="WARNING") as logs:
            self.assertTrue(s.revoke(tok, now=1001.0))
        self.assertNotIn(tok, "\n".join(logs.output))
        self.assertFalse(s.valid(tok, now=1002.0))


class LoginLimiterTests(unittest.TestCase):
    def test_blocks_after_max_failures(self):
        lim = auth.LoginLimiter()
        for _ in range(auth.MAX_FAILURES - 1):
            lim.fail("10.0.0.5", now=100.0)
        self.assertFalse(lim.blocked("10.0.0.5", now=100.0))
        lim.fail("10.0.0.5", now=100.0)
        self.assertTrue(lim.blocked("10.0.0.5", now=100.0))

    def test_other_addresses_are_not_blocked(self):
        lim = auth.LoginLimiter()
        for _ in range(auth.MAX_FAILURES):
            lim.fail("10.0.0.5", now=100.0)
        self.assertFalse(lim.blocked("10.0.0.6", now=100.0))

    def test_block_ends_with_the_window(self):
        lim = auth.LoginLimiter()
        for _ in range(auth.MAX_FAILURES):
            lim.fail("10.0.0.5", now=100.0)
        self.assertTrue(lim.blocked("10.0.0.5", now=100.0 + auth.WINDOW_SECONDS - 1))
        self.assertFalse(lim.blocked("10.0.0.5", now=100.0 + auth.WINDOW_SECONDS + 1))

    def test_successful_login_resets(self):
        lim = auth.LoginLimiter()
        for _ in range(auth.MAX_FAILURES):
            lim.fail("10.0.0.5", now=100.0)
        lim.reset("10.0.0.5")
        self.assertFalse(lim.blocked("10.0.0.5", now=100.0))


class CookieSwitchTests(unittest.TestCase):
    def test_off_when_unset(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(auth.cookie_secure_from_env())

    def test_on_only_for_truthy_values(self):
        for value in ("1", "true", "YES", "on"):
            with mock.patch.dict(os.environ, {auth.COOKIE_SECURE_ENV: value}):
                self.assertTrue(auth.cookie_secure_from_env(), value)
        for value in ("0", "", "false", "no", "off"):
            with mock.patch.dict(os.environ, {auth.COOKIE_SECURE_ENV: value}):
                with self.assertNoLogs("boersen_agent.web.auth", level="WARNING"):
                    self.assertFalse(auth.cookie_secure_from_env(), value)

    def test_unknown_value_stays_off_and_warns(self):
        with mock.patch.dict(os.environ, {auth.COOKIE_SECURE_ENV: "ture"}):
            with self.assertLogs("boersen_agent.web.auth", level="WARNING") as logs:
                self.assertFalse(auth.cookie_secure_from_env())
        self.assertIn(auth.COOKIE_SECURE_ENV, logs.output[0])


class RestartWiringTests(unittest.TestCase):
    """#194 N1: a signed-out cookie is refused by a fresh create_app on the same data folder and secret."""

    def test_signed_out_cookie_is_refused_by_restarted_app(self):
        from fastapi.testclient import TestClient
        from boersen_agent.web.app import create_app
        from tests.web_support import make_cfg

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "data").mkdir()
        cfg = make_cfg(root)
        secret = b"restart-wiring-secret"
        password_hash = auth.hash_password("pw", n=2 ** 10)

        app1 = create_app(cfg, password_hash=password_hash, secret=secret)
        tok = app1.state.sessions.issue(now=time.time())
        c1 = TestClient(app1)
        c1.cookies.set(auth.COOKIE, tok)
        self.assertTrue(c1.get("/api/session").json()["authenticated"])
        self.assertIn(c1.post("/api/logout").status_code, (200, 204))

        app2 = create_app(cfg, password_hash=password_hash, secret=secret)
        c2 = TestClient(app2)
        c2.cookies.set(auth.COOKIE, tok)
        self.assertFalse(c2.get("/api/session").json()["authenticated"])


if __name__ == "__main__":
    unittest.main()
