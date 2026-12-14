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


def program_folders(cfg) -> list[Path]:
    """The folders a served report must not name: the reports folder, the data folder, the folder the program
    runs from (its current folder) and the folder that holds the package."""
    package_parent = Path(__file__).resolve().parents[2]
    return [Path(cfg.reports_dir), Path(cfg.data_dir), Path.cwd(), package_parent]


def _forms(folders: list[Path]) -> list[str]:
    """Every way a folder can be written in a report: its path as given and as resolved, plain and HTML-escaped,
    and its file: address. A folder with fewer than two named parts (such as `/` or `/home`) is never hidden."""
    forms: set[str] = set()
    for folder in folders:
        for p in {folder, folder.resolve()}:
            if not p.is_absolute() or len(p.parts) < 3:
                continue
            forms.update({str(p), html.escape(str(p)), p.as_uri()})
    return sorted(forms, key=len, reverse=True)  # longest first: a folder inside another is replaced whole


def served_text(text: str, folders: list[Path]) -> str:
    """The report text with its `file:` pictures removed and the server's folder paths hidden."""
    text = FILE_IMAGE.sub("", text)
    for form in _forms(folders):
        # `<folder>/<rest>` becomes `<rest>`; a folder named on its own (not followed by a path character) becomes `.`
        text = re.sub(re.escape(form) + r"/+(?=[^/\s\"'<>])", "", text)
        text = re.sub(re.escape(form) + r"(?![\w./\-])", ".", text)
    return text
