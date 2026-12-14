# boersen-agent

A daily portfolio assistant built on the methods of the *Börsensignale* newsletter (Uwe Lang /
Klaus Haidorfer). **Scripts do the repeatable work, an AI analyst (Claude) does the judgment:**

- **Scripts:** pull each issue from Paperless and parse it, fetch market and rate data, evaluate the
  newsletter's rules ([docs/METHODS.md](docs/METHODS.md)), keep your portfolio, draw the charts,
  and lay out the PDFs.
- **Claude** reads the scripts' fact pack (plus the newsletter PDF on issue days). It weighs
  conflicting signals and makes a call per position, with a confidence and a reason. It also gives
  a verdict on each newsletter pick, names new ideas, lists risks and asks you questions. It keeps
  notes between runs.
- **Guardrails:**
  - Claude may only talk about securities in the fact pack, and confidences are clamped to 0–100.
  - Every number in the tables comes from the scripts.
  - Any call that differs from a stated newsletter rule is highlighted in red. That includes, above
    all, the 9-month-low sell rule.
  - Without an API key, or if the call fails, you get the rule-based report with a banner.

Outputs are a **one-page daily brief (HTML, also sent as the e-mail body)** with immediate action items and a detailed report for each
new issue. The biweekly report retains the market tables, charts and per-position rule detail that
would otherwise repeat in every daily report.
**It is decision support for your own account, not investment advice: it never trades, and
confidence means strength of evidence, not a probability of gain.**

Python 3.11+, `pip install -r requirements.txt` (anthropic, matplotlib, reportlab, weasyprint), plus
`pdftotext`/`pdfinfo` (poppler-utils) and the system libraries WeasyPrint needs: `libpango-1.0-0`,
`libpangoft2-1.0-0` and `libharfbuzz-subset0` on Debian/Ubuntu (see the WeasyPrint install guide for other systems).

Deployment guides:
- **[docs/HOMESERVER.md](docs/HOMESERVER.md):** on your own server, next to LiteLLM, n8n and Open
  WebUI.
- **[docs/CLAUDE_CLOUD.md](docs/CLAUDE_CLOUD.md):** entirely on Claude, as a scheduled Claude Code
  session with no API key.
- **[docs/OTHER_MODELS.md](docs/OTHER_MODELS.md):** Ollama or any OpenAI-compatible model instead of
  Claude.

## What it does

| When | What | Output |
|---|---|---|
| Every run (daily) | Checks Paperless for new issues of the correspondent "Börsen Signale" | — |
| New issue (every 2 weeks) | Parses the dashboard (p5), the Dispo-Liste (p8, with ISINs, K/H/V, 9-month stops) and the ~700-stock RS list (p9–15). Re-checks the market signals and picks with live data, screens for candidates; Claude reads the issue and the facts | `reports/<issue>_newsletter-report.pdf` |
| Daily | One-page summary of portfolio actions, strategy drift and current market context | `reports/<date>_daily-brief.html` (no PDF) |

Charts:
- **Issue report:** Gesamtsystem per issue, Zinsstruktur (newsletter vs. computed), the stock list
  as relative strength vs. KUV with your holdings and candidates marked, and allocation.

A Markdown copy of each report is kept as well (`keep_markdown`).

**Language:** set `[report] language = "de"` for German reports. That covers headings, tables, action
labels (VERKAUFEN, HALTEN …), rule reasons, charts, dates and numbers (1.234,56), and the AI writes
its text in German too. Internal codes stay English, so the history and the guardrails don't depend
on the language.

Duplicate uploads of the same issue are detected and skipped. Reports can also be uploaded to
Paperless (`upload_reports = true`).

### AI analyst

Set `ANTHROPIC_API_KEY`, or route through a LiteLLM gateway with `ANTHROPIC_BASE_URL` (see
docs/HOMESERVER.md). Defaults are in `[ai]`:

