"""Report language (English default, German optional).

Only what the reader sees is translated: PDF/Markdown text, chart labels, action labels, rule reasons
and signal details, dates and number formats. Internal codes (SELL, HOLD, rule keys, schema enums)
stay English so the database, guardrails and history do not depend on the language.
"""
from __future__ import annotations

import re
from datetime import date, datetime

LANG = "en"
SUPPORTED = ("en", "de")


def set_lang(code: str | None) -> None:
    global LANG
    code = (code or "en").lower()[:2]
    if code not in SUPPORTED:
        raise ValueError(f"unsupported report language {code!r} (en or de)")
    LANG = code


def is_de() -> bool:
    return LANG == "de"


# ------------------------------------------------------------------ UI strings (keyed by English)
DE = {
    # document titles and bands
    "Daily brief": "Tagesbrief",
    "Newsletter report · issue of {date}": "Newsletter-Bericht · Ausgabe vom {date}",
    "issue of {date}": "Ausgabe vom {date}",
    "no issue yet": "noch keine Ausgabe",
    "generated": "erstellt",
    "daily brief": "Tagesbrief",
    "Portfolio snapshot": "Depotüberblick",
    "Market context": "Marktkontext",
    "Action items": "Handlungsbedarf",
    "Newsletter context: {issue} ({date}); full issue analysis is in its biweekly report.":
        "Newsletter-Kontext: {issue} ({date}); die ausführliche Analyse steht im Ausgabenbericht.",
    "No newsletter ingested; market rules use live data only.":
        "Keine Newsletter-Ausgabe eingelesen; die Marktregeln nutzen nur aktuelle Daten.",
    "Gesamtsystem {score}; Sicherheitssystem {safety}; {season}.":
        "Gesamtsystem {score}; Sicherheitssystem {safety}; {season}.",
    "issue report": "Ausgabenbericht",
    "page": "Seite",
    # tiles
    "Portfolio": "Depot",
    "all positions priced": "alle Positionen bewertet",
    "incomplete": "unvollständig",
    "Equity share": "Aktienquote",
    "stocks + funds": "Aktien + Fonds",
    "Alerts": "Warnungen",
    "Actions": "Aktionen",
    "position actions": "Positionsaktionen",
    "stocks + known fund exposure": "Aktien + bekannte Fondsaufteilung",
    "sell / reduce / watch": "verkaufen / reduzieren / beobachten",
    "positive": "positiv",
    "negative": "negativ",
    "unknown": "unbekannt",
    "strict summer exit": "strikter Sommerausstieg",
    "2 of 3 warn → out": "2 von 3 warnen → raus",
    "S&P · DAX · yield curve": "S&P · DAX · Zinsstruktur",
    "Season": "Saison",
    "winter": "Winter",
    "summer": "Sommer",
    "positive (Nov–Apr)": "positiv (Nov–Apr)",
    "negative (May–Oct)": "negativ (Mai–Okt)",
    "Nov–Apr: positive": "Nov–Apr: positiv",
    "May–Oct: caution": "Mai–Okt: Vorsicht",
    "Model portfolio": "Musterdepot",
    "stocks · {cash}% cash": "Aktien · {cash}% Cash",
    "Buy": "Kaufen",
    "Sell": "Verkaufen",
    "K in the Dispo-Liste": "K in der Dispo-Liste",
    "V in the Dispo-Liste": "V in der Dispo-Liste",
    "New ideas": "Neue Ideen",
    "from the 700-stock list": "aus der 700er-Liste",
    # sections
    "Your positions": "Ihre Positionen",
    "Allocation": "Aufteilung",
    "Portfolio value": "Depotwert",
    "Distance to the 9-month stop": "Abstand zum 9-Monats-Stopp",
    "The newsletter's latest exit point is a weekly close below the 9-month low.":
        "Spätester Ausstieg laut Börsensignale: ein Wochenschluss unter dem 9-Monats-Tief.",
    "Price vs. 9-month stop (completed weekly closes)": "Kurs vs. 9-Monats-Stopp (abgeschlossene Wochenschlusskurse)",
    "Price charts: stocks labelled SELL, REDUCE, REVIEW or BUY": "Kurscharts: Aktien mit Signal VERKAUFEN, REDUZIEREN, PRÜFEN oder KAUFEN",
    "Weekly closes over the last year. The dashed line is the rolling 9-month stop (39 weeks).":
        "Wochenschlusskurse des letzten Jahres. Die gestrichelte Linie ist der laufende 9-Monats-Stopp (39 Wochen).",
    "Amber line: 10-week average. Teal line: 39-week average.":
        "Bernsteinfarben: 10-Wochen-Durchschnitt. Petrol: 39-Wochen-Durchschnitt.",
    "Amber line: 10-week average.": "Bernsteinfarben: 10-Wochen-Durchschnitt.",
    "Teal line: 39-week average.": "Petrol: 39-Wochen-Durchschnitt.",
    "What to watch today": "Was heute zu beobachten ist",
    "Börsen-Agent · Daily brief": "Börsen-Agent · Tagesbrief",
    "Börsen-Agent · Weekly report": "Börsen-Agent · Newsletter-Bericht",
    "Confidence": "Konfidenz",
    "Above stop": "Abstand über Stopp",
    "From broken low": "Zum gebrochenen Tief",
    "(broken)": "(gebrochen)",
    "↺ Back at or above {level} (provisional) · signal ends on a weekly close at or above {level}":
        "↺ Wieder ab {level} (vorläufig) · Signal endet bei Wochenschluss ab {level}",
    "low broken at": "Tief gebrochen bei",
    "✕ 9-month low {level} broken · week {w1} · signal until week {w2}":
        "✕ 9-Monats-Tief {level} gebrochen · KW {w1} · Signal bis KW {w2}",
    "Market picture": "Marktbild",
    "Rule results only": "Nur Regelergebnisse",
    "No market news in this run": "Keine Marktnachrichten in diesem Lauf",
    "Weekly closes, last 12 months · dashed line = rolling 9-month stop":
        "Wochenschlusskurse, letzte 12 Monate · gestrichelt = laufender 9-Monats-Stopp",
    "No price history available": "Keine Kurshistorie verfügbar",
    "Price history": "Kurshistorie",
    "No price history stored": "Keine Kurshistorie gespeichert",
    "Weekly closes for": "Wochenschlusskurse für",
    "Strategy target · {n} positions in total": "Strategieziel · {n} Positionen insgesamt",
    "Fund composition unavailable for: ": "Fondszusammensetzung nicht verfügbar für: ",
    "stop": "Stopp",
    "No live price": "Kein Live-Kurs",
    "top {n} of {total}": "Top {n} von {total}",
    "no newsletter yet": "noch kein Newsletter",
    "Markets today": "Märkte heute",
    "Newsletter summary": "Zusammenfassung des Newsletters",
    "Purchase recommendations in detail": "Kaufempfehlungen im Detail",
    "Profile": "Profil",
    "New ideas in detail": "Neue Ideen im Detail",
    "No price chart: no market symbol": "Kein Kursverlauf: kein Marktsymbol",
    "No profile yet": "Noch kein Profil",
    "Fit in the investment strategy": "Einordnung in die Anlagestrategie",
    "Stock share today {a} % against a target of {t} %": "Aktienanteil heute {a} % gegenüber einem Ziel von {t} %",
    "A purchase would raise the stock share further above target; the strategy argues against more stocks while it is above target.":
        "Ein Kauf würde den Aktienanteil weiter über das Ziel heben; die Strategie spricht gegen weitere Aktien, solange der Anteil über dem Ziel liegt.",
    "There is room in the stock target; a purchase fits the target allocation.":
        "Im Aktienziel ist Platz; ein Kauf passt zur Zielquote.",
    "Included in the BS Best fund (estimated from the Dispo-Liste)":
        "Im Fonds BS Best enthalten (aus der Dispo-Liste geschätzt)",
    "Not part of the BS Best fund (no Dispo recommendation)":
        "Nicht im Fonds BS Best (keine Dispo-Empfehlung)",
    "Rules: {rule} ({rc}); AI call: {ai}": "Regeln: {rule} ({rc}); KI-Urteil: {ai}",
    "Market news: what to watch": "Marktnachrichten: was zu beobachten ist",
    "Market regime": "Marktlage",
    "Market regime, re-checked with live data": "Marktlage, mit aktuellen Daten nachgeprüft",
    "Your portfolio against this issue": "Ihr Depot im Lichte dieser Ausgabe",
    "Newsletter recommendations, checked": "Empfehlungen der Ausgabe, geprüft",
    "Newsletter = the issue's buy / hold / sell, with the AI analyst's verdict (confirmed · questionable · "
    "contradicted), or the scripts' live check when there is no AI analysis.":
        "Newsletter = Kauf / Halten / Verkauf der Ausgabe, dazu das Urteil der KI (bestätigt · fraglich · "
        "widerlegt) oder ohne KI-Analyse die Live-Prüfung der Skripte.",
    "All of this issue's recommendations are in your portfolio (see above).":
        "Alle Empfehlungen dieser Ausgabe sind in Ihrem Depot (siehe oben).",
    "New ideas from the 700-stock list": "Neue Ideen aus der 700er-Liste",
    "New candidates from the 700-stock list": "Neue Kandidaten aus der 700er-Liste",
    "Top relative strength, a new 9-month high and a KUV in the normal range, not yet in the Dispo-Liste.":
        "Hohe Relative Stärke, neues 9-Monats-Hoch und KUV im Normalbereich, noch nicht in der Dispo-Liste.",
    "Changes since the previous issue": "Änderungen seit der letzten Ausgabe",
    "first ingested issue": "erste eingelesene Ausgabe",
    "Charts": "Grafiken",
    "Gesamtsystem per issue": "Gesamtsystem je Ausgabe",
    "Zinsstruktur: printed in the newsletter vs. computed": "Zinsstruktur: laut Newsletter vs. berechnet",
    "The rule only uses the sign (warning below 0); the computed series runs about 0.1 higher.":
        "Die Regel nutzt nur das Vorzeichen (Warnung unter 0); die berechnete Reihe liegt etwa 0,1 höher.",
    "Stock list: relative strength vs. KUV": "Aktienliste: Relative Stärke vs. KUV",
    "Buy candidates sit right of the top-200 line and below the KUV line.":
        "Kaufkandidaten liegen rechts der Top-200-Linie und unterhalb der KUV-Linie.",
    "Your allocation": "Ihre Aufteilung",
    "Appendix: rule details per security": "Anhang: Regeldetails je Wertpapier",
    "Data notes": "Datenhinweise",
    "Risks": "Risiken",
    "Questions for you": "Fragen an Sie",
    "No portfolio imported yet.": "Noch kein Depot importiert.",
    "No position actions flagged.": "Keine konkreten Maßnahmen für Positionen.",
    "Detailed issue analysis": "Ausführliche Ausgabenanalyse",
    "seasonal market context only": "nur saisonaler Marktkontext",
    "Fund composition unavailable: ": "Fondsaufteilung nicht verfügbar: ",
    "{count} more action(s) in the Markdown copy.": "{count} weitere Maßnahmen stehen in der Markdown-Datei.",
    "Strategy allocation (actual / target)": "Strategieaufteilung (Ist / Ziel)",
    "High risk": "Hohes Risiko",
    "Safe": "Sicherheitsanteil",
    "Unclassified": "Nicht zugeordnet",
    "target": "Ziel",
    "rule": "Regel",
    "Known equity share": "Bekannte Aktienquote",
    # tables
    "Security": "Wertpapier", "AI call": "KI", "Rules": "Regeln", "Newsletter": "Newsletter",
    "Action": "Aktion", "Why": "Warum", "Value": "Wert", "Positions": "Positionen",
    "Rationale": "Begründung", "Component": "Komponente", "Now": "Jetzt", "Issue": "Ausgabe",
    "Source": "Quelle", "Rule": "Regel", "Detail": "Detail", "Position": "Position", "Type": "Art",
    "Qty": "Stück", "Price": "Kurs", "Value €": "Wert €", "P/L": "G/V",
    "stock": "Aktie", "fund": "Fonds", "bond": "Anleihe", "cash": "Cash",
    "buy": "kaufen", "hold": "halten", "sell": "verkaufen",
    "confirmed": "bestätigt", "questionable": "fraglich", "contradicted": "widerlegt", "unverified": "ungeprüft",
    "AI {verdict}": "KI {verdict}",
    "computed": "berechnet", "newsletter": "Newsletter", "missing": "fehlt",
    "No price for: ": "Kein Kurs für: ",
    "Valued at cost: ": "Zum Einstand bewertet: ",
    "Equity share counts stocks and funds; cash and bonds are cash-like, as in the newsletter.":
        "Die Aktienquote zählt Aktien und Fonds; Cash und Anleihen gelten wie im Newsletter als Cash.",
    "Fund equity exposure uses provider allocation data; unavailable fund mix remains unclassified.":
        "Der Aktienanteil von Fonds stammt aus den Anlagedaten des Datenanbieters; unbekannte Anteile bleiben nicht zugeordnet.",
    "Fund composition unavailable; its value is excluded from known equity exposure: ":
        "Fondsaufteilung nicht verfügbar; der Wert wird aus der bekannten Aktienquote ausgeschlossen: ",
    "⚠ overrides the 9-month-low sell rule:": "⚠ weicht von der 9-Monats-Tief-Verkaufsregel ab:",
    "⚠ differs from the rule:": "⚠ weicht von der Regel ab:",
    "⚠ = live data differs from the last issue (markets moved since, or the rule is inferred: I/U).":
        "⚠ = aktuelle Daten weichen von der letzten Ausgabe ab (Märkte haben sich bewegt, oder die Regel ist erschlossen: I/U).",
    # AI box
    "AI analysis unavailable: {err}. The tables show the rule engine's results only.":
        "KI-Analyse nicht verfügbar: {err}. Die Tabellen zeigen nur die Ergebnisse der Regeln.",
    "Market view:": "Markteinschätzung:",
    "confidence": "Konfidenz",
    "risk-on": "offensiv", "neutral": "neutral", "cautious": "vorsichtig", "risk-off": "defensiv",
    "rules:": "Regeln:", "symbol": "Symbol",
    "Prices typically delayed ~15 min.": "Kurse meist ~15 Min. verzögert.",
    "Rule results come from the Börsensignale methods as implemented by the scripts; calls and confidence "
    "come from the AI analyst reading those facts. Confidence = strength of evidence, not a probability "
    "of gain. Decision support for your own account, not investment advice.":
        "Die Regelergebnisse stammen aus den Börsensignale-Methoden, wie die Skripte sie umsetzen; Empfehlungen "
        "und Konfidenz stammen von der KI, die diese Fakten liest. Konfidenz = Stärke der Belege, keine "
        "Gewinnwahrscheinlichkeit. Entscheidungshilfe für Ihr eigenes Depot, keine Anlageberatung.",
    "Diversified (funds)": "Diversifiziert (Fonds)",
    "counted at": "gezählt mit",
    "Single stocks": "Einzelaktien",
    "Diversified funds / ETFs (stock share)": "Diversifizierte Fonds / ETFs (Aktienanteil)",
    "Stock quota (risk-weighted)": "Aktienquote (risikogewichtet)",
    "Strategy allocation and diversified stocks": "Strategieaufteilung und diversifizierte Aktien",
    "Bucket": "Bereich",
    "Actual": "Ist",
    "Target": "Ziel",
    "Drift": "Abweichung",
    "Funds’ stock share counts at {w} % in the stock quota: their diversification makes them less risky than single stocks.":
        "Der Aktienanteil der Fonds zählt mit {w} % in die Aktienquote: ihre Streuung macht sie weniger riskant als Einzelwerte.",
    "Fund": "Fonds",
    "Stock share": "Aktienanteil",
    "Counted in stock quota €": "In Aktienquote gezählt €",
    "Newsletter conclusion": "Fazit des Newsletters",
    "Source: Börsensignale, page {p}, issue of {d}. Quoted verbatim.": "Quelle: Börsensignale, Seite {p}, Ausgabe vom {d}. Wörtlich übernommen.",
    # charts
    "Stocks": "Aktien", "Funds / ETFs": "Fonds / ETFs", "Cash-like (cash, bonds)": "Cash-ähnlich (Cash, Anleihen)",
    " {pct}% watch line": " {pct}%-Beobachtungslinie",
    "✕ broke the 9-month low": "✕ 9-Monats-Tief unterschritten", "⚠ near stop": "⚠ nahe am Stopp",
    " stop {v}": " Stopp {v}", "positive votes": "positive Stimmen", "positive\nabove": "positiv\ndarüber",
    "computed {v}": "berechnet {v}", "newsletter {v}": "Newsletter {v}", "warning below 0 ": "Warnung unter 0 ",
    "stock list": "Aktienliste", " top {n} by RS →": " Top {n} nach RS →", "KUV {v} (normal ≤) ": "KUV {v} (normal ≤) ",
    "relative strength (price ÷ 15-month median × 100)": "Relative Stärke (Kurs ÷ 15-Monats-Median × 100)",
    "KUV (price / sales, log)": "KUV (Kurs / Umsatz, log)",
    "newsletter buy (K)": "Newsletter-Kauf (K)", "your holdings": "Ihre Positionen", "new candidates": "neue Kandidaten",
    # markdown copy
    "AI analyst": "KI-Analyse", "Unavailable: {err}. Rule results only.": "Nicht verfügbar: {err}. Nur Regelergebnisse.",
    "Today": "Heute", "Position signals": "Signale je Position", "Action": "Aktion", "Conf.": "Konf.",
    "Stock": "Wertpapier", "9-month stop": "9-Monats-Stopp", "Distance": "Abstand", "Check": "Prüfung",
    "Main reason": "Hauptgrund", "high": "hoch", "medium": "mittel", "low": "niedrig",
    # components
    "Sicherheitssystem (2 of 3)": "Sicherheitssystem (2 von 3)",
}

