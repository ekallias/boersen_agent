"""The brief HTML in Chromium with the network blocked: Fraunces and Inter still load from the page itself (#178)."""
import tempfile
import unittest
from pathlib import Path

from boersen_agent import brief
from tests.test_brief_email import DATA

try:
    from playwright.sync_api import sync_playwright
except ImportError:
    sync_playwright = None


class BriefFontsInBrowserTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if sync_playwright is None:
            raise unittest.SkipTest("the Playwright package is not installed (pip install -r requirements-dev.txt)")
        cls._playwright = sync_playwright().start()
        try:
            cls.browser = cls._playwright.chromium.launch()
        except Exception as e:  # missing browser binary, or one that cannot start here
            cls._playwright.stop()
            raise unittest.SkipTest(f"Chromium for Playwright is not available "
                                    f"(python -m playwright install chromium): {e}") from e

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls._playwright.stop()

    def test_both_fonts_load_with_the_network_blocked(self):
        blocked = []
        with tempfile.TemporaryDirectory() as tmp:
            page_file = Path(tmp) / "brief.html"
            page_file.write_text(brief.render(DATA), encoding="utf-8")
            context = self.browser.new_context()

            def block_remote(route):
                if route.request.url.startswith(("http://", "https://")):
                    blocked.append(route.request.url)
                    route.abort()
                else:
                    route.continue_()

            context.route("**/*", block_remote)
            try:
                page = context.new_page()
                page.goto(page_file.as_uri())
                loaded = page.evaluate("""async () => {
                    await document.fonts.ready;
                    return Array.from(document.fonts)
                        .filter(f => f.status === 'loaded')
                        .map(f => f.family.replace(/["']/g, ''));
                }""")
            finally:
                context.close()
        self.assertEqual(blocked, [], "the brief page asked for a remote address")
        self.assertIn("Fraunces", loaded)
        self.assertIn("Inter", loaded)


if __name__ == "__main__":
    unittest.main()
