"""`python -m boersen_agent.web serve`: refuses all-interface and empty hosts; server start is mocked."""
import contextlib
import io
import unittest
from unittest import mock

from boersen_agent.web import __main__ as web_cli

REFUSED_HOSTS = [
    "",
    "   ",
    "0.0.0.0",
    "::",
    "::0",
    "0:0:0:0:0:0:0:0",
    "[::]",
    "0",
    "0.0",
    "::ffff:0.0.0.0",
]

ALLOWED_HOSTS = ["127.0.0.1", "::1", "192.168.1.20", "10.0.0.5"]


class ServeHostCheckTests(unittest.TestCase):
    def serve(self, *extra):
        """Run `serve` with the server start, the app and the config mocked. Returns (code, stderr, run_mock)."""
        err = io.StringIO()
        with mock.patch("uvicorn.run") as run, \
                mock.patch("boersen_agent.web.app.create_app") as create_app, \
                mock.patch("boersen_agent.config.load") as load, \
                contextlib.redirect_stderr(err):
            code = web_cli.main(["serve", "--config", "unused.toml", *extra])
        self.assertEqual(run.call_count, 0 if code else 1)
        if code:
            load.assert_not_called()
            create_app.assert_not_called()
        return code, err.getvalue(), run

    def test_refused_hosts_exit_non_zero_and_start_no_server(self):
        for host in REFUSED_HOSTS:
            with self.subTest(host=host):
                code, _, run = self.serve("--host", host)
                self.assertNotEqual(code, 0)
                run.assert_not_called()

    def test_refusal_message_names_the_value_and_asks_for_lan_or_localhost(self):
        _, err, _ = self.serve("--host", "0.0.0.0")
        self.assertIn("'0.0.0.0'", err)
        self.assertIn("LAN address", err)
        self.assertIn("127.0.0.1", err)

    def test_refusal_message_names_an_empty_host(self):
        _, err, _ = self.serve("--host", "")
        self.assertIn("''", err)
        self.assertIn("the host is empty", err)

    def test_refusal_names_other_spellings_as_given(self):
        _, err, _ = self.serve("--host", "0:0:0:0:0:0:0:0")
        self.assertIn("'0:0:0:0:0:0:0:0'", err)

    def test_allowed_hosts_start_the_server_on_that_host(self):
        for host in ALLOWED_HOSTS:
            with self.subTest(host=host):
                code, err, run = self.serve("--host", host)
                self.assertEqual(code, 0)
                self.assertEqual(err, "")
                run.assert_called_once()
                self.assertEqual(run.call_args.kwargs["host"], host)

    def test_without_host_binds_localhost(self):
        code, _, run = self.serve()
        self.assertEqual(code, 0)
        self.assertEqual(run.call_args.kwargs["host"], "127.0.0.1")

    def test_hash_password_still_works(self):
        out = io.StringIO()
        with mock.patch("getpass.getpass", side_effect=["pw-one", "pw-one"]), \
                contextlib.redirect_stdout(out):
            code = web_cli.main(["hash-password"])
        self.assertEqual(code, 0)
        self.assertTrue(out.getvalue().startswith("scrypt$"))


class RefusalFunctionTests(unittest.TestCase):
    def test_refused_values(self):
        for host in REFUSED_HOSTS:
            with self.subTest(host=host):
                self.assertIsNotNone(web_cli.refusal(host))

    def test_allowed_values(self):
        for host in ALLOWED_HOSTS:
            with self.subTest(host=host):
                self.assertIsNone(web_cli.refusal(host))

    def test_no_dns_lookup_for_names(self):
        with mock.patch("socket.getaddrinfo") as lookup:
            self.assertIsNone(web_cli.refusal("localhost"))
        lookup.assert_not_called()


if __name__ == "__main__":
    unittest.main()
