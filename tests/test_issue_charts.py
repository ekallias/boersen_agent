"""Issue #66: the weekly report's three charts on the issue page. The stored chart inputs are returned unchanged in
/api/issues/{key} (`charts`), a chart below the report's threshold is left out, and an issue shows its own charts
even when another issue was analysed on the same date. Synthetic data only."""
import unittest

from fastapi.testclient import TestClient

from boersen_agent import chart_data
from boersen_agent.store import Store
from boersen_agent.web import api
from tests import web_support as ws

TITLES = {
    "gesamt": "Gesamtsystem per issue",
    "zins": "Zinsstruktur: printed in the newsletter vs. computed",
    "scatter": "Stock list: relative strength vs. KUV",
}
NO_DATA = "No chart data is stored for this issue."
SECOND_KEY = "2026-23"


def universe(n: int) -> list[dict]:
    return [{"list": "700er-Liste", "list_rank": i + 1, "name": f"Titel {i + 1}", "rs": 100.0 - i,
              "ht": "", "kuv": 0.5 + i * 0.1, "kbv": 1.0} for i in range(n)]


def scatter(n: int = 24) -> dict:
    uni = universe(n)
    return {"universe": uni, "highlights": {"newsletter buy (K)": [uni[0]], "your holdings": [uni[1]],
                                            "new candidates": []}, "top_n": 10, "kuv_max": 2.0}


class IssueChartsBase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.client = TestClient(ws.make_app(self.root))
        ws.seed(self.root)
        ws.write_reports(self.root)
        self.client.post("/api/login", json={"password": ws.PASSWORD})

    def store(self) -> Store:
        return Store(self.root / "data" / "agent.db")

    def save_charts(self, run: str, key: str, figs: dict) -> None:
        store = self.store()
        try:
            chart_data.save(store, run, f"issue:{key}", figs)
        finally:
            store.close()

    def add_issue(self, key: str, issue_date: str, run: str, suggestions: bool = True) -> None:
        store = self.store()
        try:
            with store.db:
                store.db.execute("INSERT INTO issues VALUES (?,?,?,?,?,?,?)",
                                 (key, issue_date, None, "2026-05-30T08:00:00+02:00", "{}", "{}", "[]"))
            if suggestions:
                store.save_suggestions(run, f"issue:{key}", [
                    {"key": "name:eins", "name": "Eins", "action": "WATCH", "confidence": 50,
                     "isin": None, "symbol": None}])
        finally:
            store.close()

    def issue_json(self, key: str = ws.ISSUE_KEY) -> dict:
        r = self.client.get(f"/api/issues/{key}")
        self.assertEqual(r.status_code, 200)
        return r.json()

    def page(self, key: str = ws.ISSUE_KEY) -> str:
        r = self.client.get(f"/issues/{key}")
        self.assertEqual(r.status_code, 200)
        return r.text


class ChartPayloadTests(IssueChartsBase):
    def test_stored_values_come_back_unchanged(self):
        figs = ws.issue_chart_figs()
        self.save_charts(ws.ISSUE_RUN, ws.ISSUE_KEY, figs)
        charts = self.issue_json()["charts"]
        self.assertEqual(charts["gesamt"], figs["gesamt_rows"])
        self.assertEqual(charts["zins"], [{"date": d, "published": p, "computed": c}
                                          for d, p, c in figs["zins_rows"]])
        self.assertEqual(charts["scatter"], figs["scatter"])

    def test_missing_chart_data_gives_empty_and_null(self):
        self.assertEqual(self.issue_json()["charts"], {"gesamt": [], "zins": [], "scatter": None})

    def test_null_zins_values_stay_null(self):
        figs = ws.issue_chart_figs()
        figs["zins_rows"] = [("2026-05-02", None, 0.4), ("2026-05-16", 0.1, None)]
        self.save_charts(ws.ISSUE_RUN, ws.ISSUE_KEY, figs)
        self.assertEqual(self.issue_json()["charts"]["zins"],
                         [{"date": "2026-05-02", "published": None, "computed": 0.4},
                          {"date": "2026-05-16", "published": 0.1, "computed": None}])

    def test_charts_show_without_suggestions_or_analysis(self):
        # Chart data without a suggestion run: the issue scope's latest chart run is used.
        self.add_issue(SECOND_KEY, "2026-05-28", ws.ISSUE_RUN, suggestions=False)
        self.save_charts(ws.ISSUE_RUN, SECOND_KEY, ws.issue_chart_figs())
        body = self.issue_json(SECOND_KEY)
        self.assertIsNone(body["analysis"])
        self.assertEqual(len(body["charts"]["gesamt"]), 3)
        self.assertEqual(body["charts"]["scatter"]["top_n"], 10)

    def test_two_issues_on_one_date_keep_their_own_charts(self):
        self.add_issue(SECOND_KEY, ws.ISSUE_KEY_DATE, ws.ISSUE_RUN)
        first = ws.issue_chart_figs()
        second = ws.issue_chart_figs(stocks=30)
        second["gesamt_rows"] = [{"date": "2026-06-01", "score": [0, 3]}]
        second["zins_rows"] = [("2026-06-01", -0.4, -0.3)]
        self.save_charts(ws.ISSUE_RUN, ws.ISSUE_KEY, first)
        self.save_charts(ws.ISSUE_RUN, SECOND_KEY, second)
        a, b = self.issue_json()["charts"], self.issue_json(SECOND_KEY)["charts"]
        self.assertEqual(a["gesamt"], first["gesamt_rows"])
        self.assertEqual(b["gesamt"], second["gesamt_rows"])
        self.assertEqual(len(a["scatter"]["universe"]), 24)
        self.assertEqual(len(b["scatter"]["universe"]), 30)


