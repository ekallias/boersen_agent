"""Web view behaviour: sign-in, session cookie, JSON endpoints, HTML pages, report files."""
import dataclasses
import os
import re
import tempfile
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import i18n
from boersen_agent.store import Store
from boersen_agent.web import auth
from boersen_agent.web import report_text
from boersen_agent.web.app import create_app
from boersen_agent.web.report_text import program_folders, served_text
from boersen_agent.web.store_ro import ReadOnlyStore, database_ok
from tests import web_support as ws

SECURE_FLAG = re.compile(r";\s*secure\b", re.IGNORECASE)


class ApiTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.client = TestClient(ws.make_app(self.root))

    def login(self):
        r = self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)
        return r

    def assert_error(self, r, status, code):
        self.assertEqual(r.status_code, status, r.text)
        body = r.json()
        self.assertEqual(body["error"], code)
        self.assertIsInstance(body["message"], str)
        self.assertNotIn("Traceback", r.text)
        self.assertNotIn(str(self.root), r.text)


class PublicEndpointTests(ApiTestCase):
    def test_healthz_is_public(self):
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        self.assertIsInstance(r.json()["db"], bool)

    def test_healthz_db_false_when_file_is_missing_and_does_not_create_it(self):
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertIs(r.json()["ok"], True)
        self.assertIs(r.json()["db"], False)
        self.assertFalse((self.root / "data" / "agent.db").exists())

    def test_healthz_db_false_when_file_is_not_a_database(self):
        (self.root / "data" / "agent.db").write_bytes(b"this is not an sqlite database" * 64)
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertIs(r.json()["ok"], True)
        self.assertIs(r.json()["db"], False)

    def test_healthz_db_true_for_valid_database(self):
        ws.seed(self.root)
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200)
        self.assertIs(r.json()["ok"], True)
        self.assertIs(r.json()["db"], True)

    def test_healthz_db_false_when_data_folder_is_not_searchable(self):
        data = self.root / "data"
        ws.seed(self.root)
        os.chmod(data, 0o600)  # readable but not searchable: the file cannot be checked
        self.addCleanup(os.chmod, data, 0o700)  # restored before the temp folder is removed
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json()["ok"], True)
        self.assertIs(r.json()["db"], False)

    def test_healthz_db_false_when_data_folder_is_missing_and_does_not_create_it(self):
        ws.cleanup(self.root / "data")  # remove the folder only
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json()["db"], False)
        self.assertFalse((self.root / "data").exists())

    def test_healthz_db_false_when_file_is_unreadable(self):
        ws.seed(self.root)
        db_file = self.root / "data" / "agent.db"
        os.chmod(db_file, 0o000)
        self.addCleanup(os.chmod, db_file, 0o600)
        r = self.client.get("/healthz")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIs(r.json()["db"], False)

    def test_session_starts_unauthenticated(self):
        self.assertEqual(self.client.get("/api/session").json(), {"authenticated": False})

    def test_protected_endpoints_need_a_session(self):
        for path in ("/api/overview", "/api/runs", "/api/daily/2026-11-05", "/api/issues/2026-22",
                     "/api/archive", "/api/reports/2026-11-05_daily-brief.pdf"):
            self.assert_error(self.client.get(path), 401, "unauthorized")


