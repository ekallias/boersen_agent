# How to download 5-year price history for a fund by ISIN

Börse Frankfurt's free **Kurshistorie** page gives five years of daily prices for any fund listed there,
with no account needed. You set a date range, show 100 rows per page and copy every page. Example from
the reference run: LU0288759672 (BS Best Strategies UL Fonds – Trend & Value, WKN A0MLQE) gave 1,266
trading days across 13 pages.

## Sources

| Source | 5-year daily data | Account needed | Notes |
|---|---|---|---|
| Börse Frankfurt | Yes, as a table | No | Recommended; open, close, high, low per day |
| onvista | Chart only | Yes (free) | 5Y and max ranges locked for guests |
| finanzen.net | Partly | No | Historical table by date range; useful cross-check |

## Step by step (manual, about 10 minutes)

1. Go to boerse-frankfurt.de (it now redirects to live.deutsche-boerse.com). Type the ISIN into the
   search box at the top and open the fund.
2. On the cookie banner, click **Ablehnen** (decline). The banner otherwise covers the date fields.
3. Click the **Kurshistorie** tab, then the sub-tab **Historische Kurse und Umsätze**.
   - Direct link pattern: `Kurshistorie` plus the ISIN, as shown on the fund's page.
4. Under **Nach Datum auflisten**, click the **von** (from) field, select its contents and type the
   start date as DD/MM/YYYY, e.g. 09/12/2021. Press Enter to close the date picker.
5. Leave **bis** (to) at the latest date. Leave the three **Kurse anpassen** boxes (splits, dividends,
   subscription rights) unticked for an accumulating fund, since there is nothing to adjust.
6. Click **Historische Kurse anzeigen**.
7. Above the table, under **Anzahl Suchergebnisse**, click **100** to show 100 rows per page. The pager
   shows the page count (13 for five years in the reference run).
8. For each page: select the table from the Datum header to the last row, copy it, and paste it into a
   spreadsheet below the previous page. Click the next page number and repeat.
9. Check the result: the first row should be your start date, and the row count should be roughly 250
   per year (1,266 for five years in the reference run). Remove any duplicated header rows.

The **Schluss** (close) column is the one to chart. Dates appear as DD.MM.YY and prices use a decimal
comma (161,976).

## Shortcut: collect all pages with a browser script

Do steps 1–7 above first, so the table shows 100 rows and page 1. Then open the browser's developer
console (Cmd+Option+J on Chrome/Mac, Ctrl+Shift+J on Windows; Safari: Develop › Show JavaScript Console),
paste the script below and press Enter. It saves `prices.csv` with ISO dates and decimal-point prices.
If the pager shows a different number of pages, change `PAGES` in the first line.

```javascript
const PAGES = 13;
const rows = new Map();
const grab = () => document.querySelectorAll('table tbody tr').forEach(r => {
  const c = [...r.cells].map(x => x.textContent.trim());
  if (/\d\d\.\d\d\.\d\d/.test(c[0])) rows.set(c[0], c[2]); // date, close
});
grab();
for (let p = 2; p <= PAGES; p++) {
  const first = document.querySelector('table tbody tr')?.cells[0]?.textContent;
  [...document.querySelectorAll('button')].find(b => b.textContent.trim() === String(p))?.click();
  for (let i = 0; i < 40; i++) {
    await new Promise(r => setTimeout(r, 250));
    if (document.querySelector('table tbody tr')?.cells[0]?.textContent !== first) break;
  }
  grab();
}
const csv = 'date,close_eur\n' + [...rows].reverse().map(([d, v]) => {
  const [dd, mm, yy] = d.split('.');
  return `20${yy}-${mm}-${dd},${v.replace('.', '').replace(',', '.')}`;
}).join('\n');
const a = document.createElement('a');
a.href = URL.createObjectURL(new Blob([csv], {type: 'text/csv'}));
a.download = 'prices.csv';
a.click();
console.log(rows.size + ' rows saved');
```

The console should print about 1,266 rows for five years. If it prints 100, the page buttons were not
found; fall back to the manual copy. The script only reads what the page already shows.

## Turning the data into a chart

- **Number format:** German-locale apps read 161,976 correctly. In an English-locale app, remove the `.`
  thousands separators, then replace `,` with `.` in the price columns.
- **Dates:** DD.MM.YY parses as a date in German locale. Otherwise use a formula such as
  `=DATE(2000+RIGHT(A2;2);MID(A2;4;2);LEFT(A2;2))`.
- **Order:** the site lists newest first. Sort by date ascending before charting.
- **Lighter chart:** keep only the last trading day of each week (about 260 points for five years).

Useful figures (close in column B, rows 2–1267):

| Figure | Formula |
|---|---|
| Total return | `=B1267/B2-1` |
| Annualised return | `=(B1267/B2)^(1/5)-1` |
| High / low | `=MAX(B2:B1267)` / `=MIN(B2:B1267)` |
| Drop from peak | helper column C: `=B2/MAX(B$2:B2)-1`, then `=MIN(C2:C1267)` |

## Loading into the project database

The daily pipeline stores prices in the `prices` table under the series key `yahoo:<SYMBOL>` (for
example `yahoo:WZF2.F`), with columns `series, date, close`. Load only after the user confirms, and back
up `data/agent.db` first. The `fetch_log` table records when a series was last fetched, so leave it alone
when you only add historical rows.

## Caveats

- **Exchange price, not NAV:** Frankfurt prices are market quotes for the fund. They normally track the
  official daily price (NAV) closely but can differ slightly. For the official NAV series, ask the fund
  company or your bank's depot statements.
- **Costs are already in:** a fund's price is net of its ongoing charges, so no further cost adjustment
  is needed.
- **Distributing funds:** for a fund that pays out, tick **Dividenden** under **Kurse anpassen** to get
  a total-return series.
- **Gaps:** holidays and days without a fixing are simply missing. That is normal; do not fill them.
- **Don't automate against data feeds:** onvista and others rate-limit or block repeated direct requests.
  Use the page as a visitor would.
- **Sites change:** re-check the steps against the live page before relying on them.

## Sources

- Börse Frankfurt: fund page and Kurshistorie
- onvista: fund chart page
- finanzen.net: fund page, Historisch tab
