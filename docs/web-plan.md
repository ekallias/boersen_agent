# Web view for the Börsen-Agent: plan and orchestration

Status: phases 1 to 4 are built (see "Built and not planned" below). This file began as the plan, written for
handover to a planning session (Opus); the Log at the end records what was done per session.

## Goal

A private, interactive web view fed from the same data as the daily brief and the issue report.
Plots are interactive (hover, zoom, pan, toggles, range buttons). Read-only: the web app never changes
the portfolio, config.toml or the rules. Two exceptions: (#68) the Settings page saves four presentation settings to
`web-settings.toml` in the data folder, which overrides config.toml (see docs/api-contract.md, "Settings"); and (#69)
the signed-in trade pages record a buy or sale and correct a recorded buy, through `portfolio.record_trade`, after a
review step (see docs/api-contract.md, "Trades").

## Current state (what exists)

- Reports: `reports/<date>_daily-brief.{pdf,html,md}` and `reports/<issue>_newsletter-report.{pdf,html,md}`,
  rendered from `boersen_agent/weekly.py`, `brief.py`, `pdfreport.py`, `report.py`.
- Charts today: static SVG (`svgcharts.py`, `charts.py`, `brief.py:sparkline`).
- Store: `data/agent.db` (SQLite, `boersen_agent/store.py`). Relevant tables: `issues`, `dispo`, `universe`,
  `sectors`, `prices`, `snapshots`, `transactions`, `analyses` (JSON per run and scope), `suggestions`.
- Gap: the chart inputs (weekly closes, stop levels, regime rows) are built at render time and not stored.
  The web view needs them stored per run.
- Scheduling: systemd user timers on 192.168.1.124 (`boersen-agent.timer`, `boersen-agent-issue-poll.timer`,
  `boersen-agent-issue-fallback.timer`). Config in `config.toml` (git-ignored) and `config.example.toml`.

## Decisions (recommended, to confirm)

- Stack: FastAPI + Jinja2 templates + HTMX + Plotly.js (bundled locally, no CDN).
- Access: LAN or VPN only (Tailscale suggested). Single user with a password hash. No public exposure.
- Runs as a systemd user service, like the other jobs. New `[web]` section in config.
- No secrets (API keys, SMTP password) shown or stored by the web app.

Open questions for the user (answer before Phase 1):
1. Access: LAN only, or remote over VPN?
2. Users: only the owner?
3. Language: German, English, or both?
4. Priority: phone first or desktop first?
5. Ship Phase 1 (read-only core) first?

## Phases

| Phase | Scope | Rough effort (focused days) |
|---|---|---|
| 0 | Decisions above, API contract | short session |
| 1 | Read-only core: overview, daily brief, issue report, archive, login, service | 2–3 |
| 2 | Interactive Plotly charts, range buttons, toggles, saved chart inputs | 2 |
| 3 | Positions table, security detail, filters, strategy what-if (display only) | 2 |
| 4 | Headless-browser tests, phone and desktop screenshots, backup, docs | 1–2 |

## Built and not planned

Built (as of #37, on main):

- Phase 1: `/healthz`, `/api/session`, login and logout, `/api/overview`, `/api/runs`, `/api/daily/{date}`,
  `/api/issues/{key}`, `/api/archive`, `/api/reports/{name}`; pages for overview, daily brief, issue report,
  archive and sign-in; the systemd user unit template in `deploy/`.
- Phase 2: price charts (Plotly, bundled locally) on the daily and issue pages, drawn from the stored chart inputs.
- Phase 3: `/api/positions`, `/api/securities/{key}`, `/api/strategy/whatif`, and the positions and security pages.
- Stocks (#30): `/api/stocks`, `/api/stocks/{key}`, and the stocks pages.
- Phase 4 (#37): Playwright browser tests (skipped when Playwright or Chromium is missing), `tools/screenshots.py`,
  `python -m boersen_agent backup`, and the README "Web view" section.

Not planned (owner decisions, do not build without a new decision):

- `GET /api/charts/{scope}/{run_key}` and `GET /api/history/value` (removed from the contract in #36).
- A regime table on the issue page (#36; the `regime` fields in the overview, daily and issue responses stay).
- Chart inputs for runs made before they were stored: they stay without charts (`has_chart_inputs` is false).
- Scheduling backups, deleting old backups, and off-site copies (#37).
- Remote access over a VPN or the internet: the web view is LAN only, one owner account.

## Chunks

Each chunk is a separate session with its own branch (or worktree). Chunks B, C and D run in parallel
once the contract (chunk 0) is written.

| Chunk | Owns | Depends on | Done when |
|---|---|---|---|
| 0. Contract | `docs/api-contract.md` | — | response shape for every endpoint written |
| A. Chart inputs | `store.py`, new `chart_data.py`, `tests/test_chart_data.py` | — | a test reproduces a past chart's numbers from storage |
| B. JSON API | `boersen_agent/web/api.py`, `tests/test_api.py` | 0, A | endpoints match the contract |
| C. Pages | `boersen_agent/web/templates/` | 0 | overview, positions and archive render; screenshot test passes |
| D. Charts | `boersen_agent/web/static/charts.js` | 0 | price and regime charts render with hover and zoom |
| E. Service and login | `boersen_agent/web/auth.py`, systemd unit, `tests/test_auth.py` | B, C | login works; service restarts cleanly |
| F. Review | all of the above | all | rules untouched; numbers match the PDF for the same run |

## Orchestration rules

- Read this file first. Do not re-read the whole codebase; open only the files your chunk owns.
- One owner per file. If a chunk needs a change outside its files, write it in the plan file under
  "Requests" and stop, rather than editing.
- Each session ends with a 5–10 line summary appended to "Log" below: changed files, test result, open items.
- Never change the contract without updating `docs/api-contract.md` and the contract test.
- Do not change rules, the PDF code or the config secrets. Do not commit to the default branch.
- Do not include model identifiers in commits or PR text.

## Model assignment

- Opus 5.5: this planning session, chunk 0 (contract), chunk A (data model change), chunk F (review).
- Sonnet 5.5: chunks B, C, D, E.
- Start a new session per chunk. Keep each brief under about a page.

## Requests

Changes needed outside the owner's files. The owner of the target file applies them; nobody else edits.

1. DONE 2026-11-08 (applied by the planning session, untested, see Log). `agent.py` (chunk A follow-up, needed before B can serve real data): after `_charts()` in `daily` and `issue`
   runs call `chart_data.save(self.store, run_date, scope, figs, chart_data.regime_rows(ms), brief_actions)`.
   `ms` is the MarketState already used by `weekly.py` and `brief.py`.
2. DONE 2026-11-08 (same). `agent.py`, `brief.py` (same follow-up): keep the week dates next to the closes. `brief._series` returns
   closes and stops only; return the matching `dates` too and put them into `stock_series`, `idea_series` and
   the brief's action dicts as `dates` (ISO strings). Add `key` to the brief's action dicts (brief.py ~line 418)
   so they can be matched to calls. Until then the contract's `Series.dates` is `null`.
3. Chunk B: write `tests/test_api_contract.py` that checks the top-level keys of every endpoint in
   `docs/api-contract.md` against a fixture database.
4. Backfill: past runs have no chart inputs. Not planned; `GET /api/charts/...` answers `404` for them.

## Log

- 2026-11-08: plan written. Not started.
- 2026-11-08 (planning session): decisions confirmed by the owner: LAN only, owner only, English, desktop first,
  Phase 1 first. Chunk 0 done: `docs/api-contract.md` (v1; Phase 3 shapes marked provisional).
  Chunk A written: new table `chart_inputs` and `Store.save_chart_inputs/chart_inputs/chart_runs` in `store.py`,
  new `boersen_agent/chart_data.py` (`regime_rows`, `collect`, `save`, `load`), `tests/test_chart_data.py`
  (round trip plus identical SVGs rendered from storage). **Tests not run**: the shell was unavailable in this
  session; run `python -m unittest tests.test_chart_data` and the full suite first.
  Not wired in yet: `agent.py` does not call `chart_data.save` (Requests 1-2), so no real run stores inputs.
  Open: week dates are not stored until Request 2 is done; B can start against fixtures meanwhile.
- 2026-11-08 (planning session, follow-up): Requests 1-2 applied. `agent.py`: new `_store_chart_inputs` called at
  the end of `daily()` (scope `daily`, with the brief's actions) and in `biweekly()` (scope `issue:<key>`);
  `_stock_series`/`_idea_series` now carry `dates`; `daily()` shares one weekly fetch per symbol between
  `closes_for` and the new `dates_for`. `brief.py`: new `_chart_dates`; `daily_data(..., dates_for=None)`;
  action dicts gain `dates` and `key`. The PDF output is unchanged. **Still untested** (shell unavailable):
  run the full suite, then one `finish` and check `chart_inputs` has rows for both scopes.
- 2026-12-10 (#37, phase 4): `boersen_agent/backup.py` and the `backup --dest` subcommand; `tests/test_backup.py`
  (11 tests, generated data, passing without a browser). `tests/test_browser.py` and `tests/browser_support.py`
  (Playwright; skipped here because the package is not installed on the host). `tools/screenshots.py`
  (not run here, same reason). `requirements-dev.txt`. README "Web view" section. This file's status updated.