DE_WEB = {
    "(includes the fee)": "(inklusive Gebühr)",
    "(less the fee)": "(abzüglich Gebühr)",
    "(new security only)": "(nur neues Wertpapier)",
    "A page number from 1, or off.": "Eine Seitennummer ab 1 oder aus.",
    'AI analysis not shown: another newsletter issue was analysed on the same day. The tables show the rules values of this issue ("rules only").':
        'KI-Analyse nicht angezeigt: eine andere Newsletter-Ausgabe wurde am selben Tag analysiert. Die Tabellen zeigen die Regelwerte dieser Ausgabe ("nur Regeln").',
    "AI model (daily brief and weekly report)": "KI-Modell (Tagesbrief und Wochenbericht)",
    "Action cards": "Handlungskarten",
    "After": "Danach",
    "All lists": "Alle Listen",
    "All stored snapshots, {from} to {to}.": "Alle gespeicherten Stände, {from} bis {to}.",
    "Analysis run": "Analyselauf",
    "Archive": "Archiv",
    "Asset class": "Anlageklasse",
    "Attention appears after the first daily brief.": "Hinweise erscheinen nach dem ersten Tagesbrief.",
    "Average price": "Durchschnittskurs",
    "Back to trades": "Zurück zu den Transaktionen",
    "Before": "Vorher",
    "Bonds": "Anleihen",
    "Call": "Empfehlung",
    "Call in the latest run:": "Empfehlung im letzten Lauf:",
    "Calls open": "Offene Empfehlungen",
    "Cash": "Cash",
    "Caution": "Vorsicht",
    "Change": "Änderung",
    "Change from {from} to {to}:": "Änderung von {from} bis {to}:",
    "Change the entries": "Eingaben ändern",
    "Chart unavailable.": "Diagramm nicht verfügbar.",
    "Check the change": "Änderung prüfen",
    "Check the trade": "Transaktion prüfen",
    "Class": "Klasse",
    "Clear filter": "Filter zurücksetzen",
    "Clear search": "Suche zurücksetzen",
    "Compare": "Vergleichen",
    "Computed": "Berechnet",
    "Conclusion page (issue report)": "Schlussseite (Ausgabenbericht)",
    "Correct the details of this buy. Nothing is saved until you check the change and press Save.":
        "Korrigieren Sie die Angaben zu diesem Kauf. Nichts wird gespeichert, bis Sie die Änderung prüfen und auf Speichern drücken.",
    "Currency": "Währung",
    "Daily brief e-mail format": "Format der Tagesbrief-E-Mail",
    "Data is": "Daten sind",
    "Date": "Datum",
    "Display only: nothing is saved. Stocks, bonds and cash must add up to {total}.":
        "Nur Anzeige: nichts wird gespeichert. Aktien, Anleihen und Cash müssen zusammen {total} ergeben.",
    "Dispo list": "Dispo-Liste",
    "Diverges": "Weicht ab",
    "Edit": "Bearbeiten",
    "Effect on the holding": "Auswirkung auf den Bestand",
    "Fee": "Gebühr",
    "Fewer than two known values, so there is no chart yet.": "Weniger als zwei bekannte Werte, daher noch kein Diagramm.",
    "Figures may be out of date.": "Zahlen könnten veraltet sein.",
    "Files": "Dateien",
    "Filter": "Filtern",
    "For a sale, pick a holding you own. A buy of a holding you already hold uses its stored ISIN, symbol and name, so the fields below are used only for a new security.":
        "Bei einem Verkauf wählen Sie einen Bestand, den Sie besitzen. Ein Kauf eines bereits gehaltenen Wertpapiers nutzt dessen gespeicherte ISIN, Symbol und Name; die Felder unten werden nur für ein neues Wertpapier verwendet.",
    "From": "Von",
    "Give an ISIN or a symbol, and a name. A new security with both an ISIN and a symbol also sets its price symbol, as the command line does.":
        "Geben Sie eine ISIN oder ein Symbol sowie einen Namen an. Ein neues Wertpapier mit ISIN und Symbol setzt auch sein Kurssymbol, wie es die Kommandozeile tut.",
    "History": "Verlauf",
    "Holdings now": "Aktuelle Bestände",
    "Ingested, but no analysis has been run for this issue.": "Eingelesen, aber für diese Ausgabe wurde keine Analyse durchgeführt.",
    "Kind": "Art",
    "Label": "Bezeichnung",
    "Largest weight": "Größte Gewichtung",
    "Latest issue": "Letzte Ausgabe",
    "Latest run": "Letzter Lauf",
    "Latest run failed.": "Letzter Lauf fehlgeschlagen.",
    "Data is out of date": "Daten sind veraltet",
    "Stop broken": "Stopp gebrochen",
    "Stop broken (provisional)": "Stopp gebrochen (vorläufig)",
    "Back at the broken low (provisional)": "Zurück am gebrochenen Tief (vorläufig)",
    "Near the stop": "Nahe am Stopp",
    "Notices": "Hinweise",
    "Got it": "Verstanden",
    "{n} more notices": "{n} weitere Hinweise",
    "Could not save this. Try again.": "Das konnte nicht gespeichert werden. Bitte noch einmal versuchen.",
    "List": "Liste",
    "Lists": "Listen",
    "Loading chart…": "Diagramm wird geladen…",
    "Low point": "Tiefpunkt",
    "Main": "Hauptnavigation",
    "Market item {n} kind": "Marktposition {n}, Art",
    "Market item {n} label": "Marktposition {n}, Bezeichnung",
    "Market item {n} symbol": "Marktposition {n}, Symbol",
    "Market strip (daily brief)": "Marktleiste (Tagesbrief)",
    "Market view": "Marktsicht",
    "Model": "Modell",
    "Name": "Name",
    "Name or ISIN": "Name oder ISIN",
    "Near": "Nahe",
    "Nearest stop": "Nächster Stopp",
    "Needs action": "Handlungsbedarf",
    "Needs attention": "Beachten",
    "Since the last brief": "Seit dem letzten Brief",   # #204
    "+ {n} more": "+ {n} weitere",
    "Negative": "Negativ",
    "Neutral": "Neutral",
    "New": "Neu",
    "Newsletter data": "Newsletter-Daten",
    "Newsletter issue": "Newsletter-Ausgabe",
    "Newsletter picks": "Newsletter-Auswahl",
    "Newsletter report": "Newsletter-Bericht",
    "no AI analysis": "keine KI-Analyse",
    "Next": "Weiter",
    "No": "Nein",
    "No Dispo data": "Keine Dispo-Daten",
    "No RS data": "Keine RS-Daten",
    "Calculated: {value} ({symbol}, close of {date}, price ÷ {months}-month median × 100)":
        "Berechnet: {value} ({symbol}, Schlusskurs vom {date}, Kurs ÷ {months}-Monats-Median × 100)",
    "Calculated: not enough price history.": "Berechnet: nicht genug Kurshistorie.",
    "Calculated: no recent price.": "Berechnet: kein aktueller Kurs.",
    "No RS list row has this exact full name in this issue.": "Kein Eintrag der RS-Liste hat in dieser Ausgabe genau diesen vollen Namen.",
    "No RS, KUV or KBV row is stored for this security.": "Für dieses Wertpapier ist keine RS-, KUV- oder KBV-Zeile gespeichert.",
    "No action cards": "Keine Handlungskarten",
    "No call": "Keine Empfehlung",
    "No chart data is stored for this issue.": "Für diese Ausgabe sind keine Diagrammdaten gespeichert.",
    "No charts": "Keine Diagramme",
    "No earlier calls": "Keine früheren Empfehlungen",
    "No holdings yet.": "Noch keine Bestände.",
    "No new ideas": "Keine neuen Ideen",
    "No newsletter issue has been ingested yet.": "Noch keine Newsletter-Ausgabe eingelesen.",
    "No newsletter issue ingested yet.": "Noch keine Newsletter-Ausgabe eingelesen.",
    "No newsletter picks": "Keine Newsletter-Auswahl",
    "No portfolio snapshot yet.": "Noch kein Depotstand.",
    "No position calls": "Keine Empfehlungen zu Ihren Positionen",
    "No positions.": "Keine Positionen.",
    "No reading": "Keine Messung",
    "No recorded buys yet.": "Noch keine erfassten Käufe.",
    "No regime data yet.": "Noch keine Marktregime-Daten.",
    "No report files": "Keine Berichtsdateien",
    "No report files for this date.": "Keine Berichtsdateien für dieses Datum.",
    "No report files for this issue.": "Keine Berichtsdateien für diese Ausgabe.",
    "No reports on disk yet.": "Noch keine Berichte auf der Festplatte.",
    "No reports yet": "Noch keine Berichte",
    "No rule reasons": "Keine Regelgründe",
    "No rule reasons stored for this run.": "Für diesen Lauf sind keine Regelgründe gespeichert.",
    "No run yet": "Noch kein Lauf",
    "No run yet.": "Noch kein Lauf.",
    "No snapshots yet.": "Noch keine Stände.",
    "No stock matches.": "Kein Wertpapier passt.",
    "No stocks in this list.": "Keine Aktien in dieser Liste.",
    "No stocks match": "Keine Aktien passen zu",
    "No stop price yet": "Noch kein Stopp-Kurs",
    "No universe data": "Keine Universumsdaten",
    "No weights yet": "Noch keine Gewichtungen",
    "No {asset} positions": "Keine Positionen in dieser Klasse",
    "None differ from the newsletter": "Keine weicht von der Newsletter-Angabe ab",
    "Not found": "Nicht gefunden",
    "Not on the Dispo list in this issue.": "In dieser Ausgabe nicht auf der Dispo-Liste.",
    "Nothing is saved until you press Save. Each press of Save writes at most once; a second press after a save does nothing.":
        "Nichts wird gespeichert, bis Sie auf Speichern drücken. Jeder Druck auf Speichern schreibt höchstens einmal; ein zweiter Druck nach dem Speichern bewirkt nichts.",
    "Nothing needs action today": "Heute ist nichts zu tun",
    "Nothing was saved. Fix these and review again:": "Nichts wurde gespeichert. Korrigieren Sie diese Punkte und prüfen Sie erneut:",
    "Nothing was saved. Fix these and save again:": "Nichts wurde gespeichert. Korrigieren Sie diese Punkte und speichern Sie erneut:",
    "Nothing was saved:": "Nichts wurde gespeichert:",
    "Old and new values": "Alte und neue Werte",
    "One to six items. Leave a row empty to drop it.": "Eins bis sechs Positionen. Eine leere Zeile wird entfernt.",
    "Open issue": "Ausgabe öffnen",
    "live": "aktuell",
    "Open in browser": "Im Web öffnen",
    "To do today": "Heute zu tun",
    "Override:": "Überschrieben:",
    "Overview": "Übersicht",
    "Pages of stocks": "Seiten der Aktien",
    "Password": "Passwort",
    "Positive": "Positiv",
    "Previous": "Zurück",
    "Price charts": "Kursdiagramme",
    "Price in issue": "Kurs in der Ausgabe",
    "Price per unit": "Preis je Stück",
    "Quantity": "Menge",
    "Quotes unavailable right now.": "Kurse im Moment nicht verfügbar.",
    "RS list": "RS-Liste",
    "Rank in list": "Rang in der Liste",
    "Read the full brief": "Vollständigen Bericht lesen",
    "Recommendation": "Empfehlung",
    "Recommendation date": "Datum der Empfehlung",
    "Recommendation price": "Kurs der Empfehlung",
    "Record a buy or a sale here. A recorded buy's details can be corrected; the old values are replaced and no history is kept, so run a backup first. Sales and imported opening positions cannot be changed here. Positions and reports update after the next daily run; reports already made do not change.":
        "Erfassen Sie hier einen Kauf oder Verkauf. Die Angaben eines erfassten Kaufs können korrigiert werden; die alten Werte werden ersetzt und es wird keine Historie gespeichert, daher vorher ein Backup anlegen. Verkäufe und importierte Anfangsbestände können hier nicht geändert werden. Positionen und Berichte werden nach dem nächsten Tageslauf aktualisiert; bereits erstellte Berichte ändern sich nicht.",
    "Record a buy or a sale. Nothing is saved until you check the trade and press Save.":
        "Erfassen Sie einen Kauf oder Verkauf. Nichts wird gespeichert, bis Sie die Transaktion prüfen und auf Speichern drücken.",
    "Record a trade": "Transaktion erfassen",
    "Record or correct a trade": "Transaktion erfassen oder korrigieren",
    "Recorded buys": "Erfasste Käufe",
    "Report": "Bericht",
    "Report language": "Berichtssprache",
    "Reports": "Berichte",
    "Reset": "Zurücksetzen",
    "Review change": "Änderung prüfen",
    "Review trade": "Transaktion prüfen",
    "Rule reasons": "Regelgründe",
    "Rules said": "Regeln sagten",
    "Run": "Lauf",
    "Sale": "Verkauf",
    "Save change": "Änderung speichern",
    "Save models": "Modelle speichern",
    "Save settings": "Einstellungen speichern",
    "Save trade": "Transaktion speichern",
    "Saving the settings in the first form changes only those four settings. The AI models, the target split and the buy and sell rules are separate forms below. Changes apply from the next daily or weekly run, and reports already made do not change. Saving starts no run.":
        "Mit dem ersten Formular speichern Sie nur diese vier Einstellungen. Die KI-Modelle, die Zielverteilung und die Kauf- und Verkaufsregeln stehen in eigenen Formularen weiter unten. Änderungen gelten ab dem nächsten Tages- oder Wochenlauf; bereits erstellte Berichte ändern sich nicht. Speichern startet keinen Lauf.",
    "Scope": "Umfang",
    "Sector": "Sektor",
    "Setting": "Einstellung",
    "Settings": "Einstellungen",
    "Share against target": "Anteil gegenüber Ziel",
    "Show all positions": "Alle Positionen anzeigen",
    "Show all {n} values": "Alle {n} Werte anzeigen",
    "✓ read as {number}": "✓ gelesen als {number}",
    "? Ambiguous: {decimal} or {large}?": "? Mehrdeutig: {decimal} oder {large}?",
    "✗ Not a number": "✗ Keine Zahl",
    "Shaded: weekends. Dashed: days without a snapshot.": "Schattiert: Wochenenden. Gestrichelt: Tage ohne Stand.",
    "Showing results from": "Ergebnisse von",
    "Sign in": "Anmelden",
    "Sign out": "Abmelden",
    "Snapshot": "Stand",
    "Status": "Status",
    "Stop": "Stopp",
    "Stop distance": "Abstand zum Stopp",
    "Stop price": "Stopp-Kurs",
    "Stored (old)": "Gespeichert (alt)",
    "Strategy": "Strategie",
    "Strategy what-if": "Strategie-Szenario",
    "Symbol": "Symbol",
    "Symbol (for price lookup)": "Symbol (für die Kurssuche)",
    "The funds' stock share counts at {share} in the stocks bucket, so the actual column can add up to more than {total}.":
        "Der Aktienanteil der Fonds zählt mit {share} im Aktienbereich, daher kann die Spalte Ist zusammen mehr als {total} ergeben.",
    "The latest brief has no sell, reduce, review or buy call.": "Der letzte Tagesbrief enthält keine Verkaufen-, Reduzieren-, Prüfen- oder Kaufen-Empfehlung.",
    "The latest run is from": "Der letzte Lauf stammt vom",
    "The latest snapshot has a holding with no price.": "Der letzte Stand enthält einen Bestand ohne Kurs.",
    "The model changes AI cost and the analysis text. It applies from the next daily or weekly run. Saving starts no run and makes no AI call.":
        "Das Modell beeinflusst die KI-Kosten und den Analysetext. Es gilt ab dem nächsten Tages- oder Wochenlauf. Speichern startet keinen Lauf und löst keinen KI-Aufruf aus.",
    "The run on": "Der Lauf vom",
    "This brief has no action cards.": "Dieser Bericht enthält keine Handlungskarten.",
    "This issue has no calls on your positions.": "Diese Ausgabe enthält keine Empfehlungen zu Ihren Positionen.",
    "This issue has no new ideas.": "Diese Ausgabe enthält keine neuen Ideen.",
    "This issue has no picks in the newsletter.": "Diese Ausgabe enthält keine Auswahl im Newsletter.",
    "This security has no calls in earlier runs.": "Dieses Wertpapier hat keine Empfehlungen aus früheren Läufen.",
    "To stop": "bis zum Stopp",
    "Low broken at": "Tief gebrochen bei",
    "from broken low": "zum gebrochenen Tief",
    "below the broken low": "unter dem gebrochenen Tief",
    "above the broken low": "über dem gebrochenen Tief",
    "at the broken low": "auf dem gebrochenen Tief",
    "since {n} wks": "seit {n} Wo.",
    "since last week": "seit letzter Woche",
    "Broken": "Gebrochen",
    "All lows broken": "Alle Tiefs gebrochen",
    "Total": "Gesamt",
    "Trade": "Transaktion",
    "Trades": "Transaktionen",
    "Universe": "Universum",
    "Updated": "Aktualisiert",
    "Value EUR": "Wert EUR",
    "Value history": "Wertverlauf",
    "Verdict": "Urteil",
    "Weight": "Gewicht",
    "Where each value comes from": "Woher jeder Wert kommt",
    "Yes": "Ja",
    "You are signed out.": "Sie sind abgemeldet.",
    "bond prices are in % of nominal": "Anleihekurse sind in % des Nennwerts angegeben",
    "buy of {name} on {date}": "Kauf von {name} am {date}",
    "changed in the web view": "in der Web-Ansicht geändert",
    "config.toml value": "Wert in config.toml",
    "created": "erstellt",
    "days old.": "Tage alt.",
    "did not finish.": "ist nicht abgeschlossen.",
    "differs": "weicht ab",
    "model": "Modell",
    "not in data": "nicht in den Daten",
    "not tracked": "nicht erfasst",
    "of": "von",
    "on": "am",
    "partial": "teilweise",
    "partial total": "Teilsumme",
    "position": "Position",
    "positions": "Positionen",
    "reduce": "reduzieren",
    "review": "prüfen",
    "rules only": "nur Regeln",
    "rules only (no AI call in {date} {scope})": "nur Regeln (kein KI-Aufruf am {date} {scope})",
    "since": "seit",
    "stocks": "Aktien",
    "to stop": "bis zum Stopp",
    "total": "gesamt",
    "{n} differ from the newsletter": "{n} weichen von der Newsletter-Angabe ab",
    "{n} differs from the newsletter": "{n} weicht von der Newsletter-Angabe ab",
    "{n} of {total} positive": "{n} von {total} positiv",
    "{typed} is ambiguous. Write {large} for the large number, or {decimal} for the decimal.":
        "{typed} ist mehrdeutig. Schreiben Sie {large} für die große Zahl oder {decimal} für die Dezimalzahl.",
    # Rules-only day (#177): the run has no AI analysis, the page shows the run's rules values.
    "Rules only today.": "Heute nur Regelwerte.",
    "The run of {when} has no AI analysis. The calls below are the rules values of that run.":
        "Der Lauf vom {when} hat keine KI-Analyse. Die Empfehlungen unten sind die Regelwerte dieses Laufs.",
    ("The run of {when} has no AI analysis. The calls below are the rules values of that run; market view, "
     "questions and daily brief come from the AI analysis of {date}."):
        ("Der Lauf vom {when} hat keine KI-Analyse. Die Empfehlungen unten sind die Regelwerte dieses Laufs; "
         "Marktsicht, Fragen und Tagesbrief stammen aus der KI-Analyse vom {date}."),
    "AI analysis of {date}": "KI-Analyse vom {date}",
    "No AI analysis yet.": "Noch keine KI-Analyse.",
    # Settings: target split and buy and sell rules (#170)
    "Target split": "Zielverteilung",
    "Save split": "Verteilung speichern",
    "Buy and sell rules": "Kauf- und Verkaufsregeln",
    "Save rules": "Regeln speichern",
    "The target split of the portfolio in percent: high risk, stocks and safe. The three numbers must add up to 100. A change applies from the next daily or weekly run and changes the strategy rows of the brief and the reports. Saving starts no run.":
        "Die Zielverteilung des Portfolios in Prozent: Hohes Risiko, Aktien und Sicher. Die drei Zahlen müssen zusammen 100 ergeben. Eine Änderung gilt ab dem nächsten Tages- oder Wochenlauf und ändert die Strategiezeilen des Briefs und der Berichte. Speichern startet keinen Lauf.",
    "These rules decide which stocks are suggested to buy or sell. A change applies from the next daily or weekly run; suggestions and reports already made do not change. Saving starts no run and makes no AI call. The one exception: the stock page calculates the relative strength when it is opened, so the months of the median change that number at once.":
        "Diese Regeln bestimmen, welche Aktien zum Kauf oder Verkauf vorgeschlagen werden. Eine Änderung gilt ab dem nächsten Tages- oder Wochenlauf; bereits erstellte Vorschläge und Berichte ändern sich nicht. Speichern startet keinen Lauf und ruft keine KI auf. Die eine Ausnahme: Die Aktienseite berechnet die relative Stärke beim Öffnen, daher ändern die Monate des Medians diese Zahl sofort.",
    "Saved. The target split applies from the next daily or weekly run and changes the strategy rows of the brief and the reports. Reports already made do not change. Saving starts no run.":
        "Gespeichert. Die Zielverteilung gilt ab dem nächsten Tages- oder Wochenlauf und ändert die Strategiezeilen des Briefs und der Berichte. Bereits erstellte Berichte ändern sich nicht. Speichern startet keinen Lauf.",
    "Saved. The rules apply from the next daily or weekly run and change which stocks are suggested to buy or sell. Reports already made do not change. Saving starts no run and makes no AI call.":
        "Gespeichert. Die Regeln gelten ab dem nächsten Tages- oder Wochenlauf und ändern, welche Aktien zum Kauf oder Verkauf vorgeschlagen werden. Bereits erstellte Berichte ändern sich nicht. Speichern startet keinen Lauf und ruft keine KI auf.",
    "Stop: weeks of the low (9-month rule)": "Stopp: Wochen des Tiefs (9-Monats-Regel)",
    "Relative strength: months of the median": "Relative Stärke: Monate des Medians",
    "Buy only from the strongest N (RS rank)": "Nur aus den stärksten N kaufen (RS-Rang)",
    "New ideas: top RS stocks to look at": "Neue Ideen: Top-RS-Aktien, die angesehen werden",
    "New ideas: at most": "Neue Ideen: höchstens",
    "Price/sales (KUV) up to": "Kurs-Umsatz-Verhältnis (KUV) bis",
    "Price/book (KBV) up to (financials)": "Kurs-Buchwert-Verhältnis (KBV) bis (Finanzwerte)",
    "Warn when within this % of the stop": "Warnen bei höchstens diesem Abstand zum Stopp in %",
    "Review after weeks without a new high": "Prüfen nach Wochen ohne neues Hoch",
    "whole number from {low} to {high}": "ganze Zahl von {low} bis {high}",
    "number above 0, up to {high}": "Zahl über 0, bis {high}",
    "must be a table with high_risk, stocks and safe": "muss eine Tabelle mit high_risk, stocks und safe sein",
    "unknown target {names}": "unbekanntes Ziel {names}",
    "{name} is missing": "{name} fehlt",
    "{name} must be a number, 0 or more": "{name} muss eine Zahl ab 0 sein",
    "the three must add up to 100 (they add up to {total})": "die drei müssen zusammen 100 ergeben (sie ergeben {total})",
    "must be a whole number from {low} to {high}, not {value}": "muss eine ganze Zahl von {low} bis {high} sein, nicht {value}",
    "must be a number above 0, up to {high}, not {value}": "muss eine Zahl über 0 bis {high} sein, nicht {value}",
    "must not be empty": "darf nicht leer sein",
    "must be a whole number, not {value}": "muss eine ganze Zahl sein, nicht {value}",
    "must be a number, not {value}": "muss eine Zahl sein, nicht {value}",
}
# The Recommendations page (#284). "Confidence" is the word the Overview already uses in German (Konfidenz).
DE_WEB.update({
    "Recommendations": "Empfehlungen",
    "Recommendations could not be loaded. Try again later; the rest of the web view still works.":
        "Die Empfehlungen konnten nicht geladen werden. Bitte später erneut versuchen; der Rest der Web-Ansicht funktioniert weiter.",
    "No list to show": "Keine Liste anzuzeigen",
    "Back to the overview": "Zurück zur Übersicht",
    "Recommendations appear after the first daily run.": "Empfehlungen erscheinen nach dem ersten Tageslauf.",
    "The latest issue run has no AI analysis, so there are no written reasons.":
        "Der letzte Ausgabenlauf hat keine KI-Analyse, daher gibt es keine geschriebenen Begründungen.",
    "Buy recommendations from all {n} stocks in the latest issue, not only your holdings.":
        "Kaufempfehlungen aus allen {n} Aktien der letzten Ausgabe, nicht nur aus Ihren Beständen.",
    "Run of {when}.": "Lauf vom {when}.",
    "Issue of {date}.": "Ausgabe vom {date}.",
    "This issue has no stored run, so only criteria rows are shown. Agent calls and confidence are missing.":
        "Zu dieser Ausgabe gibt es keinen gespeicherten Lauf, daher erscheinen nur Kriterien-Zeilen. Einschätzungen des Agenten und Konfidenz fehlen.",
    "Buy ideas": "Kaufideen",
    "Strong": "Stark",
    "Moderate": "Mittel",
    "Low": "Niedrig",
    "confidence {n} or more": "Konfidenz {n} oder mehr",
    "from {n} stocks": "aus {n} Aktien",
    "since {date}": "seit {date}",
    "Already held": "Bereits im Depot",
    "shown as Add": "als Aufstocken gezeigt",
    "No buy recommendations today": "Heute keine Kaufempfehlungen",
    "None of the {n} stocks in the latest issue meets the buy rules. That is a valid result, not an error.":
        "Keine der {n} Aktien der letzten Ausgabe erfüllt die Kaufregeln. Das ist ein gültiges Ergebnis, kein Fehler.",
    "Browse all stocks": "Alle Aktien ansehen",
    "Show": "Anzeigen",
    "Not held": "Nicht im Depot",
    "Sort by": "Sortieren nach",
    "RS rank": "RS-Rang",
    "All sectors": "Alle Sektoren",
    "Apply": "Anwenden",
    "Sorted by confidence, highest first. Criteria rows follow, by RS rank.":
        "Sortiert nach Konfidenz, höchste zuerst. Kriterien-Zeilen folgen, nach RS-Rang.",
    "Sorted by RS rank, best first. Rows without a rank come last.":
        "Sortiert nach RS-Rang, beste zuerst. Zeilen ohne Rang stehen am Ende.",
    "Sorted by name, A to Z.": "Sortiert nach Name, A bis Z.",
    "Nothing matches these filters": "Keine Treffer für diese Filter",
    "No recommendation matches the filters you chose.": "Keine Empfehlung passt zu den gewählten Filtern.",
    "Clear filters": "Filter zurücksetzen",
    "Top of the list": "Spitze der Liste",
    "No.": "Nr.",
    "ISIN not in data": "ISIN nicht in den Daten",
    "4 weeks": "4 Wochen",
    "All recommendations": "Alle Empfehlungen",
    "Stock and reason": "Aktie und Begründung",
    "Signal": "Signal",
    "Pages of recommendations": "Seiten der Empfehlungen",
    "In portfolio": "Im Depot",
    "Rules only": "Nur Regeln",
    "Criteria only": "Nur Kriterien",
    "Newsletter buy": "Newsletter-Kauf",
    "Rules only today: no written reason.": "Heute nur Regeln: keine geschriebene Begründung.",
    "The newsletter rates it Kaufen.": "Der Newsletter bewertet sie mit Kaufen.",
    "RS rank {n}.": "RS-Rang {n}.",
    "RS rank {n}": "RS-Rang {n}",
    "trend H": "Trend H",
    "KUV {value}, under the limit of {limit}": "KUV {value}, unter der Grenze von {limit}",
    "KBV {value}, under the limit of {limit}": "KBV {value}, unter der Grenze von {limit}",
    "Meets the candidate rules: {facts}.": "Erfüllt die Kandidatenregeln: {facts}.",
    "Confidence {n} of 100, {word}": "Konfidenz {n} von 100, {word}",
    "No confidence: not a call of the agent": "Keine Konfidenz: keine Einschätzung des Agenten",
    "4-week change: no value": "Veränderung über 4 Wochen: kein Wert",
    "4-week change plus {value} percent": "Veränderung über 4 Wochen plus {value} Prozent",
    "4-week change minus {value} percent": "Veränderung über 4 Wochen minus {value} Prozent",
    "4-week change {value} percent": "Veränderung über 4 Wochen {value} Prozent",
    "Distance to stop: no value": "Abstand zum Stopp: kein Wert",
    "{value} percent to stop": "{value} Prozent bis zum Stopp",
    "Confidence is the agent's own rating of its call, from 5 to 95. Strong is {strong} or more, Moderate {moderate} to {strong_less}, Low under {moderate}. Rows tagged Criteria only or Newsletter buy are not a call of the agent: they pass the candidate rules, with no live price or stop check. A recommendation is a signal to look closer, not an order.":
        "Die Konfidenz ist die eigene Bewertung des Agenten für seine Einschätzung, von 5 bis 95. Stark heißt {strong} oder mehr, Mittel {moderate} bis {strong_less}, Niedrig unter {moderate}. Zeilen mit „Nur Kriterien“ oder „Newsletter-Kauf“ sind keine Einschätzung des Agenten: Sie erfüllen die Kandidatenregeln, ohne Live-Kurs und ohne Stopp-Prüfung. Eine Empfehlung ist ein Anlass, genauer hinzusehen, kein Auftrag.",
})

