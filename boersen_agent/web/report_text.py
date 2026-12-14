"""The text of a report file as the web view serves it (#233).

Only `.html` and `.md` reports are scrubbed, and only in the served copy: the file on disk and the PDFs are not changed.
Two things are removed:
- `<img>` tags whose address is a `file:` address (a picture on the server's disk; old reports only). Pictures inside
  the page (`data:` addresses, SVG) stay.
- The server's folder paths: the reports folder, the data folder and the folder the program runs from, each as
  written and as its real location. The part after a folder stays, so `/srv/app/data/.charts/a.png` is served as
  `.charts/a.png`; a folder named on its own becomes `.`.
"""
from __future__ import annotations

import html
import re
from pathlib import Path

# A picture that points at a file on the server's disk. Quoted or unquoted `file:` addresses.
FILE_IMAGE = re.compile(r"<img\b[^>]*\bsrc\s*=\s*[\"']?\s*file:[^>]*>", re.IGNORECASE)
# One character of a web or data: address. A bracket pair (one level, such as `a(1)` or `f[x]`) may sit inside an
# address; a bracket that closes a `(...)` or a Markdown link ends it.
_ADDRESS_CHAR = r"[^\s\"'<>()\[\]]"
_ADDRESS_PART = rf"(?:{_ADDRESS_CHAR}|\({_ADDRESS_CHAR}*\)|\[{_ADDRESS_CHAR}*\])"
# A web address (http:// or https://) or a data: address: `data:`, an optional type and `;` options, then a comma.
# Served exactly as written (#238), so a folder name inside one stays. `data:/app/x` is a path, not an address.
WEB_ADDRESS = re.compile(
    rf"(?<!\w)(?:https?://{_ADDRESS_PART}+|data:(?:[\w.+-]+/[\w.+-]+)?(?:;[\w.+=-]+)*,{_ADDRESS_PART}*)",
    re.IGNORECASE,
)
# A folder starts a path unless a word character, `.`, `/` or `-` comes right before it. So the start of the text and
# any other character (a space, a quote, a bracket, a backtick, `=`, `:`, `>`, `~`, `)`) count as a start, and
# `docs/app/readme` keeps its `app` (#238). Kept as it was in #233: `~/app/readme` is served as `~readme`.
_PATH_START = r"(?<![\w./\-])"
# The scheme and host of a file: address of a server folder: `file:///app`, `FILE://localhost/app`, in any letter case.
_FILE_SCHEME = r"(?i:file)://(?:(?i:localhost))?"


def program_folders(cfg) -> list[Path]:
    """The folders a served report must not name: the reports folder, the data folder, the folder the program
    runs from (its current folder) and the folder that holds the package. The package folder is taken as the program
    reached it (through a symlink, if there is one); `_forms` adds its real location too."""
    package_parent = Path(__file__).absolute().parents[2]
    return [Path(cfg.reports_dir), Path(cfg.data_dir), Path.cwd(), package_parent]


def _forms(folders: list[Path]) -> list[str]:
    """Every way a folder can be written in a report: its path as given and as resolved, plain and HTML-escaped.
    Only the root `/` is never hidden; a short folder such as `/app` is hidden like any other."""
    forms: set[str] = set()
    for folder in folders:
        for p in {folder, folder.resolve()}:
            if not p.is_absolute() or len(p.parts) < 2:
                continue
            forms.update({str(p), html.escape(str(p))})
    return sorted(forms, key=len, reverse=True)  # longest first: a folder inside another is replaced whole


def _file_paths(folders: list[Path]) -> list[str]:
    """The path part of each folder's file: address, in each way it can be written: percent-encoded as a file: URL
    writes it (`/srv/my%20app`), as it is (`/srv/my app`, `/srv/a&b`) and HTML-escaped (`/srv/a&amp;b`) (#241).
    Longest first, like `_forms`."""
    paths: set[str] = set()
    for folder in folders:
        for p in {folder, folder.resolve()}:
            if p.is_absolute() and len(p.parts) >= 2:
                paths.update({p.as_uri()[len("file://"):], str(p), html.escape(str(p))})
    return sorted(paths, key=len, reverse=True)


def _marker_chars(text: str) -> tuple[str, str]:
    """Two private-use characters that the text does not hold, to mark kept addresses (#241). The text itself may hold
    any of them (text from a PDF can), so the markers are chosen per text and never clash with it."""
    present = set(text)
    free = [chr(code) for code in range(0xE000, 0xF900) if chr(code) not in present]
    return free[0], free[1]


def _keep_addresses(text: str) -> tuple[str, list[str], tuple[str, str]]:
    """Replaces every web and data: address with a marker. Returns the text, the addresses in order and the markers."""
    open_, close = _marker_chars(text)
    kept: list[str] = []

    def hold(m: re.Match) -> str:
        kept.append(m.group(0))
        return f"{open_}{len(kept) - 1}{close}"
    return WEB_ADDRESS.sub(hold, text), kept, (open_, close)


def _restore_addresses(text: str, kept: list[str], markers: tuple[str, str]) -> str:
    open_, close = markers
    keep = re.compile(re.escape(open_) + r"(\d+)" + re.escape(close))
    return keep.sub(lambda m: kept[int(m.group(1))], text)


def served_text(text: str, folders: list[Path]) -> str:
    """The report text with its `file:` pictures removed and the server's folder paths hidden.

    A web address (http:// or https://) and a data: address are served exactly as written, even when they hold a
    folder's path (#238), and whatever private-use characters the text holds (#241). Elsewhere a folder is hidden when
    a path follows it (`<folder>/x` becomes `x`) or when it stands on its own: before a sentence's full stop, a trailing
    slash, a space, a quote or `<`: it becomes `.`, with the sentence's full stop absorbed (`cannot write to /srv/app.`
    is served as `cannot write to .`). A folder is hidden only where a path starts with it, not in the middle of a
    longer path (`docs/app/readme` stays). A file: address of a folder is hidden the same way, with or without
    `localhost`, in any letter case, and with the folder percent-encoded, plain or HTML-escaped
    (`FILE://localhost/app/x` is served as `x`; `file:///srv/my app/x.png` as `x.png`). A longer name that only starts
    the same way (`<folder>.bak`, `<folder>-old`) is another folder and stays."""
    text = FILE_IMAGE.sub("", text)
    text, kept, markers = _keep_addresses(text)
    for path in _file_paths(folders):
        text = re.sub(rf"(?<!\w){_FILE_SCHEME}{re.escape(path)}/+(?=[^/\s\"'<>])", "", text)
        text = re.sub(rf"(?<!\w){_FILE_SCHEME}{re.escape(path)}/*(?![\w\-/]|\.[\w\-])\.?", ".", text)
    for form in _forms(folders):
        text = re.sub(_PATH_START + re.escape(form) + r"/+(?=[^/\s\"'<>])", "", text)
        # A folder on its own becomes `.`; a sentence's full stop after it is taken in (no `..`), unless a name follows.
        text = re.sub(_PATH_START + re.escape(form) + r"/*(?![\w\-/]|\.[\w\-])\.?", ".", text)
    return _restore_addresses(text, kept, markers)
