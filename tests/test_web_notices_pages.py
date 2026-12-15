"""The notice pop-ups of the web view (#269): the region, the acknowledge route and what it keeps. Generated data only."""
import dataclasses
import re
import unittest
from unittest import mock

from fastapi.testclient import TestClient

from boersen_agent import i18n
from boersen_agent.web import notices
from tests import notices_support as ns
from tests import web_support as ws

IDS = re.compile(r'<li class="popup[^"]*" data-id="([^"]*)"')
ENGLISH = ("Notices", "Got it", "more notices", "Near the stop", "Stop broken", "Latest run failed.",
           "Data is out of date", "Could not save this")


def ids(html):
    return IDS.findall(html)


class NoticePagesBase(unittest.TestCase):
    names = ("Alpha", "Beta", "Gamma")

    def setUp(self):
        self.addCleanup(i18n.set_lang, "en")  # a German request leaves the process language set to de
        self.root = ws.make_root()
        self.addCleanup(ws.cleanup, self.root)
        ns.seed_notices(self.root, self.names)
        self.app = ws.make_app(self.root)
        self.client = self.signed_in(self.app)
        patch = ns.today()
        patch.start()
        self.addCleanup(patch.stop)

    def signed_in(self, app):
        client = TestClient(app, follow_redirects=False)
        self.assertEqual(client.post("/api/login", json={"password": ws.PASSWORD}).status_code, 200)
        return client

    def page(self, client=None, path="/positions"):
        r = (client or self.client).get(path)
        self.assertEqual(r.status_code, 200)
        return r.text

    def csrf(self, html):
        return re.search(r'name="csrf" value="([^"]*)"', html).group(1)

    def ack(self, notice_id, html=None, next_="/stocks", client=None, **override):
        client = client or self.client
        data = {"id": notice_id, "csrf": self.csrf(html or self.page(client)), "next": next_}
        data.update(override)
        return client.post("/notices/acknowledge", data={k: v for k, v in data.items() if v is not None})

    def stored(self):
        return notices.acknowledged_ids(self.root / "data")


class RegionTests(NoticePagesBase):
    names = tuple(f"Wert {i:02d}" for i in (3, 1, 2, 9, 5, 4, 8, 7, 6, 10))  # ten notices, shown by name

    def test_every_signed_in_page_shows_the_batch_in_one_region_with_a_name(self):
        for path in ("/", "/positions", "/stocks", "/settings", "/archive", "/recommendations", "/trades"):
            with self.subTest(path=path):
                html = self.page(path=path)
                self.assertEqual(html.count('class="notices"'), 1)
                self.assertIn('aria-label="Notices"', html)
                self.assertEqual(html.count("Got it</button>"), 8)

    def test_the_limit_the_order_and_the_more_line(self):
        html = self.page()
        self.assertEqual(len(ids(html)), 8)
        names = re.findall(r'<span class="popup-text">([^<]*)</span>', html)
        self.assertEqual(names, [f"Wert {n:02d}: Near the stop" for n in (1, 2, 3, 4, 5, 6, 7, 8)])
        self.assertIn("2 more notices", html)

    def test_the_hidden_ones_appear_as_the_listed_ones_are_acknowledged(self):
        first = ids(self.page())
        self.assertEqual(len(first), 8)
        self.ack(first[0])
        again = ids(self.page())
        self.assertEqual(len(again), 8)
        self.assertNotIn(first[0], again)
        self.assertIn("1 more notices", self.page())  # the line is the one text of the ticket, whatever the count


class QuietTests(NoticePagesBase):
    names = ()

    def test_no_region_and_no_script_without_a_notice(self):
        html = self.page()
        self.assertNotIn("notices", html)
        self.assertNotIn("<script", html.split("<main")[1].split("</main>")[1])

class SignInPageTests(NoticePagesBase):
    def test_the_sign_in_page_shows_none(self):
        r = TestClient(self.app, follow_redirects=False).get("/login")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("notices", r.text)