DE.update(DE_WEB)

# Strings the web view, the Settings page and the report code use that had no German entry yet. Same rules as DE_WEB:
# keys are the English text as written in the code; placeholders stay the same in both languages.
DE_MORE = {
    "(no reason given)": "(kein Grund angegeben)",
    "Price data:": "Preisdaten:",  # the price-data flag (#155)
    # stock splits (#168)
    "Suspected unrecorded split: about {ratio} on {date} ({symbol}). Prices before that date are on the old share count.":
        "Vermutlich nicht erfasster Aktiensplit: etwa {ratio} am {date} ({symbol}). Kurse vor diesem Datum beziehen sich auf die alte Stückzahl.",
    "Splits recorded": "Erfasste Splits",
    "No splits recorded.": "Keine Splits erfasst.",
    "Ratio": "Verhältnis",
    "The holdings above are adjusted from each split date on. Recorded buys keep their stored values. Splits are recorded and removed with the portfolio split command.":
        "Die Bestände oben sind ab jedem Split-Datum angepasst. Erfasste Käufe behalten ihre gespeicherten Werte. Splits werden mit dem Befehl portfolio split erfasst und entfernt.",
    "The quantity and price are as recorded, before the {ratio} split on {date}.":
        "Stückzahl und Kurs sind wie erfasst, vor dem Split {ratio} am {date}.",
    "AI is off ([ai] enabled = false in config.toml), so the model choice has no effect.":
        "KI ist aus ([ai] enabled = false in config.toml), daher hat die Modellwahl keine Wirkung.",
    "All": "Alle",
    "Conclusion page": "Schlussseite",
    "Hand-off mode: the model choice has no effect; the analysis is written in the Claude session.":
        "Übergabe-Modus: Die Modellwahl hat keine Wirkung; die Analyse wird in der Claude-Sitzung geschrieben.",
    "Line chart of the stored portfolio values, {from} to {to}":
        "Liniendiagramm der gespeicherten Depotwerte, {from} bis {to}",
    "Performance against benchmark": "Entwicklung gegen Vergleichsindex",
    "Portfolio": "Depot",
    "Portfolio {p}": "Depot {p}",
    "Portfolio {p} · {label} {b} · Difference {d} points": "Depot {p} · {label} {b} · Differenz {d} Punkte",
    "100 = {date}": "100 = {date}",
    "Performance against {label}, {from} to {to}: {summary}":
        "Entwicklung gegen {label}, {from} bis {to}: {summary}",
    "Time-weighted: deposits and withdrawals do not count. The S&P 500 is a price index in US dollars, without dividends.":
        "Zeitgewichtet: Ein- und Auszahlungen zählen nicht. Der S&P 500 ist ein Kursindex in US-Dollar, ohne Dividenden.",
    "No stored EUR rate for {currency} on {date}, so the line ends before that date.":
        "Kein gespeicherter Euro-Kurs für {currency} am {date}; die Linie endet davor.",
    "The portfolio value on {date} is zero, so the line ends there.":
        "Der Depotwert am {date} ist null; die Linie endet dort.",
    "No {label} value for the start date, so there is no benchmark line.":
        "Kein {label}-Wert für das Startdatum, daher gibt es keine Vergleichslinie.",
    "Show the index values": "Indexwerte anzeigen",
    "Fewer than two known values, so there is no comparison with the benchmark yet.":
        "Weniger als zwei bekannte Werte, daher gibt es noch keinen Vergleich mit dem Vergleichsindex.",
    "Market item {n}": "Marktposten {n}",
    "Market items": "Marktposten",
    "No target": "Kein Ziel",
    "No {what} here.": "Hier fehlt: {what}.",
    "On target": "Im Ziel",
    "Shares must add up to {total}. Now {now}.": "Anteile müssen zusammen {total} ergeben. Jetzt {now}.",
    "Sicherheitssystem": "Sicherheitssystem",
    "The settings file could not be written. Nothing was changed.":
        "Die Einstellungsdatei konnte nicht geschrieben werden. Es wurde nichts geändert.",
    "Unknown setting: nothing was changed.": "Unbekannte Einstellung: Es wurde nichts geändert.",
    "[{section}] must be a table": "[{section}] muss eine Tabelle sein",
    "choose one of the models in the list.": "wählen Sie eines der Modelle aus der Liste.",
    "differs from the rule": "weicht von der Regel ab",
    "differs from the rule:": "weicht von der Regel ab:",
    "invalid value in {file}: {reason}": "ungültiger Wert in {file}: {reason}",
    "is not valid TOML ({error})": "ist kein gültiges TOML ({error})",
    "issue of": "Ausgabe vom",
    "item {n} has unknown keys {keys}": "Posten {n} hat unbekannte Schlüssel {keys}",
    "item {n} must have label, symbol and kind": "Posten {n} braucht label, symbol und kind",
    "item {n}: kind must be one of {kinds}": "Posten {n}: kind muss einer von {kinds} sein",
    "item {n}: label must be 1 to {max} characters": "Posten {n}: label muss 1 bis {max} Zeichen lang sein",
    "item {n}: symbol must be 1 to {max} characters, no spaces":
        "Posten {n}: symbol muss 1 bis {max} Zeichen lang sein, ohne Leerzeichen",
    "must be a list of items with label, symbol and kind": "muss eine Liste von Posten mit label, symbol und kind sein",
    "must be a model name of 1 to {max} characters": "muss ein Modellname mit 1 bis {max} Zeichen sein",
    'must be a page number from 1, or "off"': 'muss eine Seitenzahl ab 1 oder "off" sein',
    'must be a whole page number from 1, or "off", not {value}':
        'muss eine ganze Seitenzahl ab 1 oder "off" sein, nicht {value}',
    "must be {choices}, not {value}": "muss {choices} sein, nicht {value}",
    "needs 1 to {max} items, not {count}": "braucht 1 bis {max} Posten, nicht {count}",
    "off": "aus",
    "overrides the 9-month-low sell rule:": "weicht von der Verkaufsregel bei 9-Monats-Tief ab:",
    "page {n}": "Seite {n}",
    "positive above": "positiv über",
    "top {n} by RS": "Top {n} nach RS",
    "unknown key in {file}": "unbekannter Schlüssel in {file}",
    "unknown key in {file}: [{section}]": "unbekannter Schlüssel in {file}: [{section}]",
    "unknown setting": "unbekannte Einstellung",
    "warning below 0": "Warnung unter 0",
    "{n} pts": "{n} Pkt.",
    "{pts} over target": "{pts} über Ziel",
    "{pts} under target": "{pts} unter Ziel",
    "AI analysis unavailable: {err}. The tables show the rule engine's results only.":
        "KI-Analyse nicht verfügbar: {err}. Die Tabellen zeigen nur die Ergebnisse der Regeln.",
}
# The daily brief footer is the PDF disclaimer plus one sentence; reuse the translated disclaimer and add that sentence.
_DISCLAIMER_EN = ("Rule results come from the Börsensignale methods as implemented by the scripts; calls and confidence "
                  "come from the AI analyst reading those facts. Confidence = strength of evidence, not a probability "
                  "of gain. Decision support for your own account, not investment advice.")
