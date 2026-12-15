# Web API contract (v1)

Owner of this file: chunk 0. Consumers: chunk B (implements), C (pages), D (charts), E (auth).
Change rule: any change here needs the same change in `tests/test_api_contract.py` (written by chunk B).

Decisions behind it: LAN only, one owner account, English UI, desktop first, Phase 1 (read-only core) ships first.

## Conventions

- Base path `/api`. JSON, UTF-8. All endpoints are `GET` except `POST /api/login` and `POST /api/logout`, and the
  Settings forms (`POST /settings`, `POST /settings/reset`, `POST /settings/models`, `POST /settings/split`, `POST /settings/rules`, see "Settings" below; the one
  exception to read-only, #68, #99),
  the notice acknowledgement (`POST /notices/acknowledge`, see "Notices" below; #269),
  and the signed-in trade forms (`/trades/...` POST routes, see "Trades" below; the only writes to the portfolio, #69),
  and the symbol queue forms (`POST /symbols/confirm`, `POST /symbols/change`, see "Symbol queue" below; #208).
  The web app never writes to config.toml or rules; the portfolio is written only by the two trade save paths.
  The symbol queue writes only the two symbol tables, one row per save.
- Auth: session cookie `ba_session` (HttpOnly, SameSite=Lax). Every endpoint except `/healthz`,
  `/api/session` and `/api/login` answers `401 {"error":"unauthorized"}` without it.
- Dates are ISO `YYYY-MM-DD`; timestamps ISO 8601 with offset. Numbers are JSON numbers, never formatted strings;
  unknown is `null`, never `0` or `""`. Percentages are plain numbers (`4.2` = 4.2 %). Money is EUR unless a
  `currency` field says otherwise.
- Text fields (labels, rationales) are display-ready English. Codes (`action`, `state`, `key`) are stable and
  untranslated. Raw German labels from storage are passed through `i18n._()` server-side.
- Errors: `{"error": "<code>", "message": "<text>"}` with `400 bad_request`, `401 unauthorized`, `404 not_found`,
  `429 too_many_attempts`, `500 internal`. No stack traces, no file paths.
- Never returned: API keys, SMTP settings, env file contents, the password hash, anything from `config.toml`
  other than the fields named here.
- `run_date` is the run's date (`analyses.run_date`); `scope` is `daily` or `issue`. An issue run is addressed by
  its `issue_key` (`2026-22`) in URLs and carries `run_date` in the body.
- Unknown query parameters are ignored. No pagination in v1; list endpoints take `limit` (default 50, max 500).

## Shared types

```
Action      "SELL"|"REDUCE"|"WATCH"|"REVIEW"|"HOLD"|"ADD"|"BUY"          (analyst.ACTIONS)
Stance      "risk_on"|"neutral"|"cautious"|"risk_off"
State       1 | -1 | null                                              (positive / negative / unknown)

Series {                      // one weekly price chart; stored in chart_inputs
  dates:   string[] | null    // weekly close dates; null for runs stored before dates were kept
  closes:  number[]
  stops:   number[]           // same length as closes; rolling 9-month stop
  today:   number | null      // live price at run time, drawn after the last close
  averages: { ma10: (number | null)[], ma39: (number | null)[] } | null
                              // 10-week and 39-week moving averages as stored with the run (issue #67): each the
                              // same length as closes; null points are gaps (not enough history yet, never 0).
                              // null when the run stored no averages. Not recalculated by the server or the browser.
}

Call {                        // one security judgement
  key: string                 // holding: "CH0000000017" (its bare ISIN), or its symbol when it has none;
                              // cash: "CASH:EUR"; newsletter name without a holding: "name:beispiel"
  name: string
  isin: string | null
  symbol: string | null
  action: Action              // the shared rule (below): the AI call of the run, else the rules value
  confidence: number          // 0-100, from the same source as action
  source: "ai"|"rules"|null   // "rules" when that run has no AI call for the security; null when neither exists
  rationale: string
  rule_action: Action | null  // what the rule engine said
  rule_agreement: "agrees"|"adds_nuance"|"overrides"|null
  override_reason: string
  series: Series | null       // null when no market symbol (e.g. Sasol, Equinor)
  caption: string             // "Price 61.50 · stop 55.20", or "Price 61.50 · low broken at 55.20" when broken (#173); or ""
  dist_to_stop_pct: number | null
  stop_broken: boolean        // #173: see "Broken 9-month low"
  breach_weeks_ago: number | null   // #197: as for the overview attention rows; null when not broken
}

RegimeRow {
  key: string
  label: string
  now: State
  newsletter: State
  source: "computed"|"newsletter"|"missing"   // display text in `source_label`
  source_label: string
  marker: "V"|"I"|"U"
  detail: string
  diverges: boolean           // computed state differs from the printed one
}

Analysis {
  headline: string
  summary: string
  market_view: { stance: Stance, confidence: number, reasoning: string }
  risks: string[]
  questions_for_user: string[]
  notes_for_next_run: string
  market_news: { headline: string, why_it_matters: string, watch_for: string }[]
  newsletter_summary: string[]               // issue runs, else []
  company_profiles: { key: string, profile: string }[]   // issue runs, else []
}

ReportFile { kind: "pdf"|"html"|"md", name: string, url: string, bytes: number }   // url = /api/reports/<name>
```

## Phase 1: read-only core

### `GET /healthz` (no auth)
`{"ok": true, "db": true, "version": "<package version>"}`. `db` is false if `agent.db` cannot be opened.

### `GET /api/session` (no auth)
`{"authenticated": boolean}`

### `POST /api/login`
Request `{"password": string}`. `200 {"ok": true}` and sets the cookie; `401 unauthorized` on a wrong password;
`429 too_many_attempts` after 5 failures in 10 minutes from one address. Compare with a constant-time check.

### `POST /api/logout`
`204`, ends that session on the server (so a copy of its cookie is refused afterwards, also across restarts, while
other signed-in sessions stay valid), and clears the cookie.

## Settings (#68, #99, #170): the one write besides sign-in

A signed-in HTML page at `/settings` (not under `/api`) changes four settings, the AI model of each run type, the
target split and nine buy and sell rules. The Settings page stays the only write besides sign-in. They
are saved to `web-settings.toml` in the data folder, which overrides the same settings in `config.toml`. `config.toml`
is never written. Only these keys are read or written, and nothing else from the file or the config is shown or returned:

| Key | Values |
|---|---|
| `report.language` | `en` or `de` |
| `brief.market_items` | 1 to 6 items, each with `label`, `symbol` and `kind` (`index`, `usd`, `fx`, `yield`) |
| `email.daily_format` | `pdf` or `html`; no longer shown or changed in the web view and without effect (the daily brief is always HTML). A stored value still loads, and a save drops it. |
| `report.conclusion_page` | a whole page number from 1, or `off` |
| `ai.model_daily` | the model of the daily brief: one name from the drop-down list (see below) |
| `ai.model_issue` | the model of the weekly report: one name from the drop-down list (see below) |
| `strategy.targets` | the target split in percent, stored as the table `[strategy.targets]` with exactly `high_risk`, `stocks`, `safe`: each a number of 0 or more, adding up to 100 (tolerance 0.01, as in `config.toml`) |
| `rules.nine_month_weeks` | stop: weeks of the low (9-month rule): whole number 4 to 104 |
| `rules.rs_months` | relative strength: months of the median: whole number 1 to 36 |
| `rules.rs_top_n` | buy only from the strongest N (RS rank): whole number 1 to 1000 |
| `rules.candidate_top_n` | new ideas: top RS stocks to look at: whole number 1 to 200 |
| `rules.max_new_candidates` | new ideas: at most: whole number 1 to 50 |
| `rules.kuv_normal_max` | price/sales (KUV) up to: number above 0, up to 50 |
| `rules.kbv_fair_max` | price/book (KBV) up to (financials): number above 0, up to 50 |
| `rules.near_stop_pct` | warn when within this % of the stop: number above 0, up to 50 |
| `rules.no_new_high_weeks` | review after weeks without a new high: whole number 1 to 260 |

File layout (same section names as `config.toml`): `[report]`, `[brief]`, `[email]`, `[ai]`, `[strategy.targets]` and
`[rules]`. The market-level signal rules, `stale_newsletter_days`, `strategy.diversified_weight`,
`strategy.high_risk_isins`, `fund_allocations` and `[market]` stay in `config.toml`: a file that holds any other key
in `[strategy]` or `[rules]` (also a rule that `config.toml` allows), an unknown target name, a split that does not
add up to 100, or a rule out of range or of the wrong type (a boolean, text) fails to load with a message that names
`web-settings.toml` and the key. Without `[strategy]` and `[rules]` the file loads as before.

The file may hold no other `[ai]` key. Any other key (for example `base_url`) makes loading fail with a message that
names the key, never its value. A stored model must be non-empty text without control characters, at most 100
characters; it need not be in the list (a model that a later `config.toml` no longer names stays in use until reset).

- `GET /settings`: signed in, `200` page. Each setting shows its effective value, whether it comes from
  `config.toml` or was changed in the web view, and the `config.toml` value for Reset. Signed out: `303` to `/login`.
- `POST /settings`: form fields `csrf`, `language`, `conclusion_page`, `label_1`..`label_6`,
  `symbol_1`..`symbol_6`, `kind_1`..`kind_6` (blank rows are dropped). Signed out: `303` to `/login`, nothing
  written. A missing or wrong `csrf` token (per session, HMAC of the session cookie): `400`, nothing written. Any
  invalid value: `400`, the page names each field, nothing is written and the entries stay on the page. Valid:
  the file is replaced in one step (temporary file, then rename), `303` to `/settings?notice=saved`.
- `POST /settings/models`: form fields `csrf`, `model_daily` and `model_issue`, each one name from its drop-down.
  Signed out: `303` to `/login`, nothing written. A missing or wrong `csrf` token: `400`, nothing written. A value that
  is not in the list (the drop-down offers the models named in `config.toml` (`model`, `model_daily`, `model_issue`),
  those in `config.example.toml`, and the one in effect now, without duplicates): `400`, the page names the field,
  nothing is written. A value equal to the `config.toml` value stores nothing. Valid: the file is replaced in one step,
  other keys in it are kept, `303` to `/settings?notice=models_saved`. The server never switches a model itself.
- `POST /settings/split`: form fields `csrf`, `target_high_risk`, `target_stocks`, `target_safe` (a decimal comma is
  accepted). A missing, empty or non-numeric field, a negative number or a sum that is not 100 (tolerance 0.01):
  `400`, the page names the field, nothing is written and the entries stay. Valid: the split is stored (not when it
  equals the `config.toml` split), other keys are kept, `cfg.strategy_targets` has the new values at once,
  `303` to `/settings?notice=split_saved`.
- `POST /settings/rules`: form fields `csrf` and one field per rule, named by the rule (`nine_month_weeks`,
  `rs_months`, `rs_top_n`, `candidate_top_n`, `max_new_candidates`, `kuv_normal_max`, `kbv_fair_max`, `near_stop_pct`,
  `no_new_high_weeks`). Any empty, non-numeric or out-of-range field: `400`, the page names the field and the reason,
  nothing is written (not even the valid fields) and the entries stay. Valid: each rule that differs from `config.toml`
  is stored, one that equals it is not, other keys are kept, `cfg.rules` has the new values at once, `303` to
  `/settings?notice=rules_saved`.
- `POST /settings/reset`: form fields `csrf` and `setting` (one of the keys in the table, so `strategy.targets` or
  `rules.<key>`). Removes that key from the file
  (the file is removed when no key is left), `303` to `/settings?notice=reset`. Saving or resetting one setting keeps
  the others, including a stored model that `config.toml` no longer names.
- The model drop-downs show the effective model, its source (`config.toml` or web view), the `config.toml` value
  (`[ai] model` when a run type has no entry of its own) and Reset. The page notes that a model change affects AI cost
  and the analysis text, and that it has no effect when AI is off (`[ai] enabled = false`) or in hand-off mode.
- The split and the rules change which stocks are suggested to buy or sell and the strategy rows of the brief and
  reports, from the next daily or weekly run; stored suggestions and reports do not change. The one exception: the
  stock page calculates the relative strength when it is opened, so `rules.rs_months` changes that number at once, and
  the page says so. Places that show a near-stop warning or a stop line use the effective `near_stop_pct` and
  `nine_month_weeks`.
- The values apply from the next daily or weekly run, and the page says so. Reports already made do not change.
  Saving or resetting starts no run, makes no AI call and reads no market data. A model that fails during a run gives
  the report without AI analysis, with the reason, as before; `server_fallbacks` is unchanged.
- No API key, server address or other `[ai]` value is shown, returned, stored in the web view or logged.
- The file is read at start-up and by each run. A file that does not check out makes loading fail with a message
  naming the file and the key (`web-settings.toml`, `report.language`, ...).
- The web view follows the report language (`report.language`): its pages, Settings page, charts and number and date
  formats are in German when it is `de`, and in English otherwise. The language is read on each request, so a saved
  change applies without a restart. The JSON API keys, codes and error messages stay in English whatever the language.

## Notices (#267, #268, #269): pop-ups until acknowledged

Every signed-in HTML page shows the current notices (failed run, stale data, and the four stop states of held
securities; see `web/notices.py`) as one region named "Notices" ("Hinweise" in German), at most eight at a time, each with
its own "Got it" button, and a line "N more notices" for the rest. A page with no notice has no region. The sign-in
page has none. The inline failed-run and stale-data notices stay as they are.

This is a page form, not part of the JSON API; it has no `/api` route.

- The one write: the acknowledged ids are kept in the file `acknowledged-notices.json` in the data folder (never in
  `agent.db`), shared by all of the owner's browsers and sessions, and they survive a restart. A stop notice is
  acknowledged for the rest of its ISO week; the next week's notice has a new id and is shown.
- `POST /notices/acknowledge`: form fields `id` (a current notice), `csrf` (the session's token, as in Settings) and
  `next` (a path on this site: one leading `/`, not `//`, no backslash or scheme; anything else is read as `/`).
  Acknowledges that one notice only and answers `303` to `next`. A wrong or missing `csrf` gives `400` and the
  Settings form's message, and acknowledges nothing. Signed out: `303` to `/login`, nothing acknowledged. An id that is
  not a current notice is ignored. When the file cannot be written: `500`, the page with the message "Could not
  save this. Try again." and the notice still listed; no path or error text is shown.
- With JavaScript (`static/notices.js`, written into the page) the form is sent with the header `X-Notice-Fetch: 1`:
  the answer is `200` with the new region as HTML (so a notice beyond the limit can appear), `400` or `500` without
  text, and the script removes only that notice, or shows the same short message in place.

## Trades (#69): the only writes to the portfolio

Signed-in pages to record a buy or sale, and to correct a recorded buy. Every save is a second step: the entry is
checked and shown for review, and only the review's Save writes, once.

- `GET /trades`: recorded buys, newest first, each with an Edit link. Sales, imported opening positions and cash
  rows have no link. Signed out: `303` to `/login`.
- `GET /trades/record`: form for Buy or Sale; a sale picks a holding from the transactions; a buy picks a holding
  or a new security. Fields: quantity, price, currency, fee (default 0), date (default today).
- `POST /trades/record/review`: form fields `csrf` and the entry fields. A rule that fails: `400`, the reasons
  are listed and nothing is written. Numbers (quantity, price, fee): a
  decimal comma or point is decimal; a dot is a thousands separator only in groups of three with a decimal comma or
  a second dot. One separator and exactly three digits (`1,000`, `1.234`, `12.345`) is refused as ambiguous, with both
  readings named; `1,234.56` and `1,234,567` are refused.
  Valid: `200` review page with the lines (security, quantity, price, fee,
  total, currency, date) and the holding before and after (quantity, average price, cash). It holds a single-use
  token for 15 minutes; it is kept in memory and is lost on restart.
- `POST /trades/record/save`: form fields `csrf` and `token`. Writes one trade through `portfolio.record_trade`
  in one write batch, then `303` to `/trades?notice=recorded`. A second save with the same token writes nothing and
  goes to `/trades?notice=already`. A token from a correction review is refused with `400` ("This review is for a
  correction of a recorded buy, so nothing was saved here"); nothing is written and the token stays usable for the
  correction's own `POST /trades/edit/{id}/save`.
- `GET /trades/edit/{id}`: form with the stored values of a recorded buy (ISIN, symbol, name, quantity, price,
  currency, fee, date) and a `version` field that fingerprints the row. Any other row: `303` to
  `/trades?notice=not_editable`.
- `POST /trades/edit/{id}/review` and `POST /trades/edit/{id}/save`: as for recording, with `version`. A row that
  changed or was removed after the form opened: `400`, nothing saved. The review shows the old and new values.
- Rules (refused with the reason, nothing written): quantity finite and above 0; price and fee finite and not
  negative; date valid and not in the future; a sale no larger than the holding on its date and on every later
  date; currency equal to the other trades of the same security; ISIN in the usual format (stored upper case);
  no cash rows. Name is required for a new security; an ISIN or a symbol is required.
- Price symbol: a new security with an ISIN and a symbol sets its price symbol, as the command line does. A
  security already held keeps its stored price symbol. An edit that changes ISIN or symbol (both given) sets the
  price symbol the same way; otherwise the mapping is untouched.
- Missing database: `400`, nothing is created. Locked database: `409` with a message, nothing saved, and the
  review stays so Save can be tried again.
- Only the two save paths open `agent.db` for writing (`Store.open_existing`: never creates it, waits up to 2 s
  for a lock). Every other page still opens it read-only.
- Recorded splits (#168, `portfolio split`, command line only): `GET /trades` lists them (date, security, ratio)
  and shows the holdings adjusted from each split date on. A recorded buy before a split keeps its stored
  quantity and price and shows a note; its edit form says so. Review pages check sales against the adjusted
  holding on their date. No web route records, removes or dismisses a split.
- A suspected unrecorded split (#168) appears only as the price-data flag's reason (read-only, from the
  findings stored by the daily run). It changes no holding and no trade.
- Holdings, average prices, cash and realized gains are recalculated from the trades. Snapshots and past reports
  are not recalculated; the page says so. Deleting trades, editing sales or opening positions, cash deposits and
  withdrawals, and CSV import are not part of this.

### `GET /api/overview`
```
{
  as_of: string                     // latest daily run's time (latest_run.run_at), else its date (#177);
                                    // the issue's ingest time when there is no daily run
  latest_run: { run_date, run_at: string | null, rules_only: boolean } | null
          // Added for #177. The latest daily run: the newest date among stored daily suggestions and daily analyses.
          // run_at: the analysis time when it has one, else the start of the newest successful recorded run of
          // that date, else null (the date alone). rules_only: true when no daily analysis has run_date
          // (the run had no AI).
          // null when there is no daily run.
  daily:  { run_date, headline, summary, market_view: {stance, confidence, reasoning} } | null
          // The newest AI analysis, which may be older than latest_run on a rules-only day (run_date says which day).
  issue:  { issue_key, issue_date, run_date, headline } | null
          // headline: the issue's own analysis text. null when the issue has no analysis of its own on a shared date
          // (another issue on the same date has suggestions too, #93, #179). The overview page then shows the issue and
          // its link with no headline.
  total_eur: number | null          // null when the latest snapshot has a row with no EUR value (see positions)
  value_history: { date, total_eur: number | null }[]   // snapshots, oldest first; null for a snapshot with such a row
  regime: { key, label, now: State, newsletter: State, diverges: boolean }[]
  attention: { key, name, action: Action, confidence, source: "ai"|"rules", caption,
               price: number | null, stop: number | null, dist_to_stop_pct: number | null,
               stop_broken: boolean, breach_weeks_ago: number | null }[]
                                    // breach_weeks_ago (#197): how many completed weeks ago the 9-month low was broken
                                    // (0 = the last completed week); null when stop_broken is false or the stored run has none.
                                    // latest daily run (latest_run.run_date), rows with SELL, REDUCE, REVIEW, BUY.
                                    // The AI call comes only from that run's own analysis; with none (rules-only
                                    // day) the rules value of that run is shown (source "rules"), never an older
                                    // day's call (#177).
                                    // action and confidence follow the
                                    // shared rule below (the same numbers as the Positions page and the security card).
                                    // price, stop and dist_to_stop_pct are the live numbers of that run (null when unknown)
                                    // stop_broken (#173): true when a weekly close broke the 9-month low. Then stop is the
                                    // broken low (breach_level) and dist_to_stop_pct is (price - stop) / stop * 100, the
                                    // distance from the broken low. Otherwise the stored values. See "Broken 9-month low".
  questions_for_user: string[]      // the newest AI analysis's questions (the daily brief, as in daily), [] with none

  // Added for the overview page (#75); existing keys above are unchanged.
  incomplete: boolean               // the latest snapshot has no complete total (total_eur is null, not zero)
  previous_total: { date, total_eur: number | null } | null   // the snapshot before the latest
  change: { since: date, amount_eur: number, pct: number | null } | null
                                    // latest total minus previous total, in value (buys, sells and cash moves
                                    // included, so not a return). null when either total is unknown
  needs_action: { count: number, by_action: { SELL, REDUCE, REVIEW, BUY: number } }
                                    // count = attention rows; by_action has all four keys, zero when none
  regime_summary: { positive: number, total: number, differing: number }
                                    // positive: components with now = +1; total: rows; differing: rows with diverges
  value_history_summary: {
    first_date: date, last_date: date  // first and last stored snapshot
    known: number                      // snapshots with a known total
    low: { date, total_eur } | null    // lowest known total
    change: { from: date, to: date, amount_eur: number, pct: number | null } | null
                                       // first to last known total; null with fewer than two known totals
  } | null                             // null without snapshots

  // Added for "Since the last brief" (#204); existing keys above are unchanged.
  changes: Change[]                 // what changed against the earlier daily run, held securities only; [] when nothing did
  changes_since: date | null        // the earlier daily run it was compared with; null without one (or without suggestions in it)

  // Added for the performance block (#206); existing keys above are unchanged.
  performance: {
    start_date: date                // the first snapshot with a known total: index 100 for both lines
    benchmark_label: string         // "S&P 500" (the symbol is cfg.symbols["sp500"], stored price series "<provider>:<symbol>")
    points: { date, portfolio: number | null, benchmark: number | null }[]
                                    // one per known snapshot, oldest first, 2 decimals, both indexed to 100 on start_date.
                                    // portfolio is the time-weighted index (deposits and withdrawals do not count);
                                    // benchmark is close / start close * 100, null when no stored close is within 4 days
                                    // on or before the date (a null breaks the line, nothing is interpolated). Without a
                                    // benchmark value on start_date every benchmark value is null.
    portfolio_return_pct: number    // last portfolio point - 100, one decimal
    benchmark_return_pct: number | null   // last benchmark point - 100, one decimal; null without a benchmark line
    difference_pp: number | null    // portfolio_return_pct - benchmark_return_pct, in points, one decimal; null without a benchmark line
    note: null | { kind: "missing_rate", currency: string, date: date }   // a flow in that currency has no stored EUR rate
                                    //   (EUR{cur}=X) on or before its date; the line ends before the interval it falls in
         | { kind: "no_base", date: date }                              // the portfolio value on date is zero; the line ends there
  } | null                          // null with fewer than two snapshots of a known total (and with no snapshots)
}
Change = { kind: "sell_new" | "sell_cleared" | "action" | "confidence" | "safety" | "value",
           key: string, name: string,
           from?: string | number, to?: string | number,   // sell_new, sell_cleared, action: actions; safety: states 1, 0, -1
           confidence_from?: number, confidence_to?: number,   // confidence: the same action, 10 points or more
           delta_eur?: number }                                // value: change in EUR between the two latest snapshots
```
`changes` is ordered sell_new, sell_cleared, action, confidence, safety, value (by name inside a kind; value by
absolute change) and holds at most 8 items (the Overview page's lines). The action and confidence are the shown
ones (the AI call of that run, else the rules value, see below). A security that is new or gone between the two
runs is not a change; a regime row with an unknown state on either side is not a flip; at most three value items,
only for positions with a known EUR value in both snapshots. Nothing is stored: the items are computed on request.
`performance` is computed on request from stored snapshots, transactions and stored closes (read-only; nothing is
fetched or stored). Interval return: `(V1 - F) / V0 - 1` between two known snapshots, F the net outside flow in EUR
dated after the earlier snapshot up to and including the later one (cash rows by their signed quantity; a buy or sell
in a currency with no earlier cash row in it counts as a deposit or withdrawal; stored rate of the flow's date, else
the nearest earlier one). The index is the running product of the interval returns times 100.
Empty database: all objects `null`, all arrays `[]`; still `200`. `incomplete` is `false`, `needs_action`
has `count` 0 and four zero counts, `regime_summary` has zeros, `value_history_summary` is `null`, `changes` is `[]` and `changes_since` is `null`.

### `GET /api/runs?scope=daily|issue&limit=`
Newest first. Without `scope`, both. The order is by `run_date`, then by time; `limit` cuts the list after sorting (#101).
An issue sorts by the time of its own stored analysis. An issue on a shared date with no analysis of its own sorts by the
newest analysis time of that date, which is not returned for it. Equal times go by issue date, then issue key, newest
first.
```
{ runs: { scope, run_date, issue_key: string | null, model: string | null, created_at: string | null,
          headline: string, has_chart_inputs: boolean, files: ReportFile[] }[] }
```
Shared date (#93, #179): an issue whose run date has two or more issue scopes shows its own `headline`, `model` and
`created_at`, and an issue with no analysis of its own is still listed, with its `files`, but with `headline: ""`,
`model: null` and `created_at: null`. The list keeps such an issue whenever its date has any issue analysis, also with a
small `limit`; `limit` only cuts it by its sort place. The same shared-date rule is used by the issue page (#87).

### `GET /api/daily/{run_date}`
`404 not_found` if no daily run for that date.
```
{
  run_date, created_at, model
  analysis: Analysis
  calls: Call[]                     // the brief's action cards, in report order
  regime: RegimeRow[]
  files: ReportFile[]
}
```

### `GET /api/issues/{issue_key}`
`404 not_found` if unknown.
```
{
  issue_key, issue_date, run_date: string | null, created_at: string | null, model: string | null
  analysis: Analysis | null         // null if the issue was ingested but no analysis was run, or when rules_only
  rules_only: boolean               // true when the issue has no analysis of its own and another issue scope with
                                    // suggestions is on the same date (issue #87, #179)
  position_calls: Call[]
  newsletter_picks: (Call & { verdict: "confirmed"|"questionable"|"contradicted",
                              newsletter_rec: "BUY"|"HOLD"|"SELL"|null })[]
  // newsletter_rec: the newsletter's own recommendation (stored K/H/V, as the report maps it); null if none is stored.
  // Call.action is the AI's call, which can differ from newsletter_rec.
  new_ideas: Call[]
  regime: RegimeRow[]
  charts: {                         // the weekly report's charts of this issue (issue #66); stored values, unchanged
    gesamt: { date: string, score: [number, number] | null }[]   // positive:negative votes per issue; [] if none
    zins: { date: string, published: number | null, computed: number | null }[]   // [] if none
    scatter: { universe: StockRow[], highlights: { [group: string]: StockRow[] }, top_n: number, kuv_max: number } | null
  }                                 // StockRow: { name, list, list_rank, rs, ht, kuv, kbv } as stored; null if none
  files: ReportFile[]
}
```
`charts` is only the stored chart input of this issue (its own scope, so two issues on one date keep their own). Nothing
is recalculated. A chart below the report's threshold (two issues with a value; twenty stocks) is left out of the page,
not of the payload. Older issues have no chart data until the owner runs the `rebuild-charts` command.
Shared date (`rules_only: true`, issue #87, #179): when another issue scope with suggestions exists on `run_date` and this
issue has no analysis of its own, it shows no text from any stored analysis. `analysis`, `model` and `created_at` are
null; `run_date` is still set. An issue with its own analysis shows that text, model and time (`rules_only: false`).
The three tables list the securities of this issue's own stored suggestions, each with `source: "rules"` and the
rules action and confidence of that run (the same values as its History row on the security page):
- `position_calls`: securities held in the portfolio;
- `newsletter_picks`: not held, with a newsletter recommendation (`newsletter_rec` stays set; `verdict` is null);
- `new_ideas`: not held, without a newsletter recommendation (every stored candidate of the run).
`rationale` and `override_reason` are "" and `rule_agreement` is null. Charts (`series`) and `files` are unchanged.
The page says "AI analysis not shown: another newsletter issue was analysed on the same day"; it never says that no
analysis was run. With one issue scope on the date, the payload and page are unchanged (`rules_only: false`): an
analysis stored by an older version under the date's single row is used then, as before.

### `GET /api/archive?limit=`
Every report on disk, grouped by run, newest first across both kinds (#180). A daily brief is dated by the date
in its file name (`run_date`). A newsletter report is dated by the printed date of its issue in the database
(`issues.issue_date`, shown by its `issue_key`); when the database has no such issue, by the newest change time
of its files. On the same date the newsletter report comes first, then the higher issue key. Re-running a
newsletter report does not move it. `limit` cuts the list after the sort; one report with its PDF, HTML and
Markdown files is one item. The Archive page shows every report with no limit, in the same order.
A daily item (`scope: "daily"`) also has `page` (#224): `true` when a daily analysis is stored for its `run_date`
(so `/daily/{run_date}` exists), `false` for a rules-only day, which has files but no analysis. The Archive page links
only days with `page: true`; a rules-only day is plain text with a muted note, and its file buttons stay.
Newsletter items have no `page` field. The check is one read-only `SELECT` on the analyses table.
```
{ items: { scope, run_date, issue_key: string | null, title: string, files: ReportFile[], page?: boolean }[] }
```

### `GET /api/reports/{name}`
Streams the file. `name` must match
`^\d{4}-\d{2}(-\d{2})?_(daily-brief|newsletter-report)\.(pdf|html|md)$` and exist in the reports directory;
anything else is `404 not_found` (no path traversal, no listing). `Content-Type` from the extension;
PDFs `Content-Disposition: inline`.

For `.html` (#178), the response is the file with every `<link>` whose `href` is an `http(s)` address removed
(briefs written before the fonts were embedded still link Google Fonts), and the header
`Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; sandbox`.
The file on disk is not changed. PDF and Markdown responses carry no CSP header.

## Phase 3: positions and detail (shapes final at the start of Phase 3)

### `GET /api/positions?asset=stock|fund|bond|cash`
`asset` is optional and narrows the rows; any other value is 400. Weights and strategy shares always use
the whole snapshot.
```
{
  as_of, total_eur: number | null     // null when a holding has no price, or a cash balance has no EUR value
  known_total_eur: number | null     // the total that weights and shares use: total_eur, or while a row
                                     // has no EUR value, the sum of the priced rows; null when none is priced
  rows: { key, name, isin, symbol, asset: "stock"|"fund"|"bond"|"cash", quantity, price, currency,
          value_eur, weight_pct, pnl_pct, action: Action | null, confidence: number | null,
          source: "ai"|"rules"|null, stop: number | null, dist_to_stop_pct: number | null,
          stop_broken: boolean, breach_weeks_ago: number | null }[]    // stop, dist_to_stop_pct and breach_weeks_ago as for attention (#173, #197)
  calls_run_date: string | null     // the daily brief the calls come from (latest daily run); null when none
  rules_only: boolean               // #177: true when the latest daily run has no AI analysis;
                                    // the calls are then its rules values
  strategy: { actual_pct: {[bucket]: number | null}, target_pct: {[bucket]: number | null} }
  notes: string[]
  counts: { all: number, stock: number, fund: number, bond: number, cash: number }  // whole portfolio, unfiltered (#76)
  summary: {                        // whole portfolio, unfiltered (#76); the Positions page figures
    positions: number,
    largest_weight: { key, name, weight_pct } | null,       // heaviest priced row; null when none is priced
    nearest_stop: { key, name, dist_to_stop_pct } | null,   // smallest distance to a stop; null when none has one.
                                                            // Rows with a broken low (stop_broken) are not counted (#173)
    stops_all_broken: boolean,        // true when no row has a distance to a stop but at least one row is broken (#173)
    calls_open: { SELL: number, REDUCE: number, REVIEW: number, BUY: number }  // rows with that action
  }
  concentration: {                  // #209: whole portfolio, unfiltered; null when the check is off ([rules] max_position_weight_pct = 0)
    limit_pct: number,              // the configured share (default 25)
    items: {                        // holdings above the limit, largest first; [] when none is above
      key, name, value_eur, weight_pct, limit_pct,
      lookthrough: { stocks_eur, stocks_pct, safe_eur, safe_pct, other_eur, other_pct } | { unknown: true } | null
    }[]                             // lookthrough: a fund with a split (safe = bonds and cash); a fund without a split
                                    // is { unknown: true }; stocks and bonds are null. Cash is never listed.
  }
}
```
`counts` and `summary` do not change with `asset`; `rows` does. `concentration` does not change with `asset` either.
Strategy buckets are the config buckets (`high_risk`, `stocks`, `diversified`, `safe`, `unclassified`),
not asset classes: targets come from `[strategy.targets]`, and actual shares sum each row's exposure.
`target_pct` is `null` for a bucket with no configured target (the page shows "–"); a target of exactly 0 is `0`.
While a holding has no price, or a cash balance has no EUR value (e.g. foreign cash without an exchange rate),
weights and actual shares use `known_total_eur` (the priced rows), and `notes` starts with an
"Incomplete: no price for …" note naming them. Shares are `null` when nothing is priced.
`stocks` also includes `diversified` × `diversified_weight` (the funds' stock share, as in the daily brief and the
weekly report); `diversified` itself is the full share, so the actual shares can add up to more than 100 %.

### Shared rule: action and confidence of a security in one run (issue #71)
Overview attention, positions, the security card and its history, and the daily page take the action and
confidence of a security in a run the same way: the AI call of that run when there is one (`source: "ai"`), else
the rules value of that run (`source: "rules"`). The rules value is the one the rule engine stored for that run;
it is never mixed with an AI value. Changing which securities are listed is not part of this rule.
"rules only" (the `label` of a history row, and the security card's note) is shown on the security page only.

Issue runs: each issue run stores its analysis under its own scope, `issue:<key>`, so two issues on one date keep their
own analyses (#179). The security card, the security History and the issue page (`GET /api/issues/{key}`) take the AI
call of an issue only from its own analysis. An issue with no analysis of its own takes an AI call only when it is the
only issue scope with suggestions on that date, from the single per-date analysis (scope `issue`) that older versions
wrote. Otherwise, on a shared date, it shows its rules value (`source: "rules"`, label "rules only"), so no issue page,
security card or History shows another issue's AI call (#87). The rules of a shared-date issue are described under
`GET /api/issues/{key}`. The rule is applied the same way in every view.

Upgrade (#179): the first writing open of the database copies each old per-date analysis (scope `issue`) to the own row
of its issue, but only on a date with exactly one issue that has suggestions. Nothing old is changed or deleted, a
second opening changes nothing, and an own row is never overwritten. The read-only view never copies; it reads the old
row the same way as above. The API fields are unchanged.

### `GET /api/securities/{key}`
404 when the key has never had a call. `run` is the run the call comes from.
`call.stop` (#76, additive) is only on this endpoint: the stop price from the live data, or null. `call.dist_to_stop_pct` was already there.
`call.stop_broken` (#173): true when the 9-month low is broken (a weekly close broke it and a live price exists). Then
`call.stop` is the broken low and `call.dist_to_stop_pct` the distance from it; every other security has false.
`{ key, run: { run_date, scope }, call: Call,
   history: { run_date, scope, action: Action, confidence: number | null, source: "ai"|"rules",
              rules_action: Action, rules_confidence: number | null, label: "" | "rules only" }[],
   rule_reasons: { text: string }[], universe: { rs, kuv, kbv, list } | null,
   stock: { key: string, name: string } | null }`
Rule reasons and universe are read from the stored suggestion detail of that run.
`stock` (#95, additive) is the same stock in the latest newsletter issue, for the page's "Newsletter data" link: the
same ISIN, else the exact name, and only one candidate. It is null when the match is not certain or the stock is not in
that issue. Its `key` is the key of `GET /api/stocks/{key}`.

### `GET /api/strategy/whatif?stocks=&bonds=&cash=`
Display only: the allocation that results from the given target percentages, against the current one.
`stocks`, `bonds` and `cash` are required numbers that add up to 100 (else 400). `nan` and infinite values
(`inf`, `-inf`, `infinity`, `1e999`) are refused with 400 `bad_request`, message "stocks, bonds and cash must be
numbers.", and are checked before the negative and total checks. Actual shares come from
the latest snapshot's asset classes; funds are shown as actual only, not as a target.
`{ as_of, target_pct: {stocks, bonds, cash}, actual_pct: {stocks, bonds, cash, funds}, delta_pct: {stocks, bonds, cash}, notes: string[] }`
If a holding has no price, the shares use the priced holdings only and `notes` starts with an
"Incomplete: no price for …" note.
Never stores the inputs.

## Stocks (#30): every stock of the latest issue

Newsletter data (Dispo list and RS lists of the latest ingested issue), read-only, plus the calculated relative
strength of the detail (`calculated_rs`, #161). A Dispo stock is joined to
an RS row only when its full name matches exactly one Dispo row and exactly one RS row (case and extra spaces
ignored). Stocks without a Dispo row are RS-only entries.

`isin` of an RS-only stock (#159): the ISIN of the one `symbols` row whose name matches the stock's full name exactly
(case and extra spaces ignored, nothing else; name_symbols is not used). It is `null` when no symbols row or two or
more rows have that name. A Dispo stock's `isin` is its Dispo ISIN, and a Dispo row always wins. The found ISIN is
for showing and searching the stock and for the links to its stored call and security page (where a Dispo entry
with the same ISIN wins). It does not change the stock's `key`, and the price series (chart, price warning,
`calculated_rs`) never use it.

### `GET /api/stocks?q=&list=`
`q` filters by part of the name or the ISIN; `list` filters by a newsletter list (a value from `list_options`).
Exception to the `limit` convention above: there is no `limit`, every matching stock is returned, sorted by name. With no ingested issue, `issue_key` and `issue_date`
are `null` and `items` is `[]`; still `200`.
```
{
  issue_key: string | null, issue_date: string | null
  q: string                         // echo of the filter, "" when none
  list: string | null               // echo of the filter
  list_options: { value: string, label: string }[]   // every list in the issue
  items: { key, name, isin: string | null, sector: string | null, lists: string[] }[]
}
```

### `GET /api/recommendations?q=&list=&source=`
Buy recommendations of the latest ingested issue (#285), read-only: stored calls and newsletter rows only, no price,
no provider call. Needs a session (`401` without one). `q` filters by part of the name or the ISIN (case ignored, as
`/api/stocks`); `list` by a newsletter list (a value from `list_options`; an unknown list gives empty lists, not an
error); `source` is `all` (default), `agent` or `screen`; any other value is `400` (`bad_request`). With no ingested
issue, `issue` and `run_date` are `null`, both lists are `[]`; still `200`.
```
{
  issue: { key: string, date: string, age_days: number } | null    // age_days: issue date to today (Berlin date)
  run_date: string | null            // date of the latest issue run's stored calls; null without one
  basis: "newsletter_only"           // what the screen list rests on: newsletter rows, no live price, no stop check
  q: string, list: string | null, source: "all" | "agent" | "screen"      // echo of the filters
  list_options: { value: string, label: string }[]     // every list in the issue, as GET /api/stocks
  counts: { agent: number, screen: number }            // items in each list after filtering
  agent: {
    key: string | null               // the stock key of GET /api/stocks/{key}; null when the stock is not in the issue's stock view
    call_key: string                 // the stored call's key, for /securities/{call_key}
    name, isin: string | null, sector: string | null, lists: string[]
    action: "BUY" | "ADD", confidence: number, held: boolean   // held: the call's stored in_portfolio
    newsletter_rec: "K" | null
    rs: number | null, global_rank: number | null, ht: string | null, kuv: number | null, kbv: number | null
    stop: number | null              // the live 9-month stop if stored, else the Dispo stop, else null
    price: number | null, dist_to_stop_pct: number | null   // as stored with the call (detail.live); null when missing
    verification: "confirmed" | "contradicted" | "unverified" | null
    reasons: { text: string, marker: string, pts: number }[]
  }[]
  screen: {
    key, name, isin: string | null, sector: string | null, lists: string[]
    basis: "newsletter_k" | "criteria"
    held: boolean                    // a stored call of the latest daily run with in_portfolio true (key, else name)
    rs, global_rank, ht, kuv, kbv, stop     // as in agent; stop is the Dispo stop or null
  }[]
}
```
`agent`: the BUY and ADD calls of the latest issue run (scope `issue:<key>`) only; other actions, older runs and other
issues' calls are left out. Order: `confidence` high to low, then `name` (case folded), then `call_key`.

`screen`: every stock of the issue's stock view that has no call in `agent` and either has Dispo `rec` `K`
(`basis` `newsletter_k`), or has an RS row with a value whose global RS rank (all lists together, RS descending) is
within the rule `candidate_top_n`, with `ht` `H` and `kuv` at or below `kuv_normal_max` (or, without a KUV, `kbv` at or
below `kbv_fair_max`) (`basis` `criteria`): the criteria of the pipeline's new candidates, without the
`max_new_candidates` cap. The three rules are the effective settings (Settings page included). A stock is in `agent` or
in `screen`, never both. Order: `newsletter_k` first, then `global_rank` ascending (no rank last), then name. A screen
item has no `confidence` and no `action`: it is not a call of the agent.

### `GET /recommendations?show=&sort=&sector=&page=` (the page, #284)
A signed-in HTML page (not under `/api`; no session: `303` to `/login`), read-only. It shows the rows of
`GET /api/recommendations` with no filter, so its agent and criteria counts equal that endpoint's. `show` is `all`
(default), `not-held`, `new` or `strong`; `sort` is `confidence` (default), `rs` or `name`; `sector` is a sector present
in today's list (empty: all); `page` is a whole number from 1, 25 rows a page. Any other value falls back to the default
(an unknown `sector` shows an empty list, an out-of-range `page` the last page). Unreadable data answers `200` with an
error notice, never a traceback.

### `GET /api/stocks/{key}`
`key` is the stock's `items[].key`: the ISIN for a Dispo stock, `rs-<hash>` for an RS-only stock.
`404 not_found` if the key is not in the latest issue.
```
{
  key, issue_key, issue_date, name, isin: string | null
  dispo: { list, sector, rec, rec_date, rec_price, price_in_issue, kgv, stop_9m } | null   // null for RS-only
  universe: { list, list_rank, rs, ht, kuv, kbv } | null                                    // null when no RS match
  call: { key, name } | null        // the stored call for the same stock (same ISIN, else exact name); null when none or ambiguous
  calculated_rs: { value: number | null, as_of: string | null, symbol: string | null, reason: string | null }
  // #161: the relative strength calculated from the stored closes (rules.relative_strength, rs_months rule), read-only,
  // no provider call. value: price x 100 / median of the window, not rounded (the page shows 2 decimals). as_of: date of the newest
  // stored close. symbol: the stored market symbol, null without one. reason: null when value is set, else
  // "short_history" (no symbol, no closes, or too little history) or "old_price" (newest close more than 10 days old).
  // A series that is both too old and too short gives "old_price", because the age check runs first.
  // value is null whenever reason is set. It is never in GET /api/stocks and does not change universe.rs.
}
```
Zero and missing stay apart: a missing value is `null`, a real `0` stays `0`.

## Mapping to storage

| Response part | Source |
|---|---|
| `analysis`, `model`, `created_at` | `analyses` (`data` JSON, per `run_date` and `scope`) |
| `calls`, `position_calls`, `new_ideas`, rule fields | `analyses.data` joined with `suggestions.detail` by `key` |
| `series`, `regime` | `chart_inputs` via `chart_data.load()` |
| `value_history`, `total_eur` | `snapshots` |
| issue fields | `issues` |
| `files` | the reports directory, matched by name |

## Broken 9-month low (#173)

After a weekly close breaks the 9-month (39-week) low, the stored `live.stop` is the rolling low, which includes the
breach close itself. The API does not change the stored values. For a security with `stop_breach_confirmed` true,
a `breach_level` and a live price, the API reports:

- `stop` = `breach_level` (the low that the weekly close broke)
- `dist_to_stop_pct` = (price - breach_level) / breach_level * 100 (negative below the low, positive above it intraweek)
- `stop_broken` = true

Every other security reports the stored values and `stop_broken` = false. The rule actions, reasons, confidence and the
stored `live` numbers are the same as before. The dashed rolling-stop line in charts is unchanged.

## Symbol queue (#208): page and forms, not part of the JSON API

- `GET /symbols` (signed in): lists every `symbols` and `name_symbols` row with `verified = 0`: name, ISIN or "no ISIN",
  stored symbol and source. With none, one sentence and no list. Read-only connection. The Stocks page links to it.
- `POST /symbols/confirm`: form fields `csrf`, `kind` (`isin` or `name`), `key` (the ISIN or name key), `expected` (the
  symbol the page showed). Sets `verified = 1` on that row and keeps its symbol, name, currency and source. `303` to
  `/symbols`.
- `POST /symbols/change`: as for confirm, plus `symbol`. A symbol is 1 to 20 letters, digits or `. ^ = - _` with no
  space; it is stored in upper case with `source = 'user'` and `verified = 1`, and name and currency are kept. `303` to
  `/symbols`. An invalid symbol: `400` with a short message, nothing written.
- Both POST routes save only when the row still holds `expected` and is unverified. A changed, verified or missing row:
  `409` with "This row changed. Reload the page.", nothing written. A wrong or missing `csrf`: `400`. A database that is
  missing, read-only or locked: `409` with "The database could not be written. Nothing was saved.", no path shown.
- The database is opened for writing only in these two handlers (`Store.open_existing`). A new symbol is first used by
  the next daily run; the old price series stays unchanged. No provider call is made.

## Track record (#207): `GET /api/track-record`, page `/track-record`

- Signed in only (`401` otherwise, like the other endpoints). Read-only: stored daily calls, analyses, closes and splits.
  The page `/track-record` shows the same figures in a table; it redirects to sign-in when signed out.
- Counts only daily runs. A call counts when its action differs from the previous daily action of that security in the
  same figure. BUY and ADD are right when the price is higher 28 or 84 days later, SELL and REDUCE when lower; an equal
  price is a miss. HOLD, WATCH and REVIEW are not scored. A missing start or end price, or a start older than 4 days or
  an end more than 4 days late, is `open`. A recorded split inside the window is `excluded`. Price return only, in the
  quote currency, without dividends.
- `small_sample` is `true` below 10 scored calls. `rate` is `null` with no scored call.
- Shape:

```
{
  "horizons": {
    "28": {"horizon_days": 28,
           "ai":    {"hits": int, "scored": int, "rate": float|null, "small_sample": bool, "open": int, "excluded": int},
           "rules": {same keys},
           "deviation": {"scored": int, "ai_right": int, "rules_right": int, "both_right": int,
                         "neither_right": int, "rules_no_call": int, "open": int, "excluded": int}},
    "84": {same}
  },
  "first_run": "YYYY-MM-DD" | null, "last_run": "YYYY-MM-DD" | null,
  "calls": int   // counted rule-figure calls
}
```

- The deviation buckets are exclusive: `ai_right` means only the AI was right (the rules had a scored call that was wrong),
  `rules_right` only the rules, `both_right` and `neither_right` as named, and `rules_no_call` means the rules had no scored call.
- `ai` uses the analyst's action on days with an AI analysis only; `rules` uses the rule action on those days and the
  stored action on rules-only days. `deviation` covers counted AI calls whose AI action differs from the rule action.
- No schema change and no write. Additive to the JSON API.