class AcknowledgeTests(NoticePagesBase):
    def test_one_notice_is_acknowledged_and_the_others_stay(self):
        html = self.page()
        first, second, third = ids(html)
        r = self.ack(first, html)
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/stocks"))
        self.assertEqual(self.stored(), {first})
        self.assertEqual(ids(self.page()), [second, third])

    def test_next_must_be_a_path_on_this_site(self):
        html = self.page()
        for value, target in [("/stocks", "/stocks"), ("/stocks?q=a", "/stocks?q=a"), ("//evil.example", "/"),
                              ("https://evil.example", "/"), ("", "/"), (None, "/"), ("/\\evil.example", "/"),
                              ("stocks", "/"), ("/a\r\nb", "/")]:
            with self.subTest(next=value):
                r = self.ack("near-stop:N00:2026-W45", html, next_=value)
                self.assertEqual((r.status_code, r.headers["location"]), (303, target))

    def test_a_wrong_or_missing_csrf_token_is_refused_and_acknowledges_nothing(self):
        html = self.page()
        for token in ("wrong", "", None):
            with self.subTest(csrf=token):
                r = self.ack("near-stop:N00:2026-W45", html, csrf=token)
                self.assertEqual(r.status_code, 400)
                self.assertIn("This form is out of date or was not sent from this page.", r.text)
                self.assertEqual(self.stored(), set())
        self.assertEqual(len(ids(self.page())), 3)

    def test_signed_out_is_sent_to_the_sign_in_page_and_acknowledges_nothing(self):
        html = self.page()
        stranger = TestClient(self.app, follow_redirects=False)
        r = stranger.post("/notices/acknowledge", data={"id": "near-stop:N00:2026-W45", "csrf": self.csrf(html),
                                                        "next": "/"})
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/login"))
        self.assertEqual(self.stored(), set())

    def test_an_id_that_is_not_a_current_notice_is_ignored(self):
        r = self.ack("near-stop:ZZ:2026-W45")
        self.assertEqual(r.status_code, 303)
        self.assertEqual(self.stored(), set())

    def test_it_stays_hidden_in_another_session_and_after_a_restart(self):
        first = ids(self.page())[0]
        self.ack(first)
        other = self.signed_in(self.app)  # a second browser: its own session
        self.assertNotIn(first, ids(self.page(other)))
        restarted = self.signed_in(ws.make_app(self.root))  # a new app object on the same data folder
        self.assertNotIn(first, ids(self.page(restarted)))
        self.assertEqual(len(ids(self.page(restarted))), 2)

    def test_a_later_week_is_a_new_notice_that_is_shown(self):
        from boersen_agent.store import Store
        first = ids(self.page())[0]
        self.ack(first)
        self.assertEqual(first, "near-stop:N00:2026-W45")
        store = Store(self.root / "data" / "agent.db")  # the next week's run: same security, new id
        store.save_suggestions("2026-11-09", "daily", [ns.held("N00", "Alpha")])
        store.close()
        self.assertEqual(ids(self.page()), ["near-stop:N00:2026-W46"])

    def test_a_fetch_answer_is_the_new_region_without_the_acknowledged_notice(self):
        html = self.page()
        first = ids(html)[0]
        r = self.client.post("/notices/acknowledge", headers={"X-Notice-Fetch": "1"},
                             data={"id": first, "csrf": self.csrf(html), "next": "/"})
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(first, ids(r.text))
        self.assertEqual(len(ids(r.text)), 2)


NEXT = re.compile(r'name="next" value="([^"]*)"')


class NextFieldTests(NoticePagesBase):
    """#302: the hidden `next` of "Got it" is the page's own address for a GET, "/" for a POST answer."""

    def nexts(self, html):
        values = NEXT.findall(html)
        self.assertTrue(values, "no Got it form on the page")
        return set(values)

    def test_a_get_page_keeps_its_own_path_and_query(self):
        self.assertEqual(self.nexts(self.page(path="/stocks?x=1")), {"/stocks?x=1"})
        self.assertEqual(self.nexts(self.page(path="/positions")), {"/positions"})

    def test_the_review_page_after_a_valid_post_sends_next_to_the_root(self):
        r = self.client.post("/trades/record/review", data=dict(NEW_BUY, csrf=self.csrf(self.page())))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.nexts(r.text), {"/"})

    def test_the_error_page_after_an_invalid_post_sends_next_to_the_root(self):
        r = self.client.post("/trades/record/review", data=dict(NEW_BUY, quantity="x", csrf=self.csrf(self.page())))
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.nexts(r.text), {"/"})

    def test_a_settings_post_answer_sends_next_to_the_root(self):
        r = self.client.post("/settings/reset", data={"setting": "nope", "csrf": self.csrf(self.page())})
        self.assertEqual(r.status_code, 400)  # an unknown setting: the Settings page answers the POST itself
        self.assertEqual(self.nexts(r.text), {"/"})

    def test_a_successful_settings_reset_redirects_to_the_settings_page_which_sends_its_own_path(self):
        r = self.client.post("/settings/reset", data={"setting": "report.language", "csrf": self.csrf(self.page())})
        self.assertEqual((r.status_code, r.headers["location"]), (303, "/settings?notice=reset"))
        self.assertEqual(self.nexts(self.page(path="/settings?notice=reset")), {"/settings?notice=reset"})

    def test_got_it_without_script_after_a_post_answer_lands_on_the_overview_and_hides_the_notice(self):
        r = self.client.post("/trades/record/review", data=dict(NEW_BUY, csrf=self.csrf(self.page())))
        html = r.text
        first = ids(html)[0]
        ack = self.ack(first, html, next_=NEXT.search(html).group(1))
        self.assertEqual((ack.status_code, ack.headers["location"]), (303, "/"))
        self.assertEqual(self.stored(), {first})
        landed = self.client.get(ack.headers["location"])
        self.assertEqual(landed.status_code, 200)
        self.assertIn("Overview", landed.text)
        self.assertNotIn(first, ids(landed.text))