DE_MORE[_DISCLAIMER_EN + " Prices typically delayed ~15 min."] = (
    DE[_DISCLAIMER_EN] + " Kurse meist ~15 Min. verzögert.")
DE_MORE["AI analysis unavailable. The tables show the rule engine's results only."] = (
    "KI-Analyse nicht verfügbar. Die Tabellen zeigen nur die Ergebnisse der Regeln.")
DE_MORE.update({
    "Saved. The new values apply from the next daily or weekly run. Reports already made do not change.":
        "Gespeichert. Die neuen Werte gelten ab dem nächsten Tages- oder Wochenlauf. Bereits erstellte Berichte ändern sich nicht.",
    "Reset to the config.toml value. It applies from the next daily or weekly run; reports already made do not change.":
        "Auf den Wert aus config.toml zurückgesetzt. Er gilt ab dem nächsten Tages- oder Wochenlauf; bereits erstellte Berichte ändern sich nicht.",
    "Saved. The model applies from the next daily or weekly run. It changes AI cost and the analysis text. Saving starts no run and makes no AI call.":
        "Gespeichert. Das Modell gilt ab dem nächsten Tages- oder Wochenlauf. Es ändert die KI-Kosten und den Analysetext. Das Speichern startet keinen Lauf und ruft keine KI auf.",
    "This form is out of date or was not sent from this page. Reload the page and try again.":
        "Das Formular ist veraltet oder wurde nicht von dieser Seite gesendet. Laden Sie die Seite neu und versuchen Sie es erneut.",
    "Model for the daily brief": "Modell für den Tagesbrief",
    "Model for the weekly report": "Modell für den Wochenbericht",
    "That password did not work. Try again.": "Das Passwort hat nicht funktioniert. Versuchen Sie es erneut.",
    "Enter numbers for all three.": "Geben Sie Zahlen für alle drei ein.",
    "Targets cannot be negative.": "Ziele dürfen nicht negativ sein.",
    "Too many failed sign-ins. Try again in 10 minutes.":
        "Zu viele fehlgeschlagene Anmeldungen. Versuchen Sie es in 10 Minuten erneut.",
    "Wrong password.": "Falsches Passwort.",
    # trade pages (web/trades.py)
    "This review is for a correction of a recorded buy, so nothing was saved here. "
    "Use the Save button of that correction review.":
        "Diese Prüfung betrifft die Korrektur eines erfassten Kaufs, daher wurde hier nichts gespeichert. "
        "Verwenden Sie den Speichern-Knopf dieser Korrekturprüfung.",
    "The database is locked by another program. Nothing was saved; try again in a moment.":
        "Die Datenbank ist von einem anderen Programm gesperrt. Nichts wurde gespeichert; versuchen Sie es gleich noch einmal.",
    "The database could not be written. Nothing was saved.":
        "Die Datenbank konnte nicht geschrieben werden. Nichts wurde gespeichert.",
    "There is no database yet, so nothing can be recorded. Nothing was saved.":
        "Es gibt noch keine Datenbank, daher kann nichts erfasst werden. Nichts wurde gespeichert.",
    "Only recorded buys can be changed. Nothing was changed.":
        "Nur erfasste Käufe können geändert werden. Nichts wurde geändert.",
    "Trade recorded. The holdings shown here are up to date; positions and reports update after the next "
    "daily run. Reports already made do not change.":
        "Transaktion erfasst. Die Bestände hier sind aktuell; Positionen und Berichte aktualisieren sich nach dem "
        "nächsten Tageslauf. Bereits erstellte Berichte ändern sich nicht.",
    "Trade corrected. Holdings, average prices, cash and realized gains are recalculated here; positions "
    "and reports update after the next daily run. Reports already made do not change.":
        "Transaktion korrigiert. Bestände, Durchschnittskurse, Barbestand und realisierte Gewinne werden hier neu "
        "berechnet; Positionen und Berichte aktualisieren sich nach dem nächsten Tageslauf. Bereits erstellte "
        "Berichte ändern sich nicht.",
    "This trade was already saved, or its review expired. Nothing was written again.":
        "Diese Transaktion wurde bereits gespeichert oder ihre Prüfung ist abgelaufen. Nichts wurde erneut geschrieben.",
    "New security": "Neues Wertpapier",
    "Correct a buy": "Kauf korrigieren",
    "This trade changed or was removed after the form was opened. Nothing was saved.":
        "Diese Transaktion wurde geändert oder entfernt, nachdem das Formular geöffnet wurde. Nichts wurde gespeichert.",
})
DE.update(DE_MORE)

