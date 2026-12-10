"""Owner login: password hashing, signed session tokens, login rate limit, cookie Secure switch."""
import os
import unittest
from unittest import mock

from boersen_agent.web import auth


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
        _, sig = token.split(".", 1)
        forged = f"{10 ** 12}.{sig}"
        self.assertFalse(self.sessions.valid(forged, now=1001.0))

    def test_token_from_other_secret_is_rejected(self):
        other = auth.Sessions(b"another-secret")
        self.assertFalse(self.sessions.valid(other.issue(now=1000.0), now=1001.0))

    def test_missing_or_garbage_token_is_rejected(self):
        for token in (None, "", "no-dot-here", "abc.def"):
            self.assertFalse(self.sessions.valid(token, now=1001.0))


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


if __name__ == "__main__":
    unittest.main()
