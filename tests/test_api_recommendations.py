"""GET /api/recommendations (#285): session, filters, errors. Generated data only."""
import re
from pathlib import Path

from tests.test_api import ApiTestCase
from tests.test_recommendations import LIST_EU, NEW_DATE, NEW_KEY, seed

DOC = (Path(__file__).resolve().parents[1] / "docs" / "api-contract.md").read_text(encoding="utf-8")
AGENT_KEYS = {"key", "call_key", "name", "isin", "sector", "lists", "action", "confidence", "held", "newsletter_rec",
              "rs", "global_rank", "ht", "kuv", "kbv", "stop", "price", "dist_to_stop_pct", "verification",
              "reasons"}
SCREEN_KEYS = {"key", "name", "isin", "sector", "lists", "basis", "held", "rs", "global_rank", "ht", "kuv", "kbv",
               "stop"}
TOP_KEYS = {"issue", "run_date", "basis", "q", "list", "source", "list_options", "counts", "agent", "screen"}


class RecommendationsApiTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        seed(self.root / "data")

    def test_needs_a_session(self):
        self.assert_error(self.client.get("/api/recommendations"), 401, "unauthorized")

    def test_shape_with_a_session(self):
        self.login()
        r = self.client.get("/api/recommendations")
        self.assertEqual(r.status_code, 200, r.text)
        body = r.json()
        self.assertEqual(set(body), TOP_KEYS)
        self.assertEqual(body["issue"]["key"], NEW_KEY)
        self.assertEqual(body["issue"]["date"], NEW_DATE)
        self.assertIsInstance(body["issue"]["age_days"], int)
        self.assertEqual(body["counts"], {"agent": 4, "screen": 4})
        for item in body["agent"]:
            self.assertEqual(set(item), AGENT_KEYS)
        for item in body["screen"]:
            self.assertEqual(set(item), SCREEN_KEYS)

    def test_no_issue_is_200_with_empty_lists(self):
        root = self.root / "data"
        (root / "agent.db").unlink()
        self.login()
        body = self.client.get("/api/recommendations").json()
        self.assertEqual((body["issue"], body["agent"], body["screen"]), (None, [], []))

    def test_filters_through_the_query_string(self):
        self.login()
        body = self.client.get(f"/api/recommendations?q=alpha&list={LIST_EU}&source=agent").json()
        self.assertEqual([i["name"] for i in body["agent"]], ["Alpha AG"])
        self.assertEqual((body["q"], body["list"], body["source"]), ("alpha", LIST_EU, "agent"))
        body = self.client.get("/api/recommendations?source=screen").json()
        self.assertEqual((body["agent"], len(body["screen"])), ([], 4))
        body = self.client.get("/api/recommendations?list=Nope").json()
        self.assertEqual(body["counts"], {"agent": 0, "screen": 0})

    def test_a_bad_source_is_400(self):
        self.login()
        self.assert_error(self.client.get("/api/recommendations?source=other"), 400, "bad_request")

    def test_the_settings_values_change_the_list(self):
        self.login()
        before = self.client.get("/api/recommendations").json()["counts"]["screen"]
        self.client.app.state.cfg = _with_rules(self.client.app.state.cfg, candidate_top_n=1)
        after = self.client.get("/api/recommendations").json()["counts"]["screen"]
        self.assertLess(after, before)


def _with_rules(cfg, **rules):
    from boersen_agent import config
    return config.with_settings(cfg, {f"rules.{k}": v for k, v in rules.items()})


class RecommendationsContractTests(ApiTestCase):
    def test_the_route_and_its_fields_are_in_the_contract(self):
        self.assertIn("### `GET /api/recommendations?q=&list=&source=`", DOC)
        section = DOC.split("### `GET /api/recommendations", 1)[1].split("### `GET /api/stocks/{key}`", 1)[0]
        for word in sorted(AGENT_KEYS | SCREEN_KEYS | TOP_KEYS | {"newsletter_k", "criteria", "age_days",
                                                                  "candidate_top_n", "kuv_normal_max", "kbv_fair_max"}):
            self.assertRegex(section, rf"\b{re.escape(word)}\b", word)
