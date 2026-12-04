"""E-mail delivery: daily brief as PDF attachment or HTML body; config validation. SMTP is mocked."""
import os
import tempfile
import unittest
from email import policy
from email.parser import BytesParser
from pathlib import Path
from unittest import mock

from boersen_agent import config, mailer

TITLE = "Börsen-Agent Tagesbrief 2026-11-05"
HTML = "<html><body><h1>Tagesbrief</h1><p>Kurs 12,34 €</p></body></html>"

EMAIL_TOML = """
[email]
enabled = true
smtp_host = "smtp.test"
smtp_port = 587
user = "bot@test.invalid"
from = "bot@test.invalid"
to = ["reader@test.invalid"]
password_env = "TEST_SMTP_PASSWORD"
{extra}
"""


def load_email(tmp: Path, extra: str = "") -> config.Config:
    path = tmp / "config.toml"
    path.write_text(EMAIL_TOML.format(extra=extra), encoding="utf-8")
    with mock.patch.dict(os.environ, {"TEST_SMTP_PASSWORD": "not-a-secret"}):
        return config.load(path)


class MailerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.pdf = self.root / "2026-11-05_daily-brief.pdf"
        self.pdf.write_bytes(b"%PDF-1.4 fake")
        self.html = self.root / "2026-11-05_daily-brief.html"
        self.html.write_text(HTML, encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def sent_message(self, send):
        """Run send() against a mocked SMTP server and return the EmailMessage that was sent."""
        with mock.patch.object(mailer.smtplib, "SMTP") as smtp:
            server = smtp.return_value
            send()
        smtp.assert_called_once_with("smtp.test", 587, timeout=60)
        server.starttls.assert_called_once()
        server.login.assert_called_once_with("bot@test.invalid", "not-a-secret")
        server.send_message.assert_called_once()
        raw = server.send_message.call_args.args[0].as_bytes()
        return BytesParser(policy=policy.default).parsebytes(raw)

    def test_pdf_mode_attaches_pdf_and_has_no_html_part(self):
        cfg = load_email(self.root)
        self.assertEqual(cfg.email_daily_format, "pdf")
        msg = self.sent_message(lambda: mailer.send_report(cfg, self.pdf, TITLE, html=self.html))
        self.assertEqual(msg["Subject"], TITLE)
        self.assertEqual(msg.get_content_type(), "multipart/mixed")
        attachments = list(msg.iter_attachments())
        self.assertEqual([a.get_content_type() for a in attachments], ["application/pdf"])
        self.assertEqual(attachments[0].get_filename(), self.pdf.name)
        self.assertNotIn("text/html", [p.get_content_type() for p in msg.walk()])

    def test_html_mode_sends_html_body_without_attachment(self):
        cfg = load_email(self.root, 'daily_format = "html"')
        msg = self.sent_message(lambda: mailer.send_report(cfg, self.pdf, TITLE, html=self.html))
        self.assertEqual(msg["Subject"], TITLE)
        self.assertEqual(msg.get_content_type(), "multipart/alternative")
        self.assertEqual(list(msg.iter_attachments()), [])
        parts = {p.get_content_type(): p for p in msg.iter_parts()}
        self.assertEqual(set(parts), {"text/plain", "text/html"})
        self.assertIn(TITLE, parts["text/plain"].get_content())
        self.assertIn("Kurs 12,34 €", parts["text/html"].get_content())

    def test_html_mode_weekly_report_still_sends_pdf(self):
        # weekly reports pass no html file, so daily_format = "html" must not change them
        cfg = load_email(self.root, 'daily_format = "html"')
        msg = self.sent_message(lambda: mailer.send_report(cfg, self.pdf, TITLE))
        self.assertEqual([a.get_content_type() for a in msg.iter_attachments()], ["application/pdf"])
        self.assertNotIn("text/html", [p.get_content_type() for p in msg.walk()])

    def test_send_html_builds_the_same_envelope(self):
        cfg = load_email(self.root)
        msg = self.sent_message(lambda: mailer.send_html(cfg, HTML, TITLE))
        self.assertEqual(msg["From"], "bot@test.invalid")
        self.assertEqual(msg["To"], "reader@test.invalid")
        self.assertEqual(msg.get_content_type(), "multipart/alternative")

    def test_missing_settings_fail_before_connecting(self):
        cfg = load_email(self.root, 'daily_format = "html"')
        cfg.smtp_password = None
        with mock.patch.object(mailer.smtplib, "SMTP") as smtp:
            with self.assertRaisesRegex(ValueError, "password missing"):
                mailer.send_report(cfg, self.pdf, TITLE, html=self.html)
            with self.assertRaisesRegex(ValueError, "password missing"):
                mailer.send_html(cfg, HTML, TITLE)
        smtp.assert_not_called()


class DailyFormatConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_default_is_pdf(self):
        self.assertEqual(load_email(self.root).email_daily_format, "pdf")

    def test_html_is_accepted(self):
        self.assertEqual(load_email(self.root, 'daily_format = "html"').email_daily_format, "html")

    def test_pdf_is_accepted_explicitly(self):
        self.assertEqual(load_email(self.root, 'daily_format = "pdf"').email_daily_format, "pdf")

    def test_invalid_values_fail_clearly(self):
        for bad in ('"HTML"', '"text"', '""', "true", "1"):
            with self.subTest(value=bad):
                with self.assertRaisesRegex(ValueError, "email.daily_format must be"):
                    load_email(self.root, f"daily_format = {bad}")

    def test_invalid_value_fails_even_when_e_mail_is_disabled(self):
        path = self.root / "config.toml"
        path.write_text('[email]\nenabled = false\ndaily_format = "docx"\n', encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "email.daily_format must be"):
            config.load(path)


if __name__ == "__main__":
    unittest.main()
