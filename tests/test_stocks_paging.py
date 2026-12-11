"""The stocks list page (#79): search and list filter with visible labels, 50 stocks per page, bad page values,
empty states and the missing-value texts. Generated data only; each test builds its own small database."""
import re
import unittest
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from boersen_agent.store import Store
from tests import web_support as ws
from tests.test_stocks import DISPO_LIST, NEW_DATE, NEW_KEY, dispo, save_issue

DASH = '<span class="muted">–</span>'
NOT_IN_DATA = '<span class="muted">not in data</span>'


def stock_rows(count, name=lambda i: f"Stock {i:03d} AG", **kw):
    return [dispo(f"DE{i:010d}", name(i), **kw) for i in range(1, count + 1)]


class StocksPageTestCase(unittest.TestCase):
    def open_stocks(self, rows):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        ws.seed(root)
        store = Store(root / "data" / "agent.db")
        save_issue(store, NEW_KEY, NEW_DATE, rows, [])
        store.close()
        self.app = ws.make_app(root)
        self.client = TestClient(self.app)
        self.client.post("/api/login", json={"password": ws.PASSWORD})

    def page(self, query=""):
        return self.client.get(f"/stocks?{query}" if query else "/stocks").text

    @staticmethod
    def rows_in(html):
        return len(re.findall(r'<td class="c-name">', html))

    @staticmethod
    def range_text(html):
        m = re.search(r'<span class="pager-range">([^<]*)</span>', html)
        return m.group(1) if m else None

    @staticmethod
    def current_page(html):
        m = re.search(r'<span class="pager-current" aria-current="page">(\d+)</span>', html)
        return int(m.group(1)) if m else None

    @staticmethod
    def hrefs(html):
        return re.findall(r'<a href="([^"]*)"', html)


class PageSizeTests(StocksPageTestCase):
    def test_no_stocks_shows_the_plain_message_and_no_pager(self):
        self.open_stocks([])
        html = self.page()
        self.assertIn("No stock matches.", html)
        self.assertNotIn('<nav class="pager"', html)

    def test_one_stock_is_one_of_one(self):
        self.open_stocks(stock_rows(1))
        html = self.page()
        self.assertEqual(self.rows_in(html), 1)
        self.assertEqual(self.range_text(html), "1–1 of 1")
        self.assertEqual(self.current_page(html), 1)
        self.assertIn('<span class="muted">Previous</span>', html)
        self.assertIn('<span class="muted">Next</span>', html)

    def test_fifty_stocks_fit_on_one_page(self):
        self.open_stocks(stock_rows(50))
        html = self.page()
        self.assertEqual(self.rows_in(html), 50)
        self.assertEqual(self.range_text(html), "1–50 of 50")
        self.assertNotIn("page=2", html)

    def test_fifty_one_stocks_make_a_second_page(self):
        self.open_stocks(stock_rows(51))
        first = self.page()
        self.assertEqual(self.rows_in(first), 50)
        self.assertEqual(self.range_text(first), "1–50 of 51")
        self.assertIn('href="/stocks?page=2"', first)
        second = self.page("page=2")
        self.assertEqual(self.rows_in(second), 1)
        self.assertEqual(self.range_text(second), "51–51 of 51")
        self.assertEqual(self.current_page(second), 2)
        self.assertIn('href="/stocks?page=1"', second)

    def test_one_hundred_and_twenty_stocks_have_three_pages(self):
        self.open_stocks(stock_rows(120))
        self.assertEqual(self.range_text(self.page("page=3")), "101–120 of 120")
        self.assertEqual(self.rows_in(self.page("page=3")), 20)
        self.assertEqual(self.rows_in(self.page("page=2")), 50)
        self.assertIn('<span class="muted">Next</span>', self.page("page=3"))

    def test_the_page_numbers_show_gaps_for_long_lists(self):
        self.open_stocks(stock_rows(500))  # ten pages
        html = self.page("page=5")
        self.assertEqual(self.current_page(html), 5)
        self.assertIn("…", html)
        self.assertIn('href="/stocks?page=1"', html)
        self.assertIn('href="/stocks?page=10"', html)
        self.assertNotIn('href="/stocks?page=8"', html.split("…")[0])


class PagingValueTests(StocksPageTestCase):
    def setUp(self):
        super().setUp()
        self.open_stocks(stock_rows(120))

    def test_a_page_that_is_not_a_number_shows_page_one(self):
        for value in ("abc", "2.5", "", "1e3"):
            with self.subTest(page=value):
                html = self.page(f"page={value}")
                self.assertEqual(self.current_page(html), 1)
                self.assertEqual(self.range_text(html), "1–50 of 120")

    def test_a_page_below_one_shows_page_one(self):
        for value in ("0", "-3"):
            with self.subTest(page=value):
                self.assertEqual(self.current_page(self.page(f"page={value}")), 1)

    def test_a_page_above_the_last_shows_the_last(self):
        html = self.page("page=99")
        self.assertEqual(self.current_page(html), 3)
        self.assertEqual(self.range_text(html), "101–120 of 120")

    def test_the_api_ignores_paging_and_returns_every_match(self):
        body = self.client.get("/api/stocks?page=2").json()
        self.assertEqual(len(body["items"]), 120)