class ThresholdTests(unittest.TestCase):
    """The report's thresholds (svgcharts): two issues with a score, two with a value, twenty stocks."""

    def test_no_data_gives_no_cards(self):
        self.assertEqual(api.issue_chart_cards({"gesamt": [], "zins": [], "scatter": None}), [])

    def test_one_scored_issue_is_not_enough_for_the_votes(self):
        charts = {"gesamt": [{"date": "2026-05-02", "score": [2, 1]}, {"date": "2026-05-16", "score": None}],
                  "zins": [], "scatter": None}
        self.assertEqual(api.issue_chart_cards(charts), [])

    def test_two_scored_issues_give_the_votes_card(self):
        charts = {"gesamt": [{"date": "2026-05-02", "score": [2, 1]}, {"date": "2026-05-16", "score": [1, 2]}],
                  "zins": [], "scatter": None}
        cards = api.issue_chart_cards(charts)
        self.assertEqual([c["kind"] for c in cards], ["gesamt"])
        self.assertEqual(cards[0]["title"], TITLES["gesamt"])
        self.assertEqual(cards[0]["data"], charts["gesamt"])

    def test_zins_needs_two_values_of_one_kind(self):
        one = {"gesamt": [], "zins": [{"date": "2026-05-02", "published": 0.3, "computed": None}], "scatter": None}
        two = {"gesamt": [], "scatter": None,
               "zins": [{"date": "2026-05-02", "published": 0.3, "computed": None},
                        {"date": "2026-05-16", "published": 0.1, "computed": None}]}
        self.assertEqual(api.issue_chart_cards(one), [])
        self.assertEqual([c["kind"] for c in api.issue_chart_cards(two)], ["zins"])

    def test_scatter_needs_twenty_stocks_with_rs_and_kuv(self):
        short = {"gesamt": [], "zins": [], "scatter": scatter(19)}
        full = {"gesamt": [], "zins": [], "scatter": scatter(20)}
        self.assertEqual(api.issue_chart_cards(short), [])
        self.assertEqual([c["kind"] for c in api.issue_chart_cards(full)], ["scatter"])

    def test_all_three_cards_keep_the_report_order(self):
        charts = {"gesamt": [{"date": "2026-05-02", "score": [2, 1]}, {"date": "2026-05-16", "score": [1, 2]}],
                  "zins": [{"date": "2026-05-02", "published": 0.3, "computed": 0.4},
                           {"date": "2026-05-16", "published": 0.1, "computed": 0.2}],
                  "scatter": scatter()}
        self.assertEqual([c["kind"] for c in api.issue_chart_cards(charts)], ["gesamt", "zins", "scatter"])


class IssuePageChartTests(IssueChartsBase):
    def test_section_and_three_titles_with_data(self):
        self.save_charts(ws.ISSUE_RUN, ws.ISSUE_KEY, ws.issue_chart_figs())
        text = self.page()
        self.assertIn("<h2>Charts</h2>", text)
        for title in TITLES.values():
            self.assertIn(title, text)
        for kind in TITLES:
            self.assertIn(f'data-chart-kind="{kind}"', text)
        self.assertIn("/static/plotly.min.js", text)
        self.assertIn("/static/charts.js", text)
        self.assertNotIn(NO_DATA, text)

    def test_no_chart_data_shows_a_note_and_the_page_loads(self):
        text = self.page()
        self.assertIn("<h2>Charts</h2>", text)
        self.assertIn(NO_DATA, text)
        self.assertNotIn("data-chart-kind", text)
        self.assertNotIn("/static/charts.js", text)

    def test_thresholds_leave_a_chart_out(self):
        figs = ws.issue_chart_figs()
        figs["gesamt_rows"] = figs["gesamt_rows"][:1]
        figs["zins_rows"] = figs["zins_rows"][:1]
        figs["scatter"] = scatter(19)
        self.save_charts(ws.ISSUE_RUN, ws.ISSUE_KEY, figs)
        text = self.page()
        for title in TITLES.values():
            self.assertNotIn(title, text)
        self.assertIn(NO_DATA, text)

    def test_charts_show_when_there_is_no_analysis(self):
        self.add_issue(SECOND_KEY, "2026-05-28", ws.ISSUE_RUN, suggestions=False)
        self.save_charts(ws.ISSUE_RUN, SECOND_KEY, ws.issue_chart_figs())
        text = self.page(SECOND_KEY)
        self.assertIn(TITLES["scatter"], text)
        self.assertIn("data-chart-kind=\"gesamt\"", text)

    def test_chart_json_cannot_break_out_of_the_attribute(self):
        figs = ws.issue_chart_figs()
        figs["scatter"]["universe"][0]["name"] = "</script><b>x</b>"
        self.save_charts(ws.ISSUE_RUN, ws.ISSUE_KEY, figs)
        text = self.page()
        self.assertNotIn("</script><b>x</b>", text)


if __name__ == "__main__":
    unittest.main()
