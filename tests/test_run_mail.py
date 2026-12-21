import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "expt"))

import run_mail


class SentinelMailboxTest(unittest.TestCase):
    def test_recognizes_sent_folders(self):
        for name in ("[Gmail]/Sent Mail", '"Sent"', "Sent", "sent mail", "[Gmail]/Sent"):
            self.assertTrue(run_mail.is_sent_mailbox(name), name)

    def test_other_mailboxes_are_not_sent(self):
        for name in ("INBOX", "[Gmail]/All Mail", "[Gmail]/Drafts", '"[Gmail]/Trash"', "Sentimental"):
            self.assertFalse(run_mail.is_sent_mailbox(name), name)


if __name__ == "__main__":
    unittest.main()
