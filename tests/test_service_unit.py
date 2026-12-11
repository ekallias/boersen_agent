"""The web view's systemd user unit (#128): its three host paths name one checkout, and it keeps the serve command
and the secret-free layout. Reads deploy/boersen-web.service only; no host, no config, no data."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UNIT = ROOT / "deploy" / "boersen-web.service"
SERVE = "-m boersen_agent.web serve --config config.toml --host ${BOERSEN_WEB_HOST} --port 8080"


def assignments(text: str) -> dict[str, str]:
    """Key=value lines that are not comments. A key that appears twice is an error."""
    out: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        if key in out:
            raise ValueError(f"{key} is set twice")
        out[key.strip()] = value.strip()
    return out


def path_problems(text: str) -> list[str]:
    """What is wrong with the three paths: they must all come from one checkout, and the data folder is below it."""
    s = assignments(text)
    problems = []
    checkout = s.get("WorkingDirectory", "")
    if not checkout.startswith("/"):
        problems.append("WorkingDirectory is not an absolute path")
    interpreter = s.get("ExecStart", "").split()[:1]
    if interpreter != [checkout + "/.venv/bin/python"]:
        problems.append("ExecStart does not start the checkout's .venv interpreter")
    if s.get("ReadWritePaths") != checkout + "/data":
        problems.append("ReadWritePaths is not the checkout's data folder")
    return problems


class ServiceUnitTests(unittest.TestCase):
    def setUp(self):
        self.text = UNIT.read_text(encoding="utf-8")
        self.s = assignments(self.text)

    def test_the_three_paths_share_one_checkout(self):
        self.assertEqual(path_problems(self.text), [])
        self.assertEqual(self.s["WorkingDirectory"], "/mnt/boersen_agent")
        self.assertEqual(self.s["ReadWritePaths"], "/mnt/boersen_agent/data")
        self.assertEqual(self.s["ExecStart"].split()[0], "/mnt/boersen_agent/.venv/bin/python")

    def test_exec_start_serves_the_web_view_with_the_same_arguments(self):
        self.assertIn(SERVE, self.s["ExecStart"])

    def test_environment_file_stays_in_the_user_config(self):
        self.assertEqual(self.s["EnvironmentFile"], "%h/.config/boersen-web.env")

    def test_no_secret_or_cookie_switch_is_assigned(self):
        for line in self.text.splitlines():
            if line.lstrip().startswith("#"):
                continue
            for name in ("BOERSEN_WEB_PASSWORD_HASH", "BOERSEN_WEB_SECRET", "BOERSEN_WEB_COOKIE_SECURE"):
                self.assertNotIn(name, line, line)
        self.assertIsNone(re.search(r"scrypt\$[A-Za-z0-9+/=]{8,}", self.text))

    def test_a_changed_path_alone_is_caught(self):
        changed = self.text.replace("ReadWritePaths=/mnt/boersen_agent/data", "ReadWritePaths=/srv/other/data")
        self.assertIn("ReadWritePaths is not the checkout's data folder", path_problems(changed))
        changed = self.text.replace("WorkingDirectory=/mnt/boersen_agent", "WorkingDirectory=/srv/other")
        self.assertTrue(path_problems(changed))
        changed = self.text.replace("ExecStart=/mnt/boersen_agent/.venv/bin/python",
                                    "ExecStart=/usr/bin/python3")
        self.assertIn("ExecStart does not start the checkout's .venv interpreter", path_problems(changed))


if __name__ == "__main__":
    unittest.main()
