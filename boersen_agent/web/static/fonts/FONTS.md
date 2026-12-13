# Web fonts

Used by the web view (`boersen_agent/web/templates/base.html`), the same families as the daily brief.
Served by the web view at `/static/fonts/<file>`; no page loads fonts from another server.

| File | Family | Source | Changes |
|---|---|---|---|
| `fraunces-500-600.woff2` | Fraunces (SIL OFL 1.1) | `ofl/fraunces/Fraunces[SOFT,WONK,opsz,wght].ttf` in google/fonts | SOFT and WONK fixed at 0, weight limited to 500–600, subset to Latin, Latin-1, Latin Extended-A, general punctuation, € − and arrows; WOFF2 |
| `inter-400-600.woff2` | Inter (SIL OFL 1.1) | `ofl/inter/Inter[opsz,wght].ttf` in google/fonts | opsz fixed at 14, weight limited to 400–600, same subset; WOFF2 |

The same two files are embedded in the daily brief HTML as `data:` URIs (`boersen_agent/brief.py`, `font_faces()`),
so the brief HTML and its PDF render without fetching fonts from another server (#178).

Licence texts: `OFL-Fraunces.txt`, `OFL-Inter.txt` (copies of `OFL.txt` from google/fonts).
Neither font declares a Reserved Font Name in its copyright line, so the modified (subset, instanced) files
are distributed under the OFL.
