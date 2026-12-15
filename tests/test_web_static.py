"""The web pages and app.css load nothing from another host (#155): no URL to another host, no script or link tag
outside /static/, no @import. The price flag adds an inline SVG and no file. Generated data only."""
import re
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from tests import price_flag_support as pfs
from tests import web_support as ws

CSS = Path(__file__).resolve().parent.parent / "boersen_agent" / "web" / "static" / "app.css"
# A reference to another host: a src, href or action with an http(s) or protocol-relative URL, or a url() in CSS.
EXTERNAL_ATTR = re.compile(r"""\b(?:src|href|action|poster|srcset)\s*=\s*["']?\s*(?:https?:)?//""", re.I)
EXTERNAL_CSS_URL = re.compile(r"""url\(\s*["']?\s*(?:https?:)?//""", re.I)
SCRIPT_SRC = re.compile(r"""<script\b[^>]*?\bsrc\s*=\s*["']([^"']*)["']""", re.I)
LINK_HREF = re.compile(r"""<link\b[^>]*?\bhref\s*=\s*["']([^"']*)["']""", re.I)


class StaticContentTests(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        pfs.seed_flag_stocks(self.root)
        self.client = TestClient(ws.make_app(self.root))
        self.client.post("/login", data={"password": ws.PASSWORD})
        a = pfs.CASES[0]["isin"]
        self.paths = ["/", "/stocks", "/recommendations", f"/stocks/{a}", "/positions", f"/securities/{a}",
                      f"/daily/{ws.DAILY_DATE}", f"/issues/{ws.ISSUE_KEY}", "/trades", "/archive", "/login"]

    def pages(self):
        for path in self.paths:
            with self.subTest(path=path):
                r = self.client.get(path)
                self.assertEqual(r.status_code, 200)
                yield path, r.text

    def test_pages_refer_to_no_other_host(self):
        for path, html in self.pages():
            with self.subTest(path=path):
                self.assertEqual(EXTERNAL_ATTR.findall(html), [])
                self.assertEqual(EXTERNAL_CSS_URL.findall(html), [])

    def test_script_and_link_tags_load_only_local_files(self):
        for path, html in self.pages():
            with self.subTest(path=path):
                for src in SCRIPT_SRC.findall(html):
                    self.assertTrue(src.startswith("/static/"), f"script from {src}")
                for href in LINK_HREF.findall(html):
                    self.assertTrue(href.startswith("/static/"), f"link to {href}")

    def test_the_price_flag_adds_no_file(self):
        html = self.client.get("/stocks").text
        self.assertIn('<svg class="price-flag-icon"', html)
        self.assertEqual(re.findall(r"<img\b", html), [])
        self.assertEqual(re.findall(r"\bsrc\s*=", html), [])

    def test_app_css_loads_nothing_from_another_host(self):
        css = CSS.read_text(encoding="utf-8")
        self.assertNotIn("@import", css)
        self.assertEqual(EXTERNAL_CSS_URL.findall(css), [])
        self.assertNotRegex(css, r"https?://")
        for url in re.findall(r"url\(\s*[\"']?([^)\"']*)", css):
            self.assertTrue(url.startswith(("/static/", "data:")), f"css url {url}")

    def test_the_price_flag_colours_are_existing_tokens(self):
        css = CSS.read_text(encoding="utf-8")
        block = css[css.index(".price-flag"):]
        block = block[:block.index("Empty state")] if "Empty state" in block else block[:4000]
        self.assertEqual(re.findall(r"#[0-9a-fA-F]{3,8}\b|rgba?\(", block), [], "a new colour value")


if __name__ == "__main__":
    unittest.main()