NEW_BUY = {"kind": "buy", "security": "new", "isin": "DE0000000009", "symbol": "NEU.DE", "name": "Neuwert",
           "quantity": "3", "price": "10", "currency": "EUR", "fee": "1", "date": "2026-10-02"}


class ReadOnlyFolderTests(NoticePagesBase):
    def test_the_notice_stays_and_a_short_message_shows_without_the_path(self):
        html = self.page()
        first = ids(html)[0]
        boom = RuntimeError(f"cannot write {self.root}/data/acknowledged-notices.json: Read-only file system")
        with mock.patch("boersen_agent.web.notice_pages.notices.acknowledge", side_effect=boom):
            r = self.ack(first, html)
        self.assertEqual(r.status_code, 500)
        self.assertIn("Could not save this. Try again.", r.text)
        self.assertNotIn(str(self.root), r.text)
        self.assertNotIn("Traceback", r.text)
        self.assertIn(first, ids(r.text))  # the notice is still there, with its button
        self.assertEqual(self.stored(), set())
        self.assertEqual(self.client.get("/positions").status_code, 200)  # other pages keep working

    def test_a_fetch_gets_a_plain_refusal_without_text(self):
        html = self.page()
        with mock.patch("boersen_agent.web.notice_pages.notices.acknowledge", side_effect=RuntimeError("x")):
            r = self.client.post("/notices/acknowledge", headers={"X-Notice-Fetch": "1"},
                                 data={"id": ids(html)[0], "csrf": self.csrf(html), "next": "/"})
        self.assertEqual((r.status_code, r.text), (500, ""))

    def test_a_real_read_only_file_is_handled_the_same(self):
        html = self.page()
        target = self.root / "data" / notices.FILE_NAME
        target.mkdir()  # a directory where the file should be: the replace fails like a read-only folder
        r = self.ack(ids(html)[0], html)
        self.assertEqual(r.status_code, 500)
        self.assertNotIn(str(self.root), r.text)
        self.assertIn("Could not save this. Try again.", r.text)


class EscapingTests(NoticePagesBase):
    names = ('<script>alert(1)</script> "x" & <b>',)

    def test_a_security_name_with_html_is_shown_as_text(self):
        html = self.page()
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; &#34;x&#34; &amp; &lt;b&gt;: Near the stop", html)
        self.assertEqual(len(ids(html)), 1)


class GermanTests(NoticePagesBase):
    def test_the_region_has_no_english_text_in_german(self):
        self.app.state.cfg = dataclasses.replace(self.app.state.cfg, report_language="de")
        html = self.page()
        region = html.split('<section class="notices"')[1].split("</section>")[0]
        self.assertIn('aria-label="Hinweise"', region)
        self.assertIn("Verstanden", region)
        self.assertIn("Nahe am Stopp", region)
        for text in ENGLISH:
            self.assertNotIn(text, region)

    def test_the_more_line_the_save_error_and_the_other_notice_texts_are_in_the_table(self):
        for text in (*notices.TEXT_KEYS, "Notices", "Got it", "{n} more notices", "Could not save this. Try again."):
            with self.subTest(text=text):
                self.assertIn(text, i18n.DE)
                self.assertNotEqual(i18n.DE[text], text)

    def test_the_save_error_and_the_more_line_in_german(self):
        self.app.state.cfg = dataclasses.replace(self.app.state.cfg, report_language="de")
        html = self.page()
        with mock.patch("boersen_agent.web.notice_pages.notices.acknowledge", side_effect=RuntimeError("x")):
            r = self.ack(ids(html)[0], html)
        self.assertIn("Das konnte nicht gespeichert werden. Bitte noch einmal versuchen.", r.text)
        self.assertNotIn("Could not save", r.text)


if __name__ == "__main__":
    unittest.main()
