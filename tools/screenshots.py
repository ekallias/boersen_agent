"""Screenshots of every web view page at desktop (1280x800) and phone (390x844) width, from the sample data (#37, #229).

    python tools/screenshots.py --out ~/ba-screenshots

Needs Playwright and its Chromium (requirements-dev.txt). The data is the made-up sample that tools/sample_db.py builds;
it lives in a temporary folder that is removed afterwards. The output folder must be outside this repository.
"""
import argparse
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from tests import web_support as ws  # noqa: E402
from tests.browser_support import NOT_FOUND_PAGE, SIGNED_IN_PAGES, LiveServer  # noqa: E402
from tools import sample_db  # noqa: E402

VIEWPORTS = {"desktop": (1280, 800), "phone": (390, 844)}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="folder for the PNG files (outside the repository)")
    args = ap.parse_args(argv)
    out = Path(args.out).expanduser().resolve()
    if out == REPO or REPO in out.parents:
        print("error: choose an output folder outside the repository", file=sys.stderr)
        return 1
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("error: Playwright is not installed (pip install -r requirements-dev.txt)", file=sys.stderr)
        return 1
    out.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="ba-screenshots-"))
    written = []
    try:
        sample_db.build(root)
        with LiveServer(sample_db.open_app(root)) as server, sync_playwright() as p:
            try:
                browser = p.chromium.launch()
            except Exception as e:
                print(f"error: Chromium for Playwright is not available (python -m playwright install chromium): {e}",
                      file=sys.stderr)
                return 1
            try:
                for vp_name, (width, height) in VIEWPORTS.items():
                    context = browser.new_context(viewport={"width": width, "height": height})
                    page = context.new_page()
                    page.goto(server.url + "/login")
                    page.wait_for_load_state("networkidle")
                    target = out / f"login-{vp_name}.png"
                    page.screenshot(path=str(target), full_page=True)
                    written.append(target)
                    page.fill("input[name=password]", ws.PASSWORD)
                    page.click("button[type=submit]")
                    page.wait_for_url(server.url + "/")
                    for name, path in SIGNED_IN_PAGES + [NOT_FOUND_PAGE]:
                        page.goto(server.url + path)
                        page.wait_for_load_state("networkidle")
                        target = out / f"{name}-{vp_name}.png"
                        page.screenshot(path=str(target), full_page=True)
                        written.append(target)
                    context.close()
            finally:
                browser.close()
    finally:
        ws.cleanup(root)
    for path in written:
        print(path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
