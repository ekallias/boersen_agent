"""The sign-in page (#80): the wrong-password and too-many-attempts messages, the signed-out notice, and the markup
that links each message to its field. Generated data only; no change to password checks or sessions."""
from boersen_agent.web import auth
from tests import web_support as ws
from tests.test_api import ApiTestCase

NOTICE = "You are signed out."
WRONG = "That password did not work. Try again."
TOO_MANY = "Too many failed sign-ins. Try again in 10 minutes."


class LoginPageTests(ApiTestCase):
    def test_a_normal_visit_shows_no_signed_out_notice(self):
        self.assertNotIn(NOTICE, self.client.get("/login").text)

    def test_after_sign_out_the_notice_is_shown(self):
        self.client.post("/login", data={"password": ws.PASSWORD})
        r = self.client.post("/logout", follow_redirects=True)
        self.assertEqual(str(r.url).rsplit("/", 1)[-1], "login?signed_out=1")
        self.assertIn(NOTICE, r.text)

    def test_wrong_password_marks_the_field_and_links_the_message(self):
        r = self.client.post("/login", data={"password": "wrong"})
        self.assertEqual(r.status_code, 401)
        self.assertIn('autocomplete="current-password"', r.text)
        self.assertIn('aria-invalid="true"', r.text)
        self.assertIn('aria-describedby="password-error"', r.text)
        self.assertIn(f'<p id="password-error" class="field-error">{WRONG}</p>', r.text)
        self.assertNotIn(NOTICE, r.text)

    def test_too_many_attempts_show_the_existing_message_in_the_same_place(self):
        for _ in range(auth.MAX_FAILURES):
            self.assertEqual(self.client.post("/login", data={"password": "wrong"}).status_code, 401)
        r = self.client.post("/login", data={"password": "wrong"})
        self.assertEqual(r.status_code, 429)
        self.assertIn(f'<p id="password-error" class="field-error">{TOO_MANY}</p>', r.text)
        self.assertIn('aria-describedby="password-error"', r.text)
        self.assertNotIn('aria-invalid="true"', r.text)  # the field is not marked wrong for a blocked address

    def test_the_json_api_keeps_its_own_wrong_password_message(self):
        r = self.client.post("/api/login", json={"password": "wrong"})
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r.json()["message"], "Wrong password.")
