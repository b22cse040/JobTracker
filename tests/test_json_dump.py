import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from dump import JSONResultDump, MailResult
from lifecycle import APPLIED
from usage import RequestUsage, Usage

FIELDS = [
    "email_id",
    "name",
    "organizations",
    "roles",
    "status",
    "action_required",
    "processed_at",
    "text",
    "usage",
]


def record(email_id: str, name: str | None, status: str, processed_at: float) -> MailResult:
    return MailResult(
        email_id=email_id,
        name=name,
        organizations=["Northwind Systems"],
        roles=["Data Analyst"],
        status=status,
        action_required=False,
        processed_at=processed_at,
        text=f"Body of {email_id}",
        usage=Usage(per_request=[RequestUsage("jev-latest", 500, 100)]),
    )


class JSONResultDumpTest(unittest.TestCase):
    def test_writes_one_json_object_per_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "results.jsonl"
            with JSONResultDump(path) as dump:
                dump.dump(record("e1", "Avery Chen", APPLIED, 1.5))
                dump.dump_many([record("e2", None, "Interview", 2.5)])

            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 2)
            first = json.loads(lines[0])
            self.assertEqual(list(first), FIELDS)
            self.assertEqual(first["email_id"], "e1")
            self.assertEqual(first["name"], "Avery Chen")
            self.assertEqual(first["status"], APPLIED)
            self.assertFalse(first["action_required"])
            self.assertEqual(first["roles"], ["Data Analyst"])
            self.assertEqual(first["text"], "Body of e1")
            self.assertEqual(
                first["usage"],
                {"requests": 1, "input_tokens": 500, "output_tokens": 100, "total_tokens": 600},
            )
            self.assertIsNone(json.loads(lines[1])["name"])

    def test_appends_to_an_existing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "results.jsonl"
            with JSONResultDump(path) as dump:
                dump.dump(record("e1", "A", APPLIED, 1.0))
            with JSONResultDump(path) as dump:
                dump.dump(record("e2", "B", "Interview", 2.0))

            ids = [json.loads(line)["email_id"] for line in path.read_text(encoding="utf-8").splitlines()]
            self.assertEqual(ids, ["e1", "e2"])


if __name__ == "__main__":
    unittest.main()
