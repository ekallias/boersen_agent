"""Interactive price charts in the web view (issue #11): static assets, chart data on the pages."""
import unittest

from fastapi.testclient import TestClient

from tests import web_support as ws


def brief_action(dates, averages=None):
    data = {"key": "DE0000000001", "name": "Beispiel AG", "closes": [10.0, 10.5, 11.0],
            "stops": [9.0, 9.0, 9.5], "dates": dates, "today": 11.2, "caption": "Testbeschriftung"}
    if averages is not None:  # as the agent stores them (pricechart.window_averages), generated values
        data["averages"] = averages
    return {"kind": "brief_action", "key": "DE0000000001", "position": 0, "data": data}


class ChartTestCase(unittest.TestCase):
    def setUp(self):
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        self.client = TestClient(ws.make_app(self.root))
        ws.seed(self.root)
        ws.write_reports(self.root)
        self.client.post("/login", data={"password": ws.PASSWORD})

    def set_chart(self, dates):
        from boersen_agent.store import Store
        store = Store(self.root / "data" / "agent.db")
        store.save_chart_inputs(ws.DAILY_DATE, "daily", [brief_action(dates)])
        store.close()


class StaticAssetTests(ChartTestCase):
    def test_plotly_is_served_locally(self):
        r = self.client.get("/static/plotly.min.js")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.headers["content-type"], "application/javascript")
        self.assertIn("Plotly", r.text)

    def test_chart_script_is_served(self):
        r = self.client.get("/static/charts.js")
        self.assertEqual(r.status_code, 200)
        self.assertIn("data-series", r.text)

    def test_unknown_static_names_are_404(self):
        self.assertEqual(self.client.get("/static/../../config.toml").status_code, 404)
        self.assertEqual(self.client.get("/static/other.js").status_code, 404)

    def test_static_assets_need_no_session(self):
        fresh = TestClient(ws.make_app(self.root))
        self.assertEqual(fresh.get("/static/charts.js").status_code, 200)


class DailyChartTests(ChartTestCase):
    def test_daily_page_embeds_series_and_scripts(self):
        self.set_chart([ws.DAILY_DATE, "2026-11-04", "2026-11-03"])
        r = self.client.get(f"/daily/{ws.DAILY_DATE}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Price charts", r.text)
        self.assertIn("data-series=", r.text)
        self.assertIn('"closes": [10.0, 10.5, 11.0]', r.text)
        self.assertIn("/static/plotly.min.js", r.text)
        self.assertIn("/static/charts.js", r.text)

    def test_null_dates_still_render_a_chart(self):
        self.set_chart(None)
        r = self.client.get(f"/daily/{ws.DAILY_DATE}")
        self.assertEqual(r.status_code, 200)
        self.assertIn("data-series=", r.text)
        self.assertIn('"dates": null', r.text)

    def test_page_without_chart_data_has_no_chart_section(self):
        r = self.client.get(f"/daily/{ws.DAILY_DATE}")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("Price charts", r.text)
        self.assertNotIn("/static/charts.js", r.text)

    def test_series_json_cannot_break_out_of_the_attribute(self):
        self.set_chart(["</script><b>x</b>", "2026-11-04", "2026-11-03"])
        r = self.client.get(f"/daily/{ws.DAILY_DATE}")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("</script><b>x</b>", r.text)


if __name__ == "__main__":
    unittest.main()