# Web view leftovers (#191): market view stances, verdicts and rule agreements, asset and fund words, chart words,
# and the not-found pages. The PDF, e-mail and JSON API keep their own wording.
DE_LEFTOVERS = {
    "Risk on": "Offensiv", "Cautious": "Vorsichtig", "Risk off": "Defensiv",
    "Confirmed": "Bestätigt", "Questionable": "Fraglich", "Contradicted": "Widersprochen",
    "Agrees": "Stimmt zu", "Adds nuance": "Ergänzt", "Overrides": "Überstimmt",
    "Funds": "Fonds", "Diversified": "Diversifiziert", "pts": "Pkt.",
    "Close": "Schlusskurs", "10 W avg": "10-Wochen-Schnitt", "39 W avg": "39-Wochen-Schnitt",
    "Observation": "Beobachtung", "Positive votes": "Positive Stimmen", "positive:negative": "positiv:negativ",
    "Issue date": "Ausgabedatum", "Zinsstruktur value": "Zinsstruktur-Wert", "top ": "Top ", " by RS": " nach RS",
    "daily brief for that date": "Tagesbrief für dieses Datum", "newsletter issue": "Newsletter-Ausgabe",
    "security": "Wertpapier", "stock in the latest issue": "Aktie in der neuesten Ausgabe",
}
DE.update(DE_LEFTOVERS)

