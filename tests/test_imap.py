import sys
import unittest
from datetime import date
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mail.imap import IMAPService, to_imap_criteria

TODAY = date(2026, 11, 22)


class ToImapCriteriaTest(unittest.TestCase):
    def test_folds_mailbox_term_into_since(self):
        self.assertEqual(to_imap_criteria("in:inbox newer_than:7d", TODAY), "SINCE 15-Nov-2026")

    def test_empty_query_matches_everything(self):
        self.assertEqual(to_imap_criteria("", TODAY), "ALL")

    def test_duration_units(self):
        self.assertEqual(to_imap_criteria("older_than:2m", TODAY), "BEFORE 23-Sep-2026")
        self.assertEqual(to_imap_criteria("newer_than:1y", TODAY), "SINCE 22-Nov-2025")
        self.assertEqual(to_imap_criteria("newer_than:30", TODAY), "SINCE 23-Oct-2026")

    def test_text_fields(self):
        self.assertEqual(
            to_imap_criteria("from:recruiter@example.com", TODAY), 'FROM "recruiter@example.com"'
        )
        self.assertEqual(to_imap_criteria('subject:"your application"', TODAY), 'SUBJECT "your application"')

    def test_read_state(self):
        self.assertEqual(to_imap_criteria("is:unread", TODAY), "UNSEEN")
        self.assertEqual(to_imap_criteria("is:read", TODAY), "SEEN")

    def test_bare_words_become_text_search(self):
        self.assertEqual(to_imap_criteria("hello world", TODAY), 'TEXT "hello" TEXT "world"')

    def test_quoted_phrase_stays_one_term(self):
        self.assertEqual(to_imap_criteria('"exact phrase"', TODAY), 'TEXT "exact phrase"')

    def test_quotes_are_escaped(self):
        self.assertEqual(to_imap_criteria('subject:"a\\"b"', TODAY), 'SUBJECT "a\\"b"')

    def test_unsupported_terms_raise(self):
        for query in ("label:important", "has:attachment", "after:2026/01/01", "newer_than:"):
            with self.assertRaises(ValueError, msg=query):
                to_imap_criteria(query, TODAY)


def service() -> IMAPService:
    return IMAPService("unused@example.com", "unused")


def parse(message: EmailMessage, uid: str = "42"):
    return service().parse({"uid": uid, "raw": message.as_bytes()})


class IMAPParseTest(unittest.TestCase):
    def test_reads_headers_and_plain_body(self):
        message = EmailMessage()
        message["Subject"] = "Your application"
        message["From"] = "Recruiter <recruiter@example.com>"
        message["To"] = "you@example.com"
        message["Cc"] = "hr@example.com"
        message["Bcc"] = "archive@example.com"
        message["Date"] = "Mon, 10 Nov 2026 10:00:00 +0000"
        message.set_content("Plain body")
        message.add_alternative("<p>HTML body</p>", subtype="html")

        mail = parse(message)

        self.assertEqual(mail.id, "42")
        self.assertEqual(mail.subject, "Your application")
        self.assertEqual(mail.sender, "Recruiter <recruiter@example.com>")
        self.assertEqual(mail.to, "you@example.com")
        self.assertEqual(mail.cc, "hr@example.com")
        self.assertEqual(mail.bcc, "archive@example.com")
        self.assertEqual(mail.received_at, "Tue, 10 Nov 2026 10:00:00 +0000")
        self.assertEqual(mail.text, "Plain body")

    def test_converts_html_when_no_plain_part(self):
        message = EmailMessage()
        message["Subject"] = "Html only"
        message.set_content("<p>Hello</p><p>World</p>", subtype="html")

        self.assertEqual(parse(message).text, "Hello\n\nWorld")

    def test_skips_attachments(self):
        message = EmailMessage()
        message["Subject"] = "With attachment"
        message.set_content("Visible")
        message.add_attachment(b"binary", maintype="application", subtype="pdf", filename="a.pdf")

        self.assertEqual(parse(message).text, "Visible")

    def test_decodes_rfc2047_subject(self):
        message = EmailMessage()
        message["Subject"] = "=?UTF-8?B?SW52aXRhdGlvbg==?="
        message.set_content("Body")

        self.assertEqual(parse(message).subject, "Invitation")

    def test_missing_headers_tolerated(self):
        message = EmailMessage()
        message.set_content("Body only")

        mail = parse(message)
        self.assertEqual(mail.subject, "")
        self.assertEqual(mail.sender, "")
        self.assertEqual(mail.to, "")
        self.assertEqual(mail.cc, "")
        self.assertEqual(mail.bcc, "")
        self.assertIsNone(mail.received_at)

    def test_uid_used_as_id(self):
        message = EmailMessage()
        message.set_content("Body")

        self.assertEqual(parse(message, uid="99").id, "99")


class IMAPAuthTest(unittest.TestCase):
    def test_missing_credentials_raise_actionable_error(self):
        with self.assertRaises(ValueError) as ctx:
            IMAPService(username="", password="").authenticate()
        self.assertIn("jobt add mail-token", str(ctx.exception))

    def test_client_before_authenticate_raises(self):
        with self.assertRaises(RuntimeError):
            next(iter(service()._list_ids("in:inbox", 1)))

    def test_unreachable_host_fails_instead_of_hanging(self):
        # imaplib has no default timeout; without one this test would hang.
        svc = IMAPService("a@b.c", "x" * 16, host="10.255.255.1", port=993, timeout=0.5)
        with self.assertRaises(RuntimeError) as ctx:
            svc.authenticate()
        self.assertIn("could not connect", str(ctx.exception))

    def test_mailbox_name_is_quoted_for_select(self):
        # `[Gmail]/Sent Mail` contains a space; imaplib sends it verbatim, so the
        # transport must quote it or the server answers "Could not parse command".
        recorded = {}

        class FakeConn:
            def login(self, user, password):
                recorded["login"] = (user, password)
                return "OK", [b""]

            def select(self, mailbox, readonly=False):
                recorded["select"] = (mailbox, readonly)
                return "OK", [b"1"]

            def logout(self):
                recorded["logout"] = True

        import mail.imap as imap_module

        original = imap_module.imaplib.IMAP4_SSL
        imap_module.imaplib.IMAP4_SSL = lambda host, port, timeout=None: FakeConn()
        try:
            svc = IMAPService("me@example.com", "abcd efgh ijkl mnop", mailbox="[Gmail]/Sent Mail")
            svc.authenticate()
        finally:
            imap_module.imaplib.IMAP4_SSL = original

        self.assertEqual(recorded["select"], ('"[Gmail]/Sent Mail"', True))
        self.assertEqual(recorded["login"], ("me@example.com", "abcdefghijklmnop"))


if __name__ == "__main__":
    unittest.main()