class SearchAndFilterWithPagingTests(StocksPageTestCase):
    def setUp(self):
        super().setUp()
        # 120 stocks; the first 51 have "Target" in the name, so a search for it has two pages
        rows = stock_rows(120, name=lambda i: f"Target {i:03d} AG" if i <= 51 else f"Other {i:03d} AG")
        rows.append(dispo("DE0000000999", "Rock & Roll AG", list="Anderes"))
        self.open_stocks(rows)

    def test_search_pages_through_its_own_matches(self):
        first = self.page("q=target")
        self.assertEqual(self.range_text(first), "1–50 of 51")
        self.assertIn('href="/stocks?q=target&amp;page=2"', first)
        second = self.page("q=target&page=2")
        self.assertEqual(self.rows_in(second), 1)
        self.assertEqual(self.range_text(second), "51–51 of 51")

    def test_next_and_numbers_keep_the_search_and_the_list(self):
        html = self.page(f"q=target&list={DISPO_LIST}")
        for href in self.hrefs(html):
            if "page=" not in href or not href.startswith("/stocks?"):
                continue
            query = parse_qs(urlsplit(href.replace("&amp;", "&")).query)
            self.assertEqual(query["q"], ["target"], href)
            self.assertEqual(query["list"], [DISPO_LIST], href)
        self.assertTrue(any("page=2" in h for h in self.hrefs(html)))

    def test_a_search_with_ampersand_and_quotes_is_escaped_in_links_and_text(self):
        html = self.page("q=Rock+%26+Roll")
        self.assertIn("Rock &amp; Roll AG", html)
        none = self.page('q=A%26B%22C')
        self.assertIn("No stocks match “A&amp;B&#34;C”", none)

    def test_a_new_search_has_no_page_field_so_it_starts_at_page_one(self):
        html = self.page("q=target&page=2")
        self.assertNotIn('name="page"', html)
        self.assertEqual(self.current_page(html), 2)  # the page given in the link itself still works

    def test_the_filter_by_list_combines_with_the_search(self):
        html = self.page("q=rock&list=Anderes")
        self.assertIn("Rock &amp; Roll AG", html)
        self.assertEqual(self.rows_in(html), 1)
        self.assertNotIn("Target", html.split("<main>")[1])


class EmptyStateTests(StocksPageTestCase):
    def setUp(self):
        super().setUp()
        self.open_stocks(stock_rows(3))

    def test_a_search_with_no_match_says_so_and_offers_clear_search(self):
        html = self.page("q=nichtda")
        self.assertIn("No stocks match “nichtda”.", html)
        self.assertIn('<a href="/stocks">Clear search</a>', html)
        self.assertNotIn('<nav class="pager"', html)

    def test_clear_search_keeps_the_list_filter(self):
        html = self.page("q=nichtda&list=Dispo")
        self.assertIn('<a href="/stocks?list=Dispo">Clear search</a>', html)

    def test_a_list_filter_with_no_match_says_so_and_offers_clear_filter(self):
        html = self.page("list=Nope")
        self.assertIn("No stocks in this list.", html)
        self.assertIn('<a href="/stocks">Clear filter</a>', html)
        self.assertNotIn("Clear search", html)


class SubtitleCountTests(StocksPageTestCase):
    def test_one_stock_is_singular(self):
        self.open_stocks(stock_rows(1))
        html = self.page()
        self.assertIn("· 1 stock</p>", html)
        self.assertNotIn("1 stocks", html)

    def test_one_match_from_a_search_is_singular(self):
        self.open_stocks(stock_rows(3))
        self.assertIn("· 1 stock</p>", self.page("q=Stock 002"))

    def test_several_stocks_are_plural(self):
        self.open_stocks(stock_rows(2))
        self.assertIn("· 2 stocks</p>", self.page())

    def test_no_issue_loaded_keeps_its_message(self):
        root = ws.make_root()
        self.addCleanup(ws.cleanup, root)
        Store(root / "data" / "agent.db").close()
        client = TestClient(ws.make_app(root))
        client.post("/api/login", json={"password": ws.PASSWORD})
        self.assertIn("No newsletter issue has been ingested yet.", client.get("/stocks").text)


class RowAndTextTests(StocksPageTestCase):
    def test_each_row_is_one_link_to_its_stock_page(self):
        self.open_stocks(stock_rows(3))
        html = self.page()
        self.assertEqual(html.count('<a href="/stocks/DE'), 3)
        self.assertEqual(self.rows_in(html), 3)

    def test_a_missing_isin_says_not_in_data_and_other_gaps_show_the_dash(self):
        rows = [dispo("", "No ISIN AG", sector=None), dispo("DE0000000002", "No Sector AG", sector="")]
        self.open_stocks(rows)
        html = self.page()
        self.assertIn(NOT_IN_DATA, html)
        self.assertGreaterEqual(html.count(DASH), 2)

    def test_the_search_fields_have_visible_labels(self):
        self.open_stocks(stock_rows(1))
        html = self.page()
        self.assertIn('<label for="stock-q">Name or ISIN</label>', html)
        self.assertIn('<label for="stock-list">List</label>', html)
        self.assertIn('id="stock-q"', html)
        self.assertIn('id="stock-list"', html)


if __name__ == "__main__":
    unittest.main()