# Concentration warning (#209): the Positions notice and the brief line.
DE.update({
    "Concentration": "Konzentration",
    "{name} is {weight} of the portfolio (limit {limit})": "{name} hat {weight} des Depots (Grenze {limit})",
    "split unknown": "Aufteilung unbekannt",
    "of which stocks {stocks}, bonds and cash {safe}, other {other}":
        "davon Aktien {stocks}, Anleihen und Kasse {safe}, Sonstiges {other}",
})

# The symbol queue (#208): the page at /symbols and its link on the Stocks page.
DE_SYMBOL_QUEUE = {
    "Symbols": "Symbole", "Symbols to confirm": "Symbole bestätigen",
    "A new symbol is first used by the next daily run. The old price series stays unchanged.":
        "Ein neues Symbol wird erst im nächsten Tageslauf verwendet. Die alte Kursreihe bleibt unverändert.",
    "All symbols are confirmed.": "Alle Symbole sind bestätigt.",
    "no ISIN": "keine ISIN", "entered by you": "manuell eingegeben", "automatic lookup": "automatische Suche",
    "New symbol": "Neues Symbol", "Confirm": "Bestätigen", "Change symbol": "Symbol ändern",
    "A symbol is 1 to 20 letters, digits or . ^ = - _, with no space. Nothing was saved.":
        "Ein Symbol hat 1 bis 20 Buchstaben, Ziffern oder . ^ = - _, ohne Leerzeichen. Nichts wurde gespeichert.",
    "This row changed. Reload the page.": "Diese Zeile hat sich geändert. Seite neu laden.",
}
DE.update(DE_SYMBOL_QUEUE)
DE_TRACK_RECORD = {
    "Track record": "Trefferquote", "Source": "Quelle", "AI": "KI", "Rules": "Regeln",
    "4 weeks": "4 Wochen", "12 weeks": "12 Wochen", "right": "richtig", "open": "offen",
    "too few calls to judge": "zu wenige Fälle",
    "Calls of the daily run, scored 4 and 12 weeks later. A repeated action counts once.":
        "Empfehlungen des Tageslaufs, nach 4 und 12 Wochen bewertet. Eine wiederholte Aktion zählt einmal.",
    "Not enough history yet: the first result comes after 4 weeks.":
        "Noch nicht genug Verlauf: die erste Auswertung nach 4 Wochen.",
    "Where AI and rules differ": "Wo KI und Regeln abweichen", "Result": "Ergebnis",
    "Only the AI right": "Nur die KI richtig", "Only the rules right": "Nur die Regeln richtig",
    "Open": "Offen", "Both right": "Beide richtig",
    "Neither right": "Keiner richtig", "Rules had no scored call": "Regeln ohne bewertete Empfehlung",
    "Runs from": "Läufe vom", "to": "bis",
    "Price return in quote currency, without dividends. Hold, watch and review calls are not scored.":
        "Kursrendite in der Notierungswährung, ohne Dividenden. Halten-, Beobachten- und Prüfen-Empfehlungen werden nicht bewertet.",
}
DE.update(DE_TRACK_RECORD)


