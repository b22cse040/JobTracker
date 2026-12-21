import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from extract import to_record
from lifecycle import APPLIED, NOT_RELEVANT
from mail import Mail
from ner.model import Entity, Result
from usage import RequestUsage, Usage


def mail() -> Mail:
    return Mail(
        id="mail-1",
        subject="Your application",
        sender="Recruiter <recruiter@example.com>",
        to="you@example.com",
        text="text",
    )


def sent_mail() -> Mail:
    """A message read from a Sent folder: `From` is the mailbox owner."""
    return Mail(
        id="mail-2",
        subject="Re: Application - AI Engineer",
        sender="Avery Quinn Chen <avery@example.com>",
        to="dana@example.com",
        text="text",
    )


def result(entities: list[Entity], status: str = APPLIED) -> Result:
    return Result(
        text="text",
        entities=entities,
        trace=[],
        usage=Usage(per_request=[]),
        status=status,
    )


def entity(text: str, label: str, start: int, score: float) -> Entity:
    return Entity(
        text=text,
        label=label,
        start=start,
        end=start + len(text),
        score=score,
        source="window",
    )


class ToRecordTest(unittest.TestCase):
    def test_picks_the_highest_scoring_person(self):
        entities = [
            entity("Avery Chen", "person", 0, 0.6),
            entity("Morgan Ellis", "person", 10, 0.9),
        ]
        usage = Usage(per_request=[RequestUsage("jev-latest", 1000, 0)])
        record = to_record(mail(), result(entities), 42.0, usage)

        self.assertEqual(record.email_id, "mail-1")
        self.assertEqual(record.name, "Morgan Ellis")
        self.assertEqual(record.status, APPLIED)
        self.assertFalse(record.action_required)
        self.assertEqual(record.processed_at, 42.0)
        self.assertEqual(record.text, "text")
        self.assertEqual(
            record.usage.summary(),
            {"requests": 1, "input_tokens": 1000, "output_tokens": 0, "total_tokens": 1000},
        )

    def test_dedupes_organizations_and_roles_in_order(self):
        entities = [
            entity("Northwind", "organization", 0, 0.9),
            entity("Data Analyst", "role", 5, 0.9),
            entity("Northwind", "organization", 30, 0.8),
            entity("Contoso", "organization", 40, 0.9),
            entity("Data Analyst", "role", 50, 0.8),
        ]
        record = to_record(mail(), result(entities), 1.0, Usage(per_request=[]))

        self.assertEqual(record.organizations, ["Northwind", "Contoso"])
        self.assertEqual(record.roles, ["Data Analyst"])

    def test_irrelevant_mail_has_empty_fields(self):
        record = to_record(mail(), result([], NOT_RELEVANT), 7.0, Usage(per_request=[]))

        self.assertIsNone(record.name)
        self.assertEqual(record.organizations, [])
        self.assertEqual(record.roles, [])
        self.assertEqual(record.status, NOT_RELEVANT)

    def test_earlier_person_breaks_a_score_tie(self):
        entities = [
            entity("Avery Chen", "person", 0, 0.8),
            entity("Morgan Ellis", "person", 10, 0.8),
        ]
        record = to_record(mail(), result(entities), 1.0, Usage(per_request=[]))
        self.assertEqual(record.name, "Avery Chen")

    def test_sender_kept_by_default(self):
        sent = sent_mail()
        entities = [
            entity("Avery Quinn Chen", "person", 0, 0.99),
            entity("Dana Whitfield", "person", 20, 0.70),
        ]
        record = to_record(sent, result(entities), 1.0, Usage(per_request=[]))

        self.assertEqual(record.name, "Avery Quinn Chen")

    def test_sent_mail_excludes_the_sender(self):
        sent = sent_mail()
        entities = [
            entity("Avery Quinn Chen", "person", 0, 0.99),
            entity("Dana Whitfield", "person", 20, 0.70),
        ]
        record = to_record(sent, result(entities), 1.0, Usage(per_request=[]), exclude_sender=True)

        self.assertEqual(record.name, "Dana Whitfield")

    def test_sender_match_ignores_case_and_spacing(self):
        sent = sent_mail()
        entities = [
            entity("  avery   quinn chen ", "person", 0, 0.99),
            entity("Dana Whitfield", "person", 20, 0.70),
        ]
        record = to_record(sent, result(entities), 1.0, Usage(per_request=[]), exclude_sender=True)

        self.assertEqual(record.name, "Dana Whitfield")

    def test_sender_only_entity_leaves_name_none(self):
        sent = sent_mail()
        entities = [entity("Avery Quinn Chen", "person", 0, 0.99)]
        record = to_record(sent, result(entities), 1.0, Usage(per_request=[]), exclude_sender=True)

        self.assertIsNone(record.name)

    def test_excludes_a_shortened_variant_of_the_sender(self):
        sent = sent_mail()
        entities = [
            entity("Avery Quinn Chen", "person", 0, 0.99),
            entity("Avery Chen", "person", 40, 0.97),
            entity("Dana Whitfield", "person", 20, 0.70),
        ]
        record = to_record(sent, result(entities), 1.0, Usage(per_request=[]), exclude_sender=True)

        self.assertEqual(record.name, "Dana Whitfield")

    def test_excludes_the_sender_email_local_part(self):
        sent = sent_mail()
        entities = [
            entity("Avery Quinn Chen", "person", 0, 0.99),
            entity("avery", "person", 40, 0.50),
            entity("Dana Whitfield", "person", 20, 0.70),
        ]
        record = to_record(sent, result(entities), 1.0, Usage(per_request=[]), exclude_sender=True)

        self.assertEqual(record.name, "Dana Whitfield")

    def test_keeps_a_correspondent_sharing_one_name_token(self):
        sent = sent_mail()
        entities = [entity("Avery Patel", "person", 0, 0.99)]
        record = to_record(sent, result(entities), 1.0, Usage(per_request=[]), exclude_sender=True)

        self.assertEqual(record.name, "Avery Patel")

    def test_excluding_sender_does_not_affect_organizations(self):
        sent = sent_mail()
        entities = [
            entity("Avery Quinn Chen", "person", 0, 0.99),
            entity("Meridian Labs", "organization", 20, 0.90),
        ]
        record = to_record(sent, result(entities), 1.0, Usage(per_request=[]), exclude_sender=True)

        self.assertIsNone(record.name)
        self.assertEqual(record.organizations, ["Meridian Labs"])


if __name__ == "__main__":
    unittest.main()