- **Model and effort:** `claude-opus-5-5`; effort `medium` daily, `high` on issue days.
- **Output:** structured JSON.
- **Fallbacks:** Anthropic's server-side refusal fallback is on (`server_fallbacks`).
- **Cost:** about $3–5 a month.

The fact pack sent to Claude contains your positions and values. Set `enabled = false` to keep
everything local; the reports are then rule-based only.

## Setup (home server, e.g. the Paperless LXC)

```bash
apt install -y poppler-utils libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 python3 python3-pip
git clone https://github.com/ekallias/boersen_agent.git /opt/boersen-agent
cd /opt/boersen-agent
pip install -r requirements.txt
cp config.example.toml config.toml
cp deploy/boersen-agent.env.example /etc/boersen-agent.env   # PAPERLESS_URL / _TOKEN, ANTHROPIC_API_KEY
chmod 600 /etc/boersen-agent.env
```

### Import your portfolio once

```bash
set -a; . /etc/boersen-agent.env; set +a
python3 -m boersen_agent portfolio import Bestandsaufstellung.csv
python3 -m boersen_agent portfolio show
```

Two CSV layouts are accepted:

- **The broker export ("Bestandsaufstellung")**, as is: `Bezeichnung;WKN;ISIN;Währung;Einstandskurs;Bestand`.
  It has no buy dates, so the import date is used, which delays the "12 months without a new high"
  review by a year.
- **The generic layout** of `portfolio.example.csv`. Add a `CASH` row if you want cash tracked.

Number rules for quantity and price (both layouts):

- **Broker export:** a dot is a thousands separator in groups of three (`1.200` is 1200, `1.200.000` is
  1200000, `1.200,50` is 1200.5). A comma is the decimal separator (`120,54321`). `12.5`, `0.500` and
  `1,200.50` are refused. `1,200` without a dot is read as 1.2, as before.
- **Generic layout:** `1200`, `12.5`, `12,5`, `41.50`, `1.2000` and `1.200,50` are read as written.
  `1.200`, `1,200` and `12.345` are refused as ambiguous: write `1200` for the large number, or `1.2` for
  the decimal.
- A comma before a dot (`1,200.50`) is refused in both layouts.

A refused value stops the whole import with the line, the field and the value named, and nothing is written.

Asset types are detected automatically:

- **Funds and ETFs** (LU/IE ISINs or fund names) get the price rules only. Their stock/bond/cash
  exposure is fetched from EODHD ETF fundamentals when using `provider = "eodhd"` with a plan that
  includes fund fundamentals ([API docs](https://eodhd.com/financial-apis/stock-etfs-fundamental-data-feeds),
  [allocation field definitions](https://eodhd.com/financial-academy/financial-faq/fundamentals-glossary-etf/)).
  Yahoo provides prices but not this asset-allocation breakdown. Missing fund composition is reported
  as unclassified, never assumed to be stocks.
- **Bonds** are valued in percent of nominal and counted as cash-like, as the newsletter does with its
  Bund position.

### Investment strategy

The editable `[strategy]` section in `config.toml` sets personal target allocations and high-risk
ISINs. The example defaults to 10% high-risk / 40% stocks / 50% safe; change these values to match
your own plan. Each report compares measured portfolio exposure with the targets. See
[docs/INVESTMENT_STRATEGY.md](docs/INVESTMENT_STRATEGY.md) for definitions and limitations. These
targets complement, but do not replace, the Börsensignale rules.

### Keep it in sync with your trades

The agent cannot see your broker, so record every trade:

```bash
python3 -m boersen_agent portfolio buy  --isin DE0007164600 --qty 10 --price 180.10 --currency EUR
python3 -m boersen_agent portfolio sell --isin DE0007164600 --qty 10 --price 191.00 --currency EUR --date 2026-11-12
```

### Stock splits (#168)

A split changes the share count, not the money. Record it once; your trades stay as they were and the holdings are
adjusted from the split date on (a 10:1 split turns 10 shares at 50 into 100 at 5; cost, cash and realized gains do
not change). Every command is a dry run until you add `--apply`:

```bash
python3 -m boersen_agent portfolio split --isin DE0007164600 --ratio 10:1 --date 2026-11-03           # preview
python3 -m boersen_agent portfolio split --isin DE0007164600 --ratio 10:1 --date 2026-11-03 --apply   # record
python3 -m boersen_agent portfolio split --remove 3 --apply     # remove split #3 (ids: portfolio show)
python3 -m boersen_agent portfolio split --isin DE0007164600 --date 2026-11-03 --dismiss --apply      # hide a suspected one
```

- `--ratio new:old`: `10:1` gives ten new shares for each old one, `1:10` is a reverse split.
- `--date` is the first trading day on the new share count, written `YYYY-MM-DD` (`20260202` is refused). Trades before
  it are adjusted; trades on it are not. A split typed by ISIN or by symbol is the same security as the holding.
- A split needs a holding the day before; cash and bonds cannot be split. A sale that the adjusted holding would not
  cover is refused, and nothing is written.
- **Suspected splits:** the daily run flags a price jump that looks like a split, and a re-fetch that changes old
  prices by a split factor. The price-data flag then warns "Suspected unrecorded split". It changes no holding. The
  warning ends when you record a split for that security within 7 days of the date, or dismiss it with `--dismiss`.
- The Trades page shows the adjusted holdings and the recorded splits. Splits are recorded and removed only on the
  command line, not in the web view.

### Symbols

ISINs are mapped to market-data symbols through the provider's search. Automatic matches are marked
unverified and cost 5 confidence points until you confirm them:

```bash
python3 -m boersen_agent symbols list
python3 -m boersen_agent symbols set DE0007164600 SAP.DE --name SAP   # confirm or correct
```

### First run, then schedule it

```bash
python3 -m boersen_agent run          # ingests all past issues (builds history), reports on the newest
cp deploy/boersen-agent.service deploy/boersen-agent.timer /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now boersen-agent.timer
```

The timer runs on weekdays at 18:15. Cron works as well:

```
15 18 * * 1-5  cd /opt/boersen-agent && set -a && . /etc/boersen-agent.env && python3 -m boersen_agent run
```

## Market data

| Provider | Cost | Notes |
|---|---|---|
| `yahoo` (default) | free | Unofficial endpoint: can rate-limit or change without notice. Fine to start with. |
| `eodhd` | paid (check current plans) | Official API with European exchanges (e.g. `SAP.XETRA`, `NESN.SW`), indices (`GDAXI.INDX`), FX, and ISIN search. Set `provider = "eodhd"` and `EODHD_API_TOKEN`. |
| `csv` | — | Offline/testing: `data/csv/<symbol>.csv` with `date,close`. |

Interest rates come from free official sources: FRED (US 10y/1y), the Bundesbank (Umlaufrendite)
and the ECB (Euribor 12M). Quotes are typically delayed about 15 minutes. The weekly rules only use
completed weeks: a stop broken intraweek shows as WATCH until the Friday close confirms it.

If you pay for a subscription, EODHD is the one this code supports. Check that the index and
commodity symbols in `config.py` match their catalogue.

**Stock splits.** When a stock or fund splits, the stored closes must move to the new scale too. The daily
refresh does this by itself when the overlap with the stored closes moves by more than 1%: it re-fetches the
whole series and replaces the stored rows (the new scale wins). If the re-fetch fails, returns nothing, or
starts more than 10 days after the first stored date, the old rows stay as they were and the stock is flagged
on the no-data list until a later run repairs it. Splits older than the last 10 days of stored history are
not seen by the daily check; use the command below for them.

**EODHD closes are not split-adjusted.** The `close` field that the code reads stays on the old scale after a
split, so a re-fetch does not repair an EODHD series. Split adjustment for EODHD is not implemented.

## Commands

```
python3 -m boersen_agent run [--json]        # daily job (JSON summary for n8n)
python3 -m boersen_agent daily               # daily brief only
python3 -m boersen_agent prepare [--issue K] # hand-off: fact packs for a Claude session / other model
python3 -m boersen_agent finish              # hand-off: validate analysis.json, render + publish PDFs
python3 -m boersen_agent ingest              # pull new issues (+ report)
python3 -m boersen_agent ingest-file X.pdf   # parse a local PDF
python3 -m boersen_agent report [2026-22]    # rewrite an issue report
python3 -m boersen_agent rebuild-charts [K]  # web view charts for an issue run without them (database only)
python3 -m boersen_agent portfolio import|buy|sell|show|split
python3 -m boersen_agent symbols list|set
python3 -m boersen_agent backup --dest DIR   # copy agent.db and reports into a new dated folder (see Web view)
python3 -m boersen_agent history refetch <ISIN or name>      # dry run: says what it would re-fetch
python3 -m boersen_agent history refetch <ISIN or name> --apply  # full re-fetch of one stock or fund (writes agent.db)
python3 -m boersen_agent history refetch --all               # dry run: lists the stored series it would re-fetch
python3 -m boersen_agent history refetch --all --apply       # re-fetch every stored provider series (writes agent.db)
```

`history refetch` replaces a stored series with a full re-fetch, using the same rules as the daily check
above. Without `--apply` it makes no provider call and no write. Accepted series (`history accept`) and
interest-rate series are never re-fetched. Back up `data/agent.db` before any `--apply`: it calls the provider
for each series it re-fetches.

## Web view

A web view of the same data: overview, daily brief, issue report, archive, positions, securities and stocks. Most
pages are read-only. It is for the LAN only, with one owner account, and its pages follow the report language (English or German). The web view
never changes `config.toml` or the rules. Two exceptions. The signed-in **Settings** page changes three
settings (report language, the market strip of the daily brief, the conclusion page) and
the AI model of the daily brief and of the weekly report (each one chosen from a drop-down list). They are saved to
`web-settings.toml` in the data folder, which overrides `config.toml`; `config.toml` is never written. The change
applies from the next daily or weekly run. Reset returns a setting to its `config.toml` value. Saving needs sign-in
and a form token (CSRF protection). A model change affects AI cost and the analysis text, and has no effect when AI
is off or in hand-off mode.
The signed-in **Trades** pages record a buy or sale and correct a recorded buy. Each save is a review step first, and
only the review's Save writes, through the same code as the command line. Holdings and cash update at once; positions
and reports update after the next daily run, and reports already made do not change.

**Numbers in the trade forms** (quantity, price per unit, fee), in both languages: a decimal comma or point is
read as decimal (`12,5` or `12.5`). A dot is a thousands separator only in groups of three with a decimal comma
or a second dot (`1.234,56` is 1234.56, `1.234.567` is 1234567). `1,000`, `1.000`, `1.234` and `12.345` are
refused as ambiguous, and the message gives both readings: `1,000` is 1000 or 1; `1.234` is 1234 or 1.2340;
`12.345` is 12345 or 12.3450. `1,234.56` and `1,234,567` are refused. The Edit form shows stored numbers in a
form these rules read back unchanged.

**Install.** The web view may use its own environment inside the checkout. From the checkout run `python3 -m venv .venv` and then `.venv/bin/pip install -r requirements.txt`. The pipeline's environment is not touched by this.

**Password.** Create the hash once and keep it in the environment file below:

```bash
python3 -m boersen_agent.web hash-password   # asks twice, prints the hash
```

**Environment variables.** Put them in a file only the service can read (for example
`~/.config/boersen-web.env`, `chmod 600`). Never put them in the repository.

| Variable | Needed | What it does |
|---|---|---|
| `BOERSEN_WEB_PASSWORD_HASH` | yes, to sign in | the hash from `hash-password` |
| `BOERSEN_WEB_SECRET` | no | random string; keeps sign-ins alive across restarts |
| `BOERSEN_WEB_HOST` | for the service | the server's LAN address, for example `192.168.1.20` |
| `BOERSEN_WEB_COOKIE_SECURE` | no, off by default | set to `1` only behind an HTTPS reverse proxy; over plain HTTP sign-in then fails |

**Run it.** From the checkout:

```bash
python3 -m boersen_agent.web serve --config config.toml --host 192.168.1.20 --port 8080
```

`serve` refuses an all-interfaces address such as `0.0.0.0`. The default host is `127.0.0.1`.

**LAN only.** Do not forward the port on the router and do not publish it. Anyone on the LAN who can reach
the port can try the password.

**Service.** `deploy/boersen-web.service` is a systemd user unit. Its paths are this host's: the checkout
`/mnt/boersen_agent` (`WorkingDirectory`), the environment `/mnt/boersen_agent/.venv` (`ExecStart`) and the data folder
`/mnt/boersen_agent/data` (`ReadWritePaths`). On another host, change these three paths to match, with `ReadWritePaths`
on the data folder from `config.toml`. Then copy the unit to `~/.config/systemd/user/` and run
`systemctl --user daemon-reload && systemctl --user enable --now boersen-web.service`.

**Backup.**

```bash
python3 -m boersen_agent --config config.toml backup --dest /path/to/backups
```

This writes a new folder `/path/to/backups/YYYY-MM-DD_HHMMSS/` with `agent.db` and `reports/` inside. The
database is opened read-only and copied with SQLite's backup function, so the copy is consistent even while a
daily job runs. The command deletes and overwrites nothing, and it never copies `config.toml` or env files.
It exits with code 1 and a message when the database is missing or the destination is not writable. Keep the
backups somewhere other than the data folder; the command refuses a destination inside the reports folder. Scheduling and off-site copies are not part of this command.

**Restore.** Restore into the checkout. The paths below are the defaults; if `[paths]` in `config.toml` says
otherwise, use those folders instead. Replace `YYYY-MM-DD_HHMMSS` with the backup folder you want.

```bash
systemctl --user stop boersen-web.service
mv data/agent.db data/agent.db.before-restore            # keep the current database aside
cp /path/to/backups/YYYY-MM-DD_HHMMSS/agent.db data/agent.db
mkdir -p reports                                          # in case the checkout has no reports folder yet
cp -rn /path/to/backups/YYYY-MM-DD_HHMMSS/reports/. reports/   # -n: never overwrite an existing report
systemctl --user start boersen-web.service
```

Every backup has a `reports/` folder, even an empty one, so the last `cp` always has a source. Symbolic links
in the reports folder are not backed up; the command prints a note for each one it skips.

Do not run the daily job during the restore. Once the web view opens and shows the expected data, delete
`agent.db.before-restore` yourself.

**Browser tests and screenshots (development).**

```bash
pip install -r requirements-dev.txt          # Playwright, not needed to run the service
python3 -m playwright install chromium
python3 tools/screenshots.py --out ~/ba-screenshots   # every page at 1280x800 and 390x844, generated data
```

The four browser modules (`tests/test_browser.py`, `test_overview_browser.py`, `test_positions_browser.py`,
`test_stocks_browser.py`) need Playwright and Chromium. The `full` and `browser` sets run them; without
Playwright they are skipped with the reason, and the rest of the suite still runs.

## Sample data (made up)

`tools/sample_db.py` builds a made-up data folder to try the app on: no real holdings, no network, no secrets.
Every name, ISIN, price and amount is invented.

```bash
python3 tools/sample_db.py                 # writes data/sample/ (git-ignored)
python3 -m boersen_agent --config data/sample/sample.toml portfolio show
```

Every command needs `--config data/sample/sample.toml`. The folder holds `agent.db`, `sample.toml` (it points only at
this folder, with Paperless, e-mail and AI off), `csv/` (price files) and `reports/` (placeholder files, not real
reports). Building again replaces the sample. A folder with an `agent.db` that the script did not build is refused,
and nothing in it changes. `python3 tools/sample_db.py FOLDER` builds elsewhere.

To look at the web view, set a throwaway password for this shell only and serve on port 8081:

```bash
export BOERSEN_WEB_PASSWORD_HASH="$(python3 -m boersen_agent.web hash-password)"   # type a throwaway password
python3 -m boersen_agent.web serve --config data/sample/sample.toml --host 127.0.0.1 --port 8081
```

Then open `http://127.0.0.1:8081`. The market strip reads the price files for the last 14 days: a sample built
more than 14 days ago shows dashes there, so build it again.

## Tests and tools

The test sets, from the repo root (synthetic data, fake Claude client, no network):

```bash
python3 tools/run_tests.py fast      # every test except the browser modules; no Chromium needed
python3 tools/run_tests.py browser   # only the browser modules (Playwright and Chromium)
python3 tools/run_tests.py full      # both sets in one run: the command a merge runs on the head SHA
python3 tools/run_tests.py full --slowest 10   # the same, and the 10 slowest tests
python3 tools/run_tests.py full --jobs 1       # one process instead of parallel workers
python3 tools/run_tests.py full --list         # print the test ids of a set without running them
```

`full`, `fast` and `browser` run in parallel workers by default: `--jobs auto` uses the CPU count this
machine allows (a cgroup quota included), at most one worker per GiB of memory. Each worker has its own
temporary folder; the browser server takes a free port from the OS, so workers do not clash. Tests are
shared out by the seconds recorded in `tools/test_timings.json`; after a change in test time, refresh it with
`python3 tools/run_tests.py full --record-timings` and commit the file. A parallel run records them too; the
times are wall time under load, which is what the split needs.

To run the full set on one commit while other work goes on (for example while a PR waits for review), start
it detached. The commit is exported with `git archive`, so the working tree and branch are left alone, and the
log starts with `HEAD=<sha>` and ends with `EXIT=<code>`:

```bash
setsid nohup tools/suite_at_commit.sh <commit> ~/suite-<short-sha>.log >/dev/null 2>&1 &
tail -n 1 ~/suite-<short-sha>.log      # EXIT=0 when every selected test passed
```

The PDF tests need `pdfinfo` and `pdftotext` from poppler-utils, and the WeasyPrint libraries (Pango, listed
above), all of which are installed in the Dockerfile. The runner
prints `ran`, `failures`, `errors`, `skipped` and the wall time, and exits 1 on any failure.

```bash
python3 tools/validate_parser.py /path/to/pdfs       # after a newsletter layout change
python3 tools/calibrate_zins.py data/agent.db        # computed vs. published yield curve
```

### Share-class check (read-only)

```bash
python3 tools/check_share_classes.py --db <path to agent.db>
```

Looks for ordinary and preference shares of one company that the stored data has mixed up (stock-list
matches, Dispo holdings, a shared market symbol). It opens the database read-only, writes nothing, and
prints the findings to the terminal. Exit codes: 0 no findings, 1 findings, 2 the check could not read
everything. A run on real data needs the owner's approval.

## Known limits

- **CRB index and the short-term methods** use the newsletter's published state: there is no free CRB
  feed, and the universes behind the short-term methods are proprietary.
- **Inferred (I) and guessed (U) parameters** are configurable: the Nasdaq and DAX buy windows, the oil
  buy rule, and the dollar sell rule.
- **The computed yield curve is about 0.1 above the published values.** The newsletter's exact series
  differ. The rule only uses the sign, which agrees in all 23 issues checked.
- **Name matching.** The 700-stock list has no ISINs, so names are matched fuzzily; approximate matches
  are flagged.
- **The newsletter's model-portfolio quota** (75 → 100 → 50% in 2026) is discretionary and not
  reproduced. The reports show it for context.
- **The AI analyst has only been exercised with a fake client in tests.** Check its first real
  reports critically, especially its confidence levels.
- **No data files are committed.** Newsletter PDFs, the database, reports, your portfolio and
  `config.toml` stay in git-ignored paths.