ACTIONS_DE ={"SELL": "VERKAUFEN", "REDUCE": "REDUZIEREN", "WATCH": "BEOBACHTEN", "REVIEW": "PRÜFEN",
              "HOLD": "HALTEN", "ADD": "AUFSTOCKEN", "BUY": "KAUFEN"}


def _(s: str) -> str:
    return DE.get(s, s) if LANG == "de" else s


def action(code: str | None) -> str:
    if not code:
        return "–"
    return ACTIONS_DE.get(code, code) if LANG == "de" else code


# ------------------------------------------------------------------ generated sentences (reasons, details)
_N = r"-?[\d.,]+"
REASONS_DE: list[tuple[str, str]] = [
    (rf"weekly close broke the 9-month low ({_N}) \(last week\); the newsletter's latest exit point",
     r"Wochenschluss unter dem 9-Monats-Tief \1 (letzte Woche); laut Börsensignale der späteste Ausstieg"),
    (rf"weekly close broke the 9-month low ({_N}) \((\d+) weeks? ago\); the newsletter's latest exit point",
     r"Wochenschluss unter dem 9-Monats-Tief \1 (vor \2 Wochen); laut Börsensignale der späteste Ausstieg"),
    (r"newsletter also says sell \(V\)", "auch der Newsletter sagt Verkaufen (V)"),
    (r"live: quarter-rule low confirms weakness", "live: Tief nach der Quartalsregel bestätigt die Schwäche"),
    (rf"weekly close below all closes of this and last quarter \(({_N})\)",
     r"Wochenschluss unter allen Schlusskursen dieses und des letzten Quartals (\1)"),
    (r"stock list marks a new 9-month low \(T\)", "Aktienliste meldet ein neues 9-Monats-Tief (T)"),
    (rf"price ({_N}) is below the stop ({_N}); sell if this week closes below",
     r"Kurs \1 liegt unter dem Stopp \2; verkaufen, wenn die Woche darunter schließt"),
    (rf"only ({_N})% above the 9-month stop \(({_N})\)", r"nur \1 % über dem 9-Monats-Stopp (\2)"),
    (r"RS rank (\d+) is outside the top (\d+)", r"RS-Rang \1 liegt außerhalb der Top \2"),
    (r"RS rank (\d+) outside the top (\d+)", r"RS-Rang \1 außerhalb der Top \2"),
    (r"RS rank (\d+) within the top (\d+)", r"RS-Rang \1 innerhalb der Top \2"),
    (r"no new 9-month high for (\d+) weeks", r"seit \1 Wochen kein neues 9-Monats-Hoch"),
    (r"bottom third of its list \((\d+)/(\d+)\) in a rising market", r"im unteren Drittel seiner Liste (\1/\2) bei steigendem Markt"),
    (r"newsletter Dispo-Liste: Kaufen \(K\)", "Dispo-Liste des Newsletters: Kaufen (K)"),
    (r"newsletter Dispo-Liste: Verkaufen \(V\)", "Dispo-Liste des Newsletters: Verkaufen (V)"),
    (r"meets the stock-list criteria \(high RS, low KUV, new high\)", "erfüllt die Kriterien der Aktienliste (hohe RS, niedriges KUV, neues Hoch)"),
    (r"RS (\d+), global rank (\d+)", r"RS \1, Gesamtrang \2"),
    (r"new 9-month high \(H\)", "neues 9-Monats-Hoch (H)"),
    (r"new 9-month high this week", "neues 9-Monats-Hoch diese Woche"),
    (rf"KUV ({_N}) at or below sector average \(({_N})\)", r"KUV \1 auf/unter Branchenschnitt (\2)"),
    (rf"KUV ({_N}) above sector average \(({_N})\)", r"KUV \1 über Branchenschnitt (\2)"),
    (rf"KUV ({_N}) at or below normal range \(({_N})\)", r"KUV \1 im Normalbereich (≤ \2)"),
    (rf"KUV ({_N}) above normal range \(({_N})\)", r"KUV \1 über dem Normalbereich (\2)"),
    (rf"KBV ({_N}) within ({_N})", r"KBV \1 innerhalb \2"),
    (rf"KBV ({_N}) above ({_N})", r"KBV \1 über \2"),
    (r"live data: no stop or quarter-rule breach", "Live-Daten: kein Stopp- oder Quartalsregel-Bruch"),
    (r"live RS (\d+) \(newsletter list: (\d+)\)", r"Live-RS \1 (Newsletter-Liste: \2)"),
    (r"live RS (\d+)", r"Live-RS \1"),
    (r"no sell or review rule triggered", "keine Verkaufs- oder Prüfregel ausgelöst"),
    (r"newsletter: Halten \(H\)", "Newsletter: Halten (H)"),
    (r"no live price data: rules checked on newsletter data only", "keine Live-Kurse: Regeln nur mit Newsletter-Daten geprüft"),
    (r"symbol (\S+) found by automatic lookup; please verify", r"Symbol \1 automatisch gefunden; bitte prüfen"),
    (r"name matched to the stock list approximately \((.+)\)", r"Name nur ungefähr der Aktienliste zugeordnet (\1)"),
    (r"newsletter data is (\d+) days old", r"Newsletter-Daten sind \1 Tage alt"),
    (r"Gesamtsystem negative: newsletter advises caution", "Gesamtsystem negativ: der Newsletter rät zur Vorsicht"),
    (r"Sicherheitssystem negative \(strict summer exit\)", "Sicherheitssystem negativ (strikter Sommerausstieg)"),
    (r"Sicherheitssystem negative \(2 of 3 warnings\)", "Sicherheitssystem negativ (2 von 3 Warnungen)"),
    (r"Saisonfaktor negative \(May-Oct\): the newsletter does not add risk",
     "Saisonfaktor negativ (Mai–Okt): der Newsletter erhöht kein Risiko"),
    (r"fund/ETF: only the price rules apply \(no newsletter stock data\)",
     "Fonds/ETF: nur die Kursregeln gelten (keine Newsletter-Aktiendaten)"),
    # signal details
    (rf"smoothed spread ({_N}) \(newsletter: ({_N}|None)\); US\+DE averaging \[I\]",
     r"geglätteter Abstand \1 (Newsletter: \2); Mittel USA+DE [I]"),
    (r"switches only when all three agree \[I\]", "wechselt nur, wenn alle drei übereinstimmen [I]"),
    (r"US 10y; series choice \[U\]", "US 10J; Wahl der Reihe [U]"),
    (r"negative on 6-week high \[V\], positive on 6-week low \[U\]", "negativ bei 6-Wochen-Hoch [V], positiv bei 6-Wochen-Tief [U]"),
    (r"EUR per USD; buy on 15-week high \[I\], sell on 15-week low \[U\]",
     "EUR je USD; Kauf bei 15-Wochen-Hoch [I], Verkauf bei 15-Wochen-Tief [U]"),
    (r"positive end-Oct to end-Apr", "positiv von Ende Okt. bis Ende Apr."),
    (rf"\blast ({_N})", r"zuletzt \1"),
    (r"from newsletter \(no free CRB data; rule needs the index\)", "aus dem Newsletter (keine freien CRB-Daten)"),
    (r"from newsletter \(uses their stock universe\)", "aus dem Newsletter (nutzt dessen Aktienuniversum)"),
    (r"from newsletter \(index data missing\)", "aus dem Newsletter (Indexdaten fehlen)"),
    (r"from newsletter \(rate data missing\)", "aus dem Newsletter (Zinsdaten fehlen)"),
    (r"from newsletter \(data missing or no breakout yet\)", "aus dem Newsletter (Daten fehlen oder noch kein Ausbruch)"),
    (r"from newsletter \(no unanimous signal in history\)", "aus dem Newsletter (noch kein einstimmiges Signal)"),
    (r"re-entry via quarter-rule high \[I\]", "Wiedereinstieg über Quartalsregel-Hoch [I]"),
    (r"\bwarning\b", "Warnung"),
    (rf"(\w+) is below its quarter-rule level intraweek \(({_N}) < ({_N})\); confirmation needs the weekly close",
     r"\1 liegt im Wochenverlauf unter seiner Quartalsregel-Marke (\2 < \3); bestätigt erst der Wochenschluss"),
]
_COMPILED = [(re.compile(p), r) for p, r in REASONS_DE]


