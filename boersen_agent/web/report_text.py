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
# A web address (http:// or https://) or an embedded data: address, up to the next space, quote, bracket or angle.
# Served exactly as written (#238), so a folder name inside one stays.
WEB_ADDRESS = re.compile(r"(?<!\w)(?:https?://|data:)[^\s\"'<>()\[\]]+", re.IGNORECASE)
# Markers that hold a kept address while the folder rules run. Private-use characters never occur in a folder name.
_KEEP_OPEN, _KEEP_CLOSE = "\ue000", "\ue001"
_KEEP = re.compile(_KEEP_OPEN + r"(\d+)" + _KEEP_CLOSE)
# A folder starts a path only when no path or word character comes before it: start of text, a space, a quote,
# `(`, `=`, `:` or `>`. So `docs/app/readme` keeps its `app` (#238).
_PATH_START = r"(?<![\w./\-])"


def program_folders(cfg) -> list[Path]:
    """The folders a served report must not name: the reports folder, the data folder, the folder the program
    runs from (its current folder) and the folder that holds the package. The package folder is taken as the program
    reached it (through a symlink, if there is one); `_forms` adds its real location too."""
    package_parent = Path(__file__).absolute().parents[2]
    return [Path(cfg.reports_dir), Path(cfg.data_dir), Path.cwd(), package_parent]


def _forms(folders: list[Path]) -> list[str]:
    """Every way a folder can be written in a report: its path as given and as resolved, plain and HTML-escaped,
    and its file: address. Only the root `/` is never hidden; a short folder such as `/app` is hidden like any other."""
    forms: set[str] = set()
    for folder in folders:
        for p in {folder, folder.resolve()}:
            if not p.is_absolute() or len(p.parts) < 2:
                continue
            forms.update({str(p), html.escape(str(p)), p.as_uri()})
    return sorted(forms, key=len, reverse=True)  # longest first: a folder inside another is replaced whole


def _keep_addresses(text: str) -> tuple[str, list[str]]:
    """Replaces every web and data: address with a marker. Returns the text and the addresses, in order."""
    kept: list[str] = []

    def hold(m: re.Match) -> str:
        kept.append(m.group(0))
        return f"{_KEEP_OPEN}{len(kept) - 1}{_KEEP_CLOSE}"
    return WEB_ADDRESS.sub(hold, text), kept


def _restore_addresses(text: str, kept: list[str]) -> str:
    return _KEEP.sub(lambda m: kept[int(m.group(1))], text)


def served_text(text: str, folders: list[Path]) -> str:
    """The report text with its `file:` pictures removed and the server's folder paths hidden.

    A web address (http:// or https://) and a data: address are served exactly as written, even when they hold a
    folder's path (#238). Elsewhere a folder is hidden when a path follows it (`<folder>/x` becomes `x`) or when it
    stands on its own: before a sentence's full stop, a trailing slash, a space, a quote or `<`: it becomes `.`, with
    the sentence's full stop absorbed (`cannot write to /srv/app.` is served as `cannot write to .`). A folder is
    hidden only where a path starts with it, not in the middle of a longer path (`docs/app/readme` stays). A longer
    name that only starts the same way (`<folder>.bak`, `<folder>-old`) is another folder and stays."""
    text = FILE_IMAGE.sub("", text)
    text, kept = _keep_addresses(text)
    for form in _forms(folders):
        text = re.sub(_PATH_START + re.escape(form) + r"/+(?=[^/\s\"'<>])", "", text)
        # A folder on its own becomes `.`; a sentence's full stop after it is taken in (no `..`), unless a name follows.
        text = re.sub(_PATH_START + re.escape(form) + r"/*(?![\w\-/]|\.[\w\-])\.?", ".", text)
    return _restore_addresses(text, kept)