class LoginTests(ApiTestCase):
    def test_correct_password_sets_session_cookie(self):
        r = self.login()
        self.assertEqual(r.json(), {"ok": True})
        self.assertIn(auth.COOKIE, r.cookies)
        self.assertEqual(self.client.get("/api/session").json(), {"authenticated": True})

    def test_cookie_has_no_secure_flag_by_default(self):
        r = self.login()
        self.assertFalse(SECURE_FLAG.search(r.headers["set-cookie"]), r.headers["set-cookie"])
        self.assertIn("httponly", r.headers["set-cookie"].lower())
        self.assertIn("samesite=lax", r.headers["set-cookie"].lower())

    def test_cookie_is_secure_when_switch_is_on(self):
        client = TestClient(ws.make_app(self.root, cookie_secure=True))
        r = client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(SECURE_FLAG.search(r.headers["set-cookie"]), r.headers["set-cookie"])

    def test_wrong_password_is_401(self):
        r = self.client.post("/api/login", json={"password": "not-the-password"})
        self.assert_error(r, 401, "unauthorized")
        self.assertNotIn(auth.COOKIE, r.cookies)

    def test_five_failures_block_the_address(self):
        for _ in range(auth.MAX_FAILURES):
            self.client.post("/api/login", json={"password": "wrong"})
        r = self.client.post("/api/login", json={"password": ws.PASSWORD})
        self.assert_error(r, 429, "too_many_attempts")

    def test_sign_in_disabled_without_hash(self):
        client = TestClient(ws.make_app(ws.make_root(), password_hash=""))
        self.assert_error(client.post("/api/login", json={"password": "anything"}), 401, "unauthorized")

    def test_logout_ends_the_session(self):
        self.login()
        self.assertEqual(self.client.post("/api/logout").status_code, 204)
        self.assertEqual(self.client.get("/api/session").json(), {"authenticated": False})

    def test_copied_cookie_is_refused_after_api_and_form_logout(self):
        ws.seed(self.root)
        ws.write_reports(self.root)
        app = ws.make_app(self.root)
        for route in ("/api/logout", "/logout"):
            with self.subTest(route=route):
                c = TestClient(app)
                self.assertEqual(c.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
                copied_cookie = c.cookies.get(auth.COOKIE)
                self.assertTrue(copied_cookie)
                r = c.post(route, follow_redirects=False)
                self.assertIn(r.status_code, (204, 303))

                replay = TestClient(app, cookies={auth.COOKIE: copied_cookie})
                self.assertEqual(replay.get("/api/session").json(), {"authenticated": False})
                self.assertEqual(replay.get("/api/overview").status_code, 401)
                self.assertEqual(replay.get(f"/api/reports/{ws.DAILY_DATE}_daily-brief.md").status_code, 401)
                page = replay.get("/", follow_redirects=False)
                self.assertEqual(page.status_code, 303)
                self.assertEqual(page.headers["location"], "/login")

    def test_two_sign_ins_in_same_second_stay_separate(self):
        app = ws.make_app(self.root)
        c1, c2 = TestClient(app), TestClient(app)
        with mock.patch("boersen_agent.web.auth.time.time", return_value=1_800_000_000.0):
            self.assertEqual(c1.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
            self.assertEqual(c2.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        self.assertNotEqual(c1.cookies.get(auth.COOKIE), c2.cookies.get(auth.COOKIE))
        self.assertEqual(c1.post("/api/logout").status_code, 204)
        self.assertEqual(c1.get("/api/session").json(), {"authenticated": False})
        self.assertEqual(c2.get("/api/session").json(), {"authenticated": True})

    def test_logout_without_session_answers_normally_and_records_nothing(self):
        rec = self.root / "data" / auth.REVOKED_FILENAME
        self.assertEqual(self.client.post("/api/logout").status_code, 204)
        r = self.client.post("/logout", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/login?signed_out=1")
        self.assertFalse(rec.exists())


class DataEndpointTests(ApiTestCase):
    def test_empty_database_gives_empty_shapes(self):
        self.login()
        overview = self.client.get("/api/overview").json()
        self.assertIsNone(overview["daily"])
        self.assertIsNone(overview["issue"])
        self.assertIsNone(overview["total_eur"])
        self.assertEqual(overview["value_history"], [])
        self.assertEqual(overview["attention"], [])
        self.assertEqual(self.client.get("/api/runs").json(), {"runs": []})
        self.assertEqual(self.client.get("/api/archive").json(), {"items": []})

    def test_overview_and_daily_with_seeded_run(self):
        ws.seed(self.root)
        self.login()
        overview = self.client.get("/api/overview").json()
        self.assertEqual(overview["daily"]["run_date"], ws.DAILY_DATE)
        self.assertEqual(overview["total_eur"], 1000.0)
        self.assertEqual(overview["attention"][0]["action"], "SELL")
        daily = self.client.get(f"/api/daily/{ws.DAILY_DATE}")
        self.assertEqual(daily.status_code, 200)
        self.assertEqual(daily.json()["calls"][0]["name"], "Beispiel AG")

    def test_unknown_daily_and_issue_are_404(self):
        self.login()
        self.assert_error(self.client.get("/api/daily/1999-01-01"), 404, "not_found")
        self.assert_error(self.client.get("/api/issues/1999-01"), 404, "not_found")

    def test_runs_scope_must_be_known(self):
        self.login()
        self.assert_error(self.client.get("/api/runs?scope=weekly"), 400, "bad_request")

    def test_limit_is_clamped(self):
        self.login()
        self.assertEqual(self.client.get("/api/runs?limit=0").status_code, 200)
        self.assertEqual(self.client.get("/api/runs?limit=100000").status_code, 200)

    def test_archive_lists_report_files(self):
        ws.write_reports(self.root)
        self.login()
        items = self.client.get("/api/archive").json()["items"]
        titles = sorted(i["title"] for i in items)
        self.assertEqual(titles, ["Daily brief 2026-11-05", "Newsletter report 2026-22"])


class ReportFileTests(ApiTestCase):
    def test_pdf_is_served_inline(self):
        ws.write_reports(self.root)
        self.login()
        r = self.client.get("/api/reports/2026-11-05_daily-brief.pdf")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/pdf")
        self.assertIn("inline", r.headers["content-disposition"])

    def test_a_daily_with_only_html_and_markdown_is_listed_and_served(self):
        # #264: the daily run writes no PDF; an old PDF in the folder is still served (test above)
        ws.seed(self.root)
        reports = self.root / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        (reports / f"{ws.DAILY_DATE}_daily-brief.html").write_text("<html><body>Brief</body></html>", encoding="utf-8")
        (reports / f"{ws.DAILY_DATE}_daily-brief.md").write_text("# Test\n", encoding="utf-8")
        self.login()
        daily = self.client.get(f"/api/daily/{ws.DAILY_DATE}")
        self.assertEqual(daily.status_code, 200, daily.text)
        self.assertEqual([f["kind"] for f in daily.json()["files"]], ["html", "md"])
        for name in (f"{ws.DAILY_DATE}_daily-brief.html", f"{ws.DAILY_DATE}_daily-brief.md"):
            self.assertEqual(self.client.get(f"/api/reports/{name}").status_code, 200, name)

    def test_names_outside_the_pattern_are_404(self):
        ws.write_reports(self.root)
        (self.root / "secret.txt").write_text("nope", encoding="utf-8")
        self.login()
        for name in ("secret.txt", "..%2Fsecret.txt", "2026-11-05_daily-brief.exe",
                     "2026-11-05_daily-brief.pdf.bak", "2026-11-05_other.pdf"):
            self.assert_error(self.client.get(f"/api/reports/{name}"), 404, "not_found")

    def test_pattern_match_without_file_is_404(self):
        self.login()
        self.assert_error(self.client.get("/api/reports/2030-01-01_daily-brief.pdf"), 404, "not_found")

    def test_old_brief_html_is_served_without_remote_links_and_with_csp(self):
        # A brief written before #178 still links Google Fonts; the served copy drops those links (#178).
        old = ('<!doctype html><html><head>'
               '<link rel="preconnect" href="https://fonts.googleapis.com">'
               '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Inter&amp;display=swap">'
               '<style>body { font-family: Inter }</style></head><body>Brief</body></html>')
        name = f"{ws.DAILY_DATE}_daily-brief.html"
        path = self.root / "reports" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(old, encoding="utf-8")
        self.login()
        r = self.client.get(f"/api/reports/{name}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.headers["content-type"], "text/html; charset=utf-8")
        self.assertNotIn("googleapis", r.text)
        self.assertNotIn("<link", r.text)
        self.assertIn("<style>body { font-family: Inter }</style>", r.text)
        self.assertEqual(r.headers["content-security-policy"],
                         "default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; sandbox")
        self.assertEqual(path.read_text(encoding="utf-8"), old, "the file on disk must not change")

    def test_pdf_and_markdown_reports_carry_no_csp_header(self):
        ws.write_reports(self.root)
        self.login()
        for name in (f"{ws.DAILY_DATE}_daily-brief.pdf", f"{ws.DAILY_DATE}_daily-brief.md"):
            r = self.client.get(f"/api/reports/{name}")
            self.assertEqual(r.status_code, 200, name)
            self.assertNotIn("content-security-policy", r.headers, name)


class ReportPathTests(ApiTestCase):
    """#233: the served copy of an .html or .md report names no server folder and has no file: picture. The file on
    disk and the PDF are not changed. Generated data only."""

    def write(self, name: str, text: str) -> Path:
        path = self.root / "reports" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def test_html_report_hides_folders_and_file_pictures_and_keeps_the_rest(self):
        reports, data = self.root / "reports", self.root / "data"
        name = f"{ws.DAILY_DATE}_daily-brief.html"
        text = ("<!doctype html><html><body><h2>Newsletter</h2>"
                f"<div class='figure'><img src='{(reports / '.charts' / 'a.png').as_uri()}'></div>"
                "<img src=\"data:image/png;base64,iVBORw0KGgo=\">"
                "<svg viewBox='0 0 10 10'><rect width='5' height='5'/></svg>"
                f"<ul><li>chart allocation failed: [Errno 2] No such file: "
                f"'{reports / '.charts' / 'allocation.png'}'</li>"
                f"<li>orders file {data / 'orders.csv'} not read</li>"
                f"<li>program file {Path.cwd() / 'tools' / 'run_tests.py'} not used</li></ul></body></html>")
        path = self.write(name, text)
        self.login()
        r = self.client.get(f"/api/reports/{name}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn("file://", r.text)  # no file: address (the chart note says "No such file:" in plain text)
        self.assertIsNone(re.search(r"<img[^>]*file:", r.text))
        self.assertIn("<div class='figure'></div>", r.text)  # the page around the removed picture is kept
        self.assertIn('<img src="data:image/png;base64,iVBORw0KGgo=">', r.text)
        self.assertIn("<svg viewBox='0 0 10 10'>", r.text)
        self.assertIn(".charts/allocation.png", r.text)
        self.assertIn("orders.csv", r.text)
        self.assertIn("tools/run_tests.py", r.text)
        for folder in (reports, data, Path.cwd()):
            self.assertNotIn(str(folder), r.text)
        self.assertEqual(path.read_text(encoding="utf-8"), text, "the file on disk must not change")

    def test_markdown_report_hides_folders_and_keeps_the_text(self):
        reports, data = self.root / "reports", self.root / "data"
        name = f"{ws.DAILY_DATE}_daily-brief.md"
        text = (f"# Brief\n\n- chart failed: {reports / '.charts' / 'a.png'} missing\n"
                f"- data folder {data}\n")
        path = self.write(name, text)
        self.login()
        r = self.client.get(f"/api/reports/{name}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.text, "# Brief\n\n- chart failed: .charts/a.png missing\n- data folder .\n")
        self.assertNotIn(str(self.root), r.text)
        self.assertEqual(path.read_text(encoding="utf-8"), text, "the file on disk must not change")

    def test_web_address_with_the_folder_stays_and_plain_server_path_is_hidden(self):
        """#238: the address is served as written, the plain server path next to it is still hidden."""
        reports = self.root / "reports"
        address = f"https://example.com{reports}/page"
        html_name, md_name = f"{ws.DAILY_DATE}_daily-brief.html", f"{ws.DAILY_DATE}_daily-brief.md"
        html_text = (f'<p><a href="{address}">open</a> plain {reports}/a.png</p>')
        md_text = f"- see {address} and local {reports}/b.md\n"
        self.write(html_name, html_text)
        self.write(md_name, md_text)
        self.login()
        r = self.client.get(f"/api/reports/{html_name}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.text, f'<p><a href="{address}">open</a> plain a.png</p>')
        r = self.client.get(f"/api/reports/{md_name}")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.text, f"- see {address} and local b.md\n")
        self.assertEqual((reports / html_name).read_text(encoding="utf-8"), html_text,
                         "the file on disk must not change")
        self.assertEqual((reports / md_name).read_text(encoding="utf-8"), md_text,
                         "the file on disk must not change")

    def test_report_without_server_paths_is_served_unchanged(self):
        html_text = ("<!doctype html><html><body><p>Plain</p>"
                     "<img src='data:image/png;base64,AA=='></body></html>")
        md_text = "# Plain\n\n- nothing to hide\n"
        html_name, md_name = f"{ws.DAILY_DATE}_daily-brief.html", f"{ws.DAILY_DATE}_daily-brief.md"
        self.write(html_name, html_text)
        self.write(md_name, md_text)
        self.login()
        r = self.client.get(f"/api/reports/{html_name}")
        self.assertEqual(r.text, html_text)
        r = self.client.get(f"/api/reports/{md_name}")
        self.assertEqual(r.text, md_text)
        self.assertNotIn("content-disposition", r.headers)

    def test_pdf_is_served_byte_for_byte(self):
        ws.write_reports(self.root)
        name = f"{ws.DAILY_DATE}_daily-brief.pdf"
        self.login()
        r = self.client.get(f"/api/reports/{name}")
        self.assertEqual(r.content, (self.root / "reports" / name).read_bytes())


class ServedTextRulesTests(unittest.TestCase):
    """#233: which spellings of a server folder are hidden in served report text. Calls served_text directly, so the
    rules are checked without the web app."""

    FOLDERS = [Path("/srv/app"), Path("/var/x/data"), Path("/var/x/reports")]

    def test_folder_before_a_full_stop_quote_slash_or_end_is_hidden(self):
        cases = {
            "cannot write to /srv/app.": "cannot write to .",
            "cannot write to /var/x/data. Retry": "cannot write to . Retry",
            "folder /var/x/reports/ is missing": "folder . is missing",
            "denied: '/srv/app/'": "denied: '.'",
            "saved in /var/x/data": "saved in .",
            "/var/x/data/.charts/a.png": ".charts/a.png",
            "/srv/app/x.py and /var/x/reports/b.png": "x.py and b.png",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(served_text(text, self.FOLDERS), expected)

    def test_a_longer_name_that_starts_the_same_way_is_another_folder(self):
        for text in ("/srv/app.bak kept", "/var/x/data-old/a.png", "/var/x/reports_2/a.png"):
            with self.subTest(text=text):
                self.assertEqual(served_text(text, self.FOLDERS), text)

    def test_a_short_folder_is_hidden_and_the_root_is_not(self):
        self.assertEqual(served_text("cannot write to /app/x.py", [Path("/app")]), "cannot write to x.py")
        self.assertEqual(served_text("in /app ok", [Path("/app")]), "in . ok")
        self.assertEqual(served_text("/home/y and /", [Path("/")]), "/home/y and /")

    def test_web_and_data_addresses_are_served_as_written_even_with_a_folder_in_them(self):
        """#238: a folder name inside an http(s) or data: address (path, end, after ? or #, in a link) stays."""
        folders = [Path("/app"), Path("/data"), Path("/srv/app")]
        kept = [
            "https://example.com/app/news",
            "https://example.com/app",
            "https://example.com/go?next=/data/x",
            "https://example.com/#/app/start",
            "https://example.com/srv/app/news",
            "data:image/png;base64,AAAA/app/BBBB",
            'see <a href="https://example.com/app/x">link</a> now',
            "[news](https://example.com/data/x) and [docs](http://example.com/app)",
            "HTTPS://EXAMPLE.COM/app/x",
            "https://example.com/a(1)/app",  # a bracket pair inside an address (N1)
            "https://example.com/a_(b)/app/news",
            "https://example.com/?f[path]=/data/x",
            "(https://example.com/app/x)",  # the closing bracket is not part of the address
            "data:,/app/x",  # a data: address with no type
            "metadata:/app/x is a server path",  # not a data: address: its path is hidden
        ]
        for text in kept:
            with self.subTest(text=text):
                expected = text.replace("metadata:/app/x", "metadata:x")
                self.assertEqual(served_text(text, folders), expected)

    def test_a_folder_in_the_middle_of_a_longer_path_is_kept(self):
        for text in ("see docs/app/readme", "docs/app/readme", "a/data/b and x/srv/app/c"):
            with self.subTest(text=text):
                self.assertEqual(served_text(text, [Path("/app"), Path("/data"), Path("/srv/app")]), text)

    def test_a_server_path_is_hidden_after_a_space_quote_bracket_equals_colon_or_angle(self):
        folders = [Path("/app")]
        cases = {
            "/app/x": "x",
            " /app/x": " x",
            "'/app/x'": "'x'",
            "(/app/x)": "(x)",
            "a=/app/x": "a=x",
            "a:/app/x": "a:x",
            "a>/app/x": "a>x",
            "`/app/x`": "`x`",  # a backtick, as in a .md report (N2)
            "[/app/x]": "[x]",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(served_text(text, folders), expected)

    def test_a_file_address_of_a_server_folder_is_still_hidden(self):
        text = served_text("see file:///app/x.png and file:///app", [Path("/app")])
        self.assertNotIn("file:", text)
        self.assertNotIn("/app", text)

    def test_a_file_address_of_a_folder_is_hidden_with_or_without_localhost_and_in_any_case(self):
        """#238 review (B1): these were served in full or garbled; each is served with the folder hidden."""
        cases = {
            "file:///app/x": "x",
            "FILE:///app/x": "x",
            "file://localhost/app/x": "x",
            "File://LOCALHOST/app/x.png": "x.png",
            "file://localhost/app": ".",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(served_text(text, [Path("/app")]), expected)

    def test_a_data_colon_that_is_not_a_data_address_is_a_path(self):
        """#238 review (B1): `data:` followed by a path, or no comma, is a path and its folder is hidden."""
        folders = [Path("/app"), Path("/data")]
        cases = {
            "data:/app/x": "data:x",
            "Data:/data/agent.db": "Data:agent.db",
            "-v /host:/data:ro": "-v /host:.:ro",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(served_text(text, folders), expected)

    def test_text_that_holds_the_marker_characters_is_served_without_an_error(self):
        """#238 review (N3): a report with the private-use marker characters is served; its folder is still hidden."""
        self.assertEqual(served_text("0 /app/x", [Path("/app")]), "0 x")

    def test_addresses_stay_when_the_text_holds_marker_characters(self):
        """#241: U+E000, U+E001, both, or "U+E000 0 U+E001" in the text does not switch off the protection of web and data: addresses; a plain server path next to them is still hidden."""
        folders = [Path("/app")]
        cases = {
            " https://example.com/go?next=/app/x": " https://example.com/go?next=/app/x",
            " data:,/app/x": " data:,/app/x",
            " data:image/png;base64,AAAA+/app/BBBB": " data:image/png;base64,AAAA+/app/BBBB",
            " https://example.com/go?next=/app/x and /app/y": " https://example.com/go?next=/app/x and y",
        }
        markers = ["", "", "", "" + "0" + ""]
        for marker in markers:
            for text, expected in cases.items():
                with self.subTest(marker=marker, text=text):
                    self.assertEqual(served_text(marker + text, folders), marker + expected)

    def test_a_marker_number_marker_sequence_in_the_text_is_served_as_written(self):
        """#241: "U+E000 0 U+E001" in the text is kept as written, even though 0 is the number of a kept address; the
        plain server path next to it is still hidden. A number that matches no kept address is no error."""
        folders = [Path("/app")]
        text = "0 https://example.com/app/x and /app/y"
        self.assertEqual(served_text(text, folders), "0 https://example.com/app/x and y")
        text = "9 https://example.com/app/x"
        self.assertEqual(served_text(text, folders), "9 https://example.com/app/x")

    def test_unencoded_file_address_of_a_folder_with_a_space_a_letter_or_an_ampersand_is_hidden(self):
        """#241: the folder as it is, percent-encoded or HTML-escaped, with or without localhost, in any letter case."""
        folders = [Path("/srv/my app"), Path("/srv/börse"), Path("/srv/a&b")]
        cases = {
            "file:///srv/my app/x.png": "x.png",
            "file:///srv/my%20app/x.png": "x.png",
            "file://localhost/srv/my app/x.png": "x.png",
            "FILE://LOCALHOST/srv/my app/x.png": "x.png",
            "file:///srv/my app": ".",
            "file:///srv/börse/x.png": "x.png",
            "file:///srv/b%C3%B6rse/x.png": "x.png",
            "file:///srv/a&b/x.png": "x.png",
            "file:///srv/a%26b/x.png": "x.png",
            "file:///srv/a&amp;b/x.png": "x.png",
            '<a href="file:///srv/a&amp;b/x.png">open</a>': '<a href="x.png">open</a>',
            '<a href="file:///srv/my app/x.png">open</a>': '<a href="x.png">open</a>',
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(served_text(text, folders), expected)

    def test_mixed_text_hides_only_the_server_path(self):
        text = "https://example.com/srv/app/news and /srv/app/x.py and https://example.com/app/y"
        self.assertEqual(served_text(text, [Path("/app"), Path("/srv/app")]),
                         "https://example.com/srv/app/news and x.py and https://example.com/app/y")

    def test_program_folders_include_the_current_folder_and_the_package_folder_as_reached(self):
        folders = program_folders(ws.make_cfg(Path("/var/x")))
        self.assertIn(Path("/var/x/reports"), folders)
        self.assertIn(Path("/var/x/data"), folders)
        self.assertIn(Path.cwd(), folders)
        self.assertIn(Path(report_text.__file__).absolute().parents[2], folders)


class IssueNewsletterRecTests(ApiTestCase):
    """The issue's newsletter recommendation (stored K/H/V) next to the AI call (issue #44)."""

    def setUp(self):
        super().setUp()
        ws.seed(self.root)

    def picks(self):
        return {p["name"]: p for p in self.client.get(f"/api/issues/{ws.ISSUE_KEY}").json()["newsletter_picks"]}

    def pick_cells(self, html, name):
        # The name is a link only when its security page exists (#95): plain text cell or a link inside it.
        row = next(r for r in re.findall(r"<tr>(.*?)</tr>", html, re.S) if f">{name}<" in r and "<td" in r)
        # Text of each cell: action badges are <span> elements, the words are the same.
        return [re.sub(r"<[^>]+>", "", cell) for cell in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)]

    def test_payload_gives_the_stored_recommendation_and_keeps_the_ai_call(self):
        self.login()
        picks = self.picks()
        self.assertEqual(picks["Testpick"]["newsletter_rec"], "BUY")
        self.assertEqual(picks["Testpick"]["action"], "SELL")
        self.assertIsNone(picks["Ohneempfehlung"]["newsletter_rec"])
        self.assertEqual(picks["Ohneempfehlung"]["action"], "BUY")

    def test_stored_codes_map_like_the_report(self):
        self.login()
        store = Store(self.root / "data" / "agent.db")
        store.save_suggestions(ws.ISSUE_RUN, f"issue:{ws.ISSUE_KEY}", [
            {"key": "name:testpick", "name": "Testpick", "action": "SELL", "confidence": 60,
             "isin": None, "symbol": None, "newsletter_rec": "H"},
            {"key": "name:norec", "name": "Ohneempfehlung", "action": "BUY", "confidence": 45,
             "isin": None, "symbol": None, "newsletter_rec": "V"}])
        store.close()
        picks = self.picks()
        self.assertEqual(picks["Testpick"]["newsletter_rec"], "HOLD")
        self.assertEqual(picks["Ohneempfehlung"]["newsletter_rec"], "SELL")

    def test_page_shows_newsletter_and_ai_call_side_by_side(self):
        self.login()
        html = self.client.get(f"/issues/{ws.ISSUE_KEY}").text
        self.assertIn("<th>AI call</th>", html)
        cells = self.pick_cells(html, "Testpick")
        self.assertEqual((cells[1], cells[2]), ("BUY", "SELL"))
        cells = self.pick_cells(html, "Ohneempfehlung")
        self.assertEqual((cells[1], cells[2]), ("–", "BUY"))


class PageTests(ApiTestCase):
    def test_pages_redirect_to_login_without_session(self):
        for path in ("/", "/archive", "/daily/2026-11-05", "/issues/2026-22"):
            r = self.client.get(path, follow_redirects=False)
            self.assertEqual(r.status_code, 303, path)
            self.assertEqual(r.headers["location"], "/login")

    def test_login_page_renders(self):
        r = self.client.get("/login")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Sign in", r.text)

    def test_wrong_password_shows_message_on_login_page(self):
        r = self.client.post("/login", data={"password": "wrong"})
        self.assertEqual(r.status_code, 401)
        self.assertIn("That password did not work. Try again.", r.text)  # the page's wording (#80)

    def test_form_login_redirects_home(self):
        r = self.client.post("/login", data={"password": ws.PASSWORD}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/")

    def test_form_login_cookie_has_no_secure_flag_by_default(self):
        r = self.client.post("/login", data={"password": ws.PASSWORD}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn(auth.COOKIE, r.headers["set-cookie"])
        self.assertFalse(SECURE_FLAG.search(r.headers["set-cookie"]), r.headers["set-cookie"])

    def test_form_login_cookie_is_secure_when_switch_is_on(self):
        client = TestClient(ws.make_app(self.root, cookie_secure=True))
        r = client.post("/login", data={"password": ws.PASSWORD}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertTrue(SECURE_FLAG.search(r.headers["set-cookie"]), r.headers["set-cookie"])

    def test_overview_daily_issue_archive_render_with_data(self):
        ws.seed(self.root)
        ws.write_reports(self.root)
        self.client.post("/login", data={"password": ws.PASSWORD})
        overview = self.client.get("/")
        self.assertEqual(overview.status_code, 200)
        self.assertIn("Testlauf Tagesbericht", overview.text)
        daily = self.client.get(f"/daily/{ws.DAILY_DATE}")
        self.assertEqual(daily.status_code, 200)
        self.assertIn("Beispiel AG", daily.text)
        issue = self.client.get(f"/issues/{ws.ISSUE_KEY}")
        self.assertEqual(issue.status_code, 200)
        self.assertIn("Testpick", issue.text)
        self.assertEqual(self.client.get("/archive").status_code, 200)

    def test_missing_pages_are_404(self):
        self.client.post("/login", data={"password": ws.PASSWORD})
        self.assertEqual(self.client.get("/daily/1999-01-01").status_code, 404)
        self.assertEqual(self.client.get("/issues/1999-01").status_code, 404)

    def test_logout_form_returns_to_login(self):
        self.client.post("/login", data={"password": ws.PASSWORD})
        r = self.client.post("/logout", follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/login?signed_out=1")


class DatabaseCheckTests(unittest.TestCase):
    """database_ok opens exactly the file it is given, even when its name holds URI characters."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.data = self.root / "data"

    def test_valid_database_with_uri_characters_in_its_name(self):
        db = self.data / "agent #1 ?x %41.db"
        Store(db).close()
        self.assertTrue(database_ok(db))

    def test_hash_in_name_does_not_open_a_different_file(self):
        Store(self.data / "agent").close()  # a valid database under the name before the '#'
        missing = self.data / "agent#1.db"
        self.assertFalse(database_ok(missing))
        self.assertFalse(missing.exists())

    def test_percent_escape_in_name_is_read_literally(self):
        db = self.data / "agent%41.db"  # a literal '%41' in the name, not the letter 'A'
        Store(db).close()
        self.assertTrue(database_ok(db))

    def test_missing_and_non_database_files(self):
        self.assertFalse(database_ok(self.data / "missing.db"))
        junk = self.data / "junk.db"
        junk.write_bytes(b"not a database" * 64)
        self.assertFalse(database_ok(junk))


class CookieEnvTests(unittest.TestCase):
    """The BOERSEN_WEB_COOKIE_SECURE environment variable reaches the cookie through create_app."""

    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)

    def login_cookie(self, value: str | None) -> str:
        env = {} if value is None else {auth.COOKIE_SECURE_ENV: value}
        with mock.patch.dict(os.environ, env):
            app = create_app(ws.make_cfg(self.root), password_hash=auth.hash_password(ws.PASSWORD, n=2 ** 10),
                             secret=ws.TEST_SECRET)
        r = TestClient(app).post("/api/login", json={"password": ws.PASSWORD})
        self.assertEqual(r.status_code, 200, r.text)
        return r.headers["set-cookie"]

    def test_env_one_sets_secure_flag(self):
        self.assertTrue(SECURE_FLAG.search(self.login_cookie("1")))

    def test_env_unset_has_no_secure_flag(self):
        self.assertFalse(SECURE_FLAG.search(self.login_cookie(None)))

    def test_env_zero_has_no_secure_flag(self):
        self.assertFalse(SECURE_FLAG.search(self.login_cookie("0")))


class ReadOnlyBackfillTablesTests(unittest.TestCase):
    """The web view opens agent.db read-only; the history tables (#154) must refuse writes there."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        path = Path(self.tmp.name) / "agent.db"
        Store(path).close()
        self.ro = ReadOnlyStore.open(path)
        self.addCleanup(self.ro.close)

    def test_writes_to_the_new_tables_are_refused(self):
        import sqlite3
        writes = [
            ("INSERT INTO watchlist (isin, symbol, name, added_on) VALUES (?,?,?,?)",
             ("DE0005140008", "DBK.DE", "Deutsche Bank", "2026-11-05")),
            ("INSERT INTO price_status (series, reason, checked, accepted) VALUES (?,?,?,?)",
             ("csv:X", "provider error: x", "2026-11-05", 0)),
            ("INSERT INTO history_drops (ident, dropped_on) VALUES (?,?)", ("DE0005140008", "2026-11-05")),
        ]
        for sql, args in writes:
            with self.assertRaises(sqlite3.OperationalError, msg=sql):
                self.ro.db.execute(sql, args)
        self.assertEqual(self.ro.db.execute("SELECT COUNT(*) FROM watchlist").fetchone()[0], 0)


class ArchiveOrderTests(ApiTestCase):
    """The archive (#180): every report on disk, newest first across both kinds; `limit` cuts after the sort.
    Generated files and issue rows only."""

    def make_report(self, name: str, changed: datetime | None = None) -> None:
        reports = self.root / "reports"
        reports.mkdir(exist_ok=True)
        path = reports / name
        path.write_bytes(b"x")
        if changed is not None:
            os.utime(path, (changed.timestamp(), changed.timestamp()))

    def add_issue(self, key: str, issue_date: str) -> None:
        store = Store(self.root / "data" / "agent.db")
        with store.db:
            store.db.execute("INSERT INTO issues VALUES (?,?,?,?,?,?,?)",
                             (key, issue_date, None, issue_date + "T08:00:00", "{}", "{}", "[]"))
        store.close()

    def archive(self, query: str = "") -> list[dict]:
        self.login()
        r = self.client.get("/api/archive" + query)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["items"]

    def test_more_than_fifty_briefs_keep_the_newsletter_report(self):
        for i in range(60):  # 1 Jan to 1 Mar 2026
            self.make_report(f"{(date(2026, 1, 1) + timedelta(days=i)).isoformat()}_daily-brief.md")
        self.make_report("2026-22_newsletter-report.pdf")
        self.add_issue("2026-22", "2026-02-27")  # inside the newest 50 items
        items = self.archive()  # default limit 50
        self.assertEqual(len(items), 50)
        self.assertEqual(items[0]["title"], "Daily brief 2026-03-01")
        self.assertIn("Newsletter report 2026-22", [i["title"] for i in items])

    def test_briefs_and_reports_are_interleaved_by_date_with_ties(self):
        for day in ["2026-02-20", "2026-02-27", "2026-03-02"]:
            self.make_report(f"{day}_daily-brief.md")
        self.make_report("2026-21_newsletter-report.pdf")
        self.make_report("2026-22_newsletter-report.pdf")
        self.make_report("2026-23_newsletter-report.pdf")
        self.add_issue("2026-21", "2026-02-27")
        self.add_issue("2026-22", "2026-02-27")
        self.add_issue("2026-23", "2026-02-13")
        self.assertEqual([i["title"] for i in self.archive("?limit=500")], [
            "Daily brief 2026-03-02",
            "Newsletter report 2026-22",  # same date: the report first, then the higher issue key
            "Newsletter report 2026-21",
            "Daily brief 2026-02-27",
            "Daily brief 2026-02-20",
            "Newsletter report 2026-23",
        ])

    def test_limit_cuts_after_the_sort_and_one_report_counts_once(self):
        for name in ["2026-02-27_daily-brief.pdf", "2026-02-27_daily-brief.html", "2026-02-27_daily-brief.md",
                     "2026-03-02_daily-brief.md", "2026-01-05_daily-brief.md"]:
            self.make_report(name)
        self.make_report("2026-22_newsletter-report.pdf")
        self.add_issue("2026-22", "2026-02-20")
        items = self.archive("?limit=2")
        self.assertEqual([i["title"] for i in items], ["Daily brief 2026-03-02", "Daily brief 2026-02-27"])
        self.assertEqual([f["kind"] for f in items[1]["files"]], ["pdf", "html", "md"])

    def test_issue_without_a_date_uses_the_newest_change_time_of_its_files(self):
        self.make_report("2026-30_newsletter-report.pdf", changed=datetime(2026, 2, 26, 12, 0))
        self.make_report("2026-02-20_daily-brief.md")
        self.make_report("2026-03-02_daily-brief.md")
        self.add_issue("2026-29", "2026-02-27")  # the database is there, but has no row for 2026-30
        self.assertEqual([i["title"] for i in self.archive("?limit=500")], [
            "Daily brief 2026-03-02", "Newsletter report 2026-30", "Daily brief 2026-02-20"])

    def test_no_database_file_still_lists_by_change_time(self):
        self.make_report("2026-30_newsletter-report.pdf", changed=datetime(2026, 2, 26, 12, 0))
        self.make_report("2026-02-20_daily-brief.md")
        self.make_report("2026-03-02_daily-brief.md")
        self.assertFalse((self.root / "data" / "agent.db").exists())
        self.assertEqual([i["title"] for i in self.archive("?limit=500")], [
            "Daily brief 2026-03-02", "Newsletter report 2026-30", "Daily brief 2026-02-20"])

    def test_archive_page_lists_every_report_oldest_included(self):
        for i in range(520):
            self.make_report(f"{(date(2024, 1, 1) + timedelta(days=i)).isoformat()}_daily-brief.md")
        self.login()
        r = self.client.get("/archive")
        self.assertEqual(r.status_code, 200)
        # No analysis is stored for these days, so they are plain text (#224); each still has its file button.
        self.assertEqual(r.text.count('href="/api/reports/'), 520)
        self.assertEqual(r.text.count("no AI analysis"), 520)  # each of the 520 days has no page, so each shows the note
        self.assertIn('href="/api/reports/2024-01-01_daily-brief.md"', r.text)

    # ---- a daily item links to a page only when a daily analysis is stored (#224)
    def add_daily(self, day: str, analysis: bool) -> None:
        """Daily suggestions for the day; with `analysis`, also its stored daily analysis (without: a rules-only day)."""
        store = Store(self.root / "data" / "agent.db")
        if analysis:
            store.save_analysis(day, "daily", SimpleNamespace(model="test-model", data={}, usage={}),
                                day + "T08:00:00+01:00")
        store.save_suggestions(day, "daily", [{"key": "DE0000000001", "name": "Beispiel AG", "action": "SELL",
                                               "confidence": 70, "isin": "DE0000000001", "symbol": None}])
        store.close()

    def two_days(self) -> None:
        self.make_report("2026-02-20_daily-brief.md")
        self.make_report("2026-02-27_daily-brief.md")
        self.add_daily("2026-02-20", analysis=True)
        self.add_daily("2026-02-27", analysis=False)

    def test_daily_with_analysis_has_page_true(self):
        self.two_days()
        item = next(i for i in self.archive() if i["run_date"] == "2026-02-20")
        self.assertIs(item["page"], True)

    def test_rules_only_day_has_page_false(self):
        self.two_days()
        item = next(i for i in self.archive() if i["run_date"] == "2026-02-27")
        self.assertIs(item["page"], False)
        self.assertEqual([f["url"] for f in item["files"]], ["/api/reports/2026-02-27_daily-brief.md"])
        self.assertEqual(self.client.get("/daily/2026-02-27").status_code, 404)  # unchanged
        self.assertEqual(self.client.get("/api/daily/2026-02-27").status_code, 404)

    def test_day_with_files_and_no_database_rows_has_page_false_and_newsletter_has_no_page_field(self):
        self.make_report("2026-02-20_daily-brief.md")
        self.make_report("2026-22_newsletter-report.pdf")
        self.add_issue("2026-22", "2026-02-27")
        items = {i["title"]: i for i in self.archive()}
        self.assertIs(items["Daily brief 2026-02-20"]["page"], False)
        self.assertNotIn("page", items["Newsletter report 2026-22"])

    def test_archive_page_links_only_days_with_a_page(self):
        self.two_days()
        self.login()
        r = self.client.get("/archive")
        self.assertEqual(r.status_code, 200)
        self.assertIn('href="/daily/2026-02-20"', r.text)
        self.assertNotIn('href="/daily/2026-02-27"', r.text)
        self.assertEqual(r.text.count("no AI analysis"), 1)
        note = '<span class="muted">no AI analysis</span>'
        self.assertEqual(r.text.count(note), 1)  # the note is muted (#224)
        for title, has_note in (("Daily brief 27 Feb 2026", True), ("Daily brief 20 Feb 2026", False)):
            start = r.text.index(title)  # the title and the note are in the same table cell
            cell = r.text[start:r.text.index("</td>", start)]
            self.assertEqual(note in cell, has_note, title)
        self.assertIn('href="/api/reports/2026-02-27_daily-brief.md"', r.text)  # the file buttons stay
        self.assertIn('href="/api/reports/2026-02-20_daily-brief.md"', r.text)
        self.assertEqual(self.client.get("/api/reports/2026-02-27_daily-brief.md").status_code, 200)
        for link in re.findall(r'href="(/daily/[^"]+)"', r.text):  # no link ends on the 404 page
            self.assertEqual(self.client.get(link).status_code, 200, link)

    def test_archive_page_german_note(self):
        self.two_days()
        self.login()
        self.addCleanup(i18n.set_lang, "en")
        self.app_language("de")
        r = self.client.get("/archive")
        self.assertIn("keine KI-Analyse", r.text)
        self.assertNotIn("no AI analysis", r.text)
        self.assertNotIn('href="/daily/2026-02-27"', r.text)

    def app_language(self, code: str) -> None:
        app = self.client.app
        app.state.cfg = dataclasses.replace(app.state.cfg, report_language=code)


if __name__ == "__main__":
    unittest.main()
