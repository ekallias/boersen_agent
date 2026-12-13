"""The brief's fonts travel inside the HTML (#178): no page or PDF render asks another server for them."""
import base64
import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import weasyprint.urls as weasy_urls

from boersen_agent import brief
from tests.test_brief_email import DATA

FONT_FILES = Path(brief.__file__).resolve().parent / "web" / "static" / "fonts"
FONT_FACE = re.compile(r"@font-face\s*\{([^}]*)\}")
STYLE = re.compile(r"<style>(.*?)</style>", re.S)


def declared_faces(html: str) -> dict[str, tuple[str, bytes]]:
    """family -> (weight range, font bytes) for every @font-face rule that has its data inline."""
    faces = {}
    for rule in FONT_FACE.findall(html):
        family = re.search(r"font-family:\s*'([^']+)'", rule).group(1)
        weight = re.search(r"font-weight:\s*([\d ]+);", rule).group(1)
        payload = re.search(r"url\(data:font/woff2;base64,([A-Za-z0-9+/=]+)\)", rule).group(1)
        faces[family] = (weight, base64.b64decode(payload))
    return faces


class BriefFontsTests(unittest.TestCase):
    def setUp(self):
        self.html = brief.render(DATA)

    def test_no_link_or_remote_address_in_the_page(self):
        self.assertNotIn("<link", self.html.lower())
        self.assertNotIn("googleapis", self.html)
        for style in STYLE.findall(self.html):
            self.assertNotRegex(style, r"https?://", "a style in the brief points at another server")
            self.assertNotIn("@import", style)

    def test_both_families_are_defined_inline_from_the_repo_files(self):
        faces = declared_faces(self.html)
        self.assertEqual(set(faces), {"Fraunces", "Inter"})
        expected = {"Fraunces": ("500 600", "fraunces-500-600.woff2"), "Inter": ("400 600", "inter-400-600.woff2")}
        for family, (weight, file_name) in expected.items():
            self.assertEqual(faces[family][0], weight, family)
            self.assertEqual(faces[family][1], (FONT_FILES / file_name).read_bytes(), family)

    def test_pdf_renders_without_network_with_both_fonts_on_one_page(self):
        requested = []
        real_fetch = weasy_urls.URLFetcher.fetch

        def refuse_remote(fetcher, url, headers=None):
            # WeasyPrint would carry on without a remote resource and hide the problem, so the request is recorded.
            if url.startswith(("http://", "https://")):
                requested.append(url)
                raise ValueError(f"a brief render must not fetch {url}")
            return real_fetch(fetcher, url, headers)

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(brief.shutil, "which", return_value=None), \
                mock.patch.object(weasy_urls.URLFetcher, "fetch", refuse_remote):
            html_path, pdf_path = Path(tmp) / "brief.html", Path(tmp) / "brief.pdf"
            backend = brief.render_pdf(DATA, html_path, pdf_path)
            fonts = subprocess.run(["pdffonts", str(pdf_path)], capture_output=True, text=True, check=True).stdout
            info = subprocess.run(["pdfinfo", str(pdf_path)], capture_output=True, text=True, check=True).stdout

        self.assertEqual(backend, "weasyprint")
        self.assertEqual(requested, [], "the PDF render asked for a remote address")
        self.assertIn("Fraunces", fonts)
        self.assertIn("Inter", fonts)
        self.assertIn("Pages:           1", info)


if __name__ == "__main__":
    unittest.main()
