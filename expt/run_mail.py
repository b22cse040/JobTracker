"""Fetch mail, run the NER pipeline, and append one JSONL record per message.

Reads Gmail over IMAP using the credentials in the user-level registry
(`jobt add mail` and `jobt add mail-token`).

Usage:
    venv\\Scripts\\python.exe expt\\run_mail.py --query "in:inbox newer_than:30d" --limit 25
    venv\\Scripts\\python.exe expt\\run_mail.py --demo --out results.jsonl
"""

import argparse
import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dump import JSONResultDump
from extract import process_mail
from lifecycle import NOT_RELEVANT
from mail import IMAPService, Mail
from ner.models.decisions import create_backend
from pipeline import build_limit_pool_for
from registry import KeyringStore, SERVICE, open_registry
from settings import Settings
from test_samples import TESTS
from usage import Usage


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--query", default="in:inbox", help="Gmail-style search query")
    parser.add_argument("--limit", type=int, default=100, help="maximum messages to process")
    parser.add_argument("--out", default="results.jsonl", help="JSONL output path")
    parser.add_argument("--mailbox", default="INBOX", help="IMAP mailbox to read")
    parser.add_argument(
        "--model",
        default=None,
        help="registry model name or raw litellm id (default: the registry's default model)",
    )
    parser.add_argument("--demo", action="store_true", help="process a bundled sample instead of Gmail")
    return parser.parse_args()


def build_mail_service(args: argparse.Namespace) -> IMAPService:
    """Create the IMAP transport from the registry credentials."""
    credentials = open_registry(KeyringStore(SERVICE)).mail_credentials()
    return IMAPService(
        username=credentials.address,
        password=credentials.token,
        mailbox=args.mailbox,
    )


def is_sent_mailbox(mailbox: str) -> bool:
    """True when `mailbox` is a Sent folder, where `From` is the mailbox owner."""
    name = mailbox.strip().strip('"').casefold()
    return name.split("/")[-1] in ("sent", "sent mail")


def demo_mails() -> list[Mail]:
    return [
        Mail(
            id="demo-1",
            subject="Your application",
            sender="Northwind Systems Talent Team <talent@example.com>",
            to="you@example.com",
            text=TESTS["rel-test-2"],
        )
    ]


def print_usage(usage: Usage) -> None:
    cost = usage.cost_usd()
    print("\nUsage:")
    print(f"  requests:      {usage.requests()}")
    print(f"  input tokens:  {usage.input_tokens()}")
    print(f"  output tokens: {usage.output_tokens()}")
    print(f"  total tokens:  {usage.total_tokens()}")
    print(f"  cost:          {'$%.6f' % cost if cost is not None else 'n/a (unknown model price)'}")


async def run(args: argparse.Namespace) -> None:
    settings = Settings.from_registry(args.model)
    settings.check()
    pool = build_limit_pool_for(settings.model, settings)
    service = None
    source = iter(demo_mails())
    count = 0
    skipped = 0
    exclude_sender = is_sent_mailbox(args.mailbox)
    total_usage = Usage(per_request=[])
    dump = JSONResultDump(args.out)
    try:
        if not args.demo:
            service = build_mail_service(args)
            source = service.fetch(args.query, args.limit)
        for mail in source:
            label = mail.subject or "(no subject)"
            # A worker per mail keeps its reporter scoped to that mail's calls.
            backend = create_backend(
                model=settings.model,
                api_key=settings.api_key,
                api_base=settings.api_base,
                timeout=settings.timeout,
                pool=pool,
                name=settings.model,
            )
            try:
                record = await process_mail(mail, backend, exclude_sender=exclude_sender)
            except Exception as exc:
                print(f"failed {mail.id} ({label}): {exc}", file=sys.stderr)
                continue
            finally:
                backend.close()
            total_usage.per_request.extend(record.usage.per_request)
            if record.status == NOT_RELEVANT:
                skipped += 1
                print(f"{record.email_id}  {record.status}  skipped  {label}")
                continue
            dump.dump(record)
            count += 1
            print(
                f"{record.email_id}  {record.status}  "
                f"action={record.action_required}  name={record.name or '-'}  {label}"
            )
    finally:
        dump.close()
        if service is not None:
            service.close()

    print(f"\nwrote {count} record(s) to {args.out} (skipped {skipped} not-relevant)")
    print_usage(total_usage)


def main() -> None:
    args = parse_args()
    try:
        asyncio.run(run(args))
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