def reason(text: str) -> str:
    if LANG != "de" or not text:
        return text
    out = text
    for pat, rep in _COMPILED:
        out = pat.sub(rep, out)
    return out


# Generated notes of the Positions page (the JSON API keeps the English text). Whole-note matches only, so a note
# that is not listed here shows as it is (through the usual German entries, if any).
NOTES_DE: list[tuple[str, str]] = [
    (r"Incomplete: no price for (.+)\. The total and the shares cover the priced holdings only\.",
     r"Unvollständig: kein Kurs für \1. Gesamtwert und Anteile beziehen sich nur auf die bewerteten Positionen."),
    (r"Snapshot (\S+); calls from the daily brief of (\S+)\.", r"Depotstand \1; Empfehlungen aus dem Tagesbrief vom \2."),
    (r"Calls from the daily brief of (\S+)\.", r"Empfehlungen aus dem Tagesbrief vom \1."),
    (r"This snapshot has no position rows stored\.", "Für diesen Depotstand sind keine Positionszeilen gespeichert."),
    (r"Funds are part of the current shares but not of the target\.",
     "Fonds sind Teil der aktuellen Anteile, aber nicht des Ziels."),
]
_NOTES_COMPILED = [(re.compile(p, re.S), r) for p, r in NOTES_DE]


def note(text: str) -> str:
    if not text:
        return text
    if LANG == "de":
        for pat, rep in _NOTES_COMPILED:
            m = pat.fullmatch(text)
            if m:
                return m.expand(rep)
    return _(text)


# The price-data flag of the web view (#155): the three #154 reasons and the history reason, in German.
PRICE_REASONS_DE = {
    "no symbol set": "kein Symbol hinterlegt",
    "provider returned no data": "Anbieter lieferte keine Daten",
    "history does not reach back to the requested start": "Historie reicht nicht bis zum gewünschten Start",
}


def price_reason(text: str | None) -> str:
    """A price-data reason in the report language. 'provider error: <message>' keeps its message."""
    if not text:
        return ""
    if LANG != "de":
        return text
    if text in PRICE_REASONS_DE:
        return PRICE_REASONS_DE[text]
    if text.startswith("provider error: "):
        return "Anbieterfehler: " + text[len("provider error: "):]
    return text


# ------------------------------------------------------------------ numbers and dates
def num(v, nd: int = 2, suffix: str = "") -> str:
    if v is None:
        return "–"
    s = f"{v:,.{nd}f}"
    if LANG == "de":
        s = s.replace(",", "X").replace(".", ",").replace("X", ".")
        if suffix == "%":
            suffix = " %"
    else:
        s = s.replace(",", " ")
    return s + suffix


_DAYS_DE = ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"]
_MONTHS_DE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober",
              "November", "Dezember"]


def date_long(d: datetime) -> str:
    if LANG == "de":
        return f"{_DAYS_DE[d.weekday()]}, {d.day:02d}. {_MONTHS_DE[d.month - 1]} {d.year} · {d:%H:%M}"
    return f"{d:%A, %d %B %Y · %H:%M}"


def date_short(iso: str | date) -> str:
    d = date.fromisoformat(str(iso)[:10]) if not isinstance(iso, date) else iso
    return f"{d:%d.%m.%Y}" if LANG == "de" else d.isoformat()


def ai_language_rule() -> str:
    if LANG == "de":
        return ("- Write every text field (headline, summary, reasoning, rationale, override_reason, risks, questions, "
                "notes) in German (Deutsch), in plain, natural language for a private investor. Keep the JSON keys "
                "and enum values (SELL, HOLD, confirmed, …) exactly as the schema defines them.")
    return ("- Write in English. Keep German method names (Gesamtsystem, Sicherheitssystem, 9-Monats-Tief) as they "
            "appear in the newsletter.")
