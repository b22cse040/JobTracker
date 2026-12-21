"""`jobt`: collect mail over a time window and record it as JSONL.

Examples
--------
Newest 50 inbox+sent messages from the last 8 days and 7 hours::

    jobt --mail inbox sent --time 8d:7h --limit 50 --result-path out.jsonl

Everything from one sender in the last 30 days::

    jobt --mail inbox sent --time 30d --from someone@example.com

Flags map to the pipeline as: `--mail` chooses folders, `--time` the window,
`--limit` the newest-N cap, `--from` a sender filter, and `--result-path` the
output file. Mail is ordered newest first across all folders before the limit
applies, so a large folder cannot crowd out a smaller one.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import sys
from datetime import datetime, timezone
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1]
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from cli.collect import Collection, apply_limit, build_query, collect
from cli.parsing import (
    TimeWindow,
    is_sent_mailbox,
    parse_duration,
    resolve_mailbox,
    split_mailboxes,
)
from cli.process import process_all
from cli.progress import Progress
from dump import JSONResultDump
from lifecycle import NOT_RELEVANT
from mail import IMAPService, Mail
from ner.models.decisions import create_backend
from pipeline import build_limit_pool_for
from registry import (
    KeyringStore,
    ModelEntry,
    Pair,
    SERVICE,
    open_registry,
    parse_pair,
    provider_of,
    validate_api_key_name,
)
from settings import DEFAULT_CONCURRENCY, Settings
from usage import Usage

DEFAULT_RESULT_PATH = "results.jsonl"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobt",
        description="Collect mail over a time window and record job-application events.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  jobt --mail inbox sent --time 8d:7h --limit 50 --result-path out.jsonl\n"
            "  jobt --mail inbox sent --time 30d --from someone@example.com\n"
        ),
    )
    parser.add_argument(
        "--mail",
        nargs="+",
        default=["inbox"],
        metavar="MAILBOX",
        help="folders to read: inbox, sent, drafts, spam, trash, starred, all, "
        "important, or an exact IMAP path (default: inbox)",
    )
    parser.add_argument(
        "--time",
        dest="window",
        default="30d",
        metavar="DURATION",
        help="how far back to look, e.g. 8d:7h, 30d, 12h (units s/m/h/d/w; default: 30d)",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=100,
        metavar="N",
        help="keep only the N most recent messages across all folders; 0 means no limit",
    )
    parser.add_argument(
        "--result-path",
        default=DEFAULT_RESULT_PATH,
        metavar="PATH",
        help=f"JSONL output file, appended to (default: {DEFAULT_RESULT_PATH})",
    )
    parser.add_argument(
        "--from",
        dest="sender",
        metavar="ADDRESS",
        help="only messages from this sender",
    )
    parser.add_argument(
        "--model",
        default=None,
        metavar="MODEL",
        help=f"registry model name or raw litellm id (default: the registry's default model)",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=None,
        metavar="N",
        help=f"max model calls in flight across the whole run (default: {DEFAULT_CONCURRENCY})",
    )
    parser.add_argument(
        "--budget",
        type=float,
        default=None,
        metavar="USD",
        help="dollar budget for the run; calls pause until the window refills (default: no cap)",
    )
    parser.add_argument(
        "--budget-window",
        default=None,
        metavar="WINDOW",
        help="window the budget resets over: minutely, hourly, daily, weekly (default: daily)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="list what would be processed without calling the model or writing output",
    )
    return parser


def services_for(mailboxes: list[str]) -> dict[str, IMAPService]:
    """Create one IMAP service per resolved mailbox, sharing registry credentials."""
    credentials = open_registry(KeyringStore(SERVICE)).mail_credentials()
    return {
        mailbox: IMAPService(
            username=credentials.address,
            password=credentials.token,
            mailbox=mailbox,
        )
        for mailbox in mailboxes
    }


def print_summary(collection: Collection, selected: list[tuple[Mail, bool]], limit: int) -> None:
    print("\nCollected:")
    for result in collection.results:
        sent = " (sent)" if is_sent_mailbox(result.mailbox) else ""
        print(
            f"  {result.mailbox}{sent}: fetched {result.fetched}, "
            f"in window {len(result.mails)}, "
            f"too old {result.out_of_window}, undated {result.undated}"
        )
    print(f"  total in window: {collection.total()}, selected: {len(selected)}"
          + ("" if limit <= 0 else f" (limit {limit})"))


def print_usage(usage: Usage) -> None:
    cost = usage.cost_usd()
    print("\nUsage:")
    print(f"  requests:      {usage.requests()}")
    print(f"  input tokens:  {usage.input_tokens()}")
    print(f"  output tokens: {usage.output_tokens()}")
    print(f"  total tokens:  {usage.total_tokens()}")
    print(f"  cost:          {'$%.6f' % cost if cost is not None else 'n/a (unknown model price)'}")


async def run(args: argparse.Namespace) -> int:
    # Flags win over the registry; anything neither mentions keeps its default.
    settings = Settings.from_registry(args.model).with_overrides(
        concurrency=args.concurrency,
        budget_usd=args.budget,
        budget_window=args.budget_window,
    )
    settings.check()

    mailboxes = [resolve_mailbox(name) for name in split_mailboxes(args.mail)]
    window = TimeWindow(parse_duration(args.window))
    query = build_query(sender=args.sender, window=window)

    services = services_for(mailboxes)
    try:
        collection = collect(mailboxes, services, query, window, args.limit)
    finally:
        for service in services.values():
            service.close()

    selected = apply_limit(collection, args.limit)
    print_summary(collection, selected, args.limit)
    print(f"  query: {query!r}")

    if not selected:
        print("\nNo messages matched.")
        return 0

    if args.dry_run:
        print("\nWould process (newest first):")
        for mail, sent in selected:
            direction = "sent" if sent else "recv"
            print(f"  [{direction}] {mail.received_at or '-'}  {mail.subject or '(no subject)'}")
        return 0

    print(f"\nProcessing {len(selected)} message(s) concurrently "
          f"(max {settings.concurrency} model calls at a time)...")

    # One pool, shared by every per-message worker: that is what makes the
    # concurrency cap and the budget global rather than per message.
    pool = build_limit_pool_for(settings.model, settings)

    def factory():
        return create_backend(
            model=settings.model,
            api_key=settings.api_key,
            api_base=settings.api_base,
            timeout=settings.timeout,
            pool=pool,
            name=settings.model,
        )

    with Progress(len(selected), disable=not sys.stderr.isatty()) as progress:
        def on_done(outcome) -> None:
            progress.advance(outcome.mail.subject or outcome.mail.id)

        outcomes = await process_all(selected, factory, on_done=on_done)
        elapsed = progress.elapsed

    total_usage = Usage(per_request=[])
    written = 0
    skipped = 0
    failed = 0
    dump = JSONResultDump(args.result_path)
    try:
        # Outcomes come back in collection order (newest first), not completion order,
        # so the output file keeps its recency ordering.
        for outcome in outcomes:
            mail = outcome.mail
            label = mail.subject or "(no subject)"
            if not outcome.ok:
                failed += 1
                print(f"failed {mail.id} ({label}): {outcome.error}", file=sys.stderr)
                continue
            record = outcome.record
            total_usage.per_request.extend(record.usage.per_request)
            if record.status == NOT_RELEVANT:
                skipped += 1
                print(f"{record.email_id}  {record.status}  skipped  {label}")
                continue
            dump.dump(record)
            written += 1
            print(
                f"{record.email_id}  {record.status}  "
                f"action={record.action_required}  name={record.name or '-'}  {label}"
            )
    finally:
        dump.close()

    print(
        f"\nwrote {written} record(s) to {args.result_path} "
        f"(skipped {skipped} not-relevant, failed {failed}) in {elapsed:.1f}s"
    )
    print_usage(total_usage)
    return 0


def build_add_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobt add",
        description="Add mail, a mail token, an API key, or a model to the registry.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  jobt add mail you@gmail.com\n"
            '  jobt add mail-token "abcd efgh ijkl mnop"\n'
            "  jobt add api-key openai=sk-...\n"
            "  jobt add api-key openai            # prompts, keeping it out of history\n"
            "  jobt add model gpt=openai/gpt-6-luna\n"
            "  jobt add model jev=typesafe/jev-latest --default\n"
        ),
    )
    sub = parser.add_subparsers(dest="what", required=True)

    mail = sub.add_parser("mail", help="register the mailbox address")
    mail.add_argument("address", metavar="ADDRESS")

    token = sub.add_parser("mail-token", help="store the 16-character app password")
    token.add_argument("token", nargs="?", metavar="TOKEN")

    api = sub.add_parser("api-key", help="store an API key in the OS keychain")
    api.add_argument("pair", metavar="NAME[=KEY]")
    api.epilog = "Omit =KEY to be prompted with getpass instead of leaking it to shell history."

    model = sub.add_parser("model", help="register a model")
    model.add_argument("pair", metavar="NAME=MODEL_ID")
    model.add_argument("--key", dest="key_name", metavar="NAME")
    model.add_argument("--api-base", dest="api_base", metavar="URL")
    model.add_argument("--default", action="store_true", help="make this the default model")
    return parser


def _open_registry():
    return open_registry(KeyringStore(SERVICE))


def _mask_token(token: str | None) -> str:
    if token is None:
        return "(not set)"
    return f"stored ({len(token)} chars)"


def _api_key_pair(raw: str) -> Pair:
    if "=" in raw:
        return parse_pair(raw)
    name = validate_api_key_name(raw)
    value = getpass.getpass(f"API key for {name!r}: ").strip()
    if not value:
        raise ValueError(f"the API key for {name!r} is empty")
    return Pair(name=name, value=value)


def run_add(args: argparse.Namespace) -> int:
    registry = _open_registry()
    if args.what == "mail":
        address = registry.set_mail(args.address)
        print(f"mail: {address}")
    elif args.what == "mail-token":
        raw = args.token
        if raw is None:
            raw = getpass.getpass("Gmail app password (16 characters): ")
        token = registry.set_mail_token(raw)
        print(f"mail token: stored in the OS keychain ({len(token)} characters)")
    elif args.what == "api-key":
        pair = _api_key_pair(args.pair)
        name = registry.set_api_key(pair.name, pair.value)
        print(f"api key {name!r}: stored in the OS keychain")
    elif args.what == "model":
        pair = parse_pair(args.pair)
        key_name = args.key_name or provider_of(pair.value)
        entry = ModelEntry(model=pair.value, key=key_name, api_base=args.api_base)
        name = registry.add_model(pair.name, entry, args.default)
        marker = " [default]" if registry.default_model_name() == name else ""
        print(f"model {name!r} -> {pair.value} (key: {key_name}){marker}")
    return 0


def build_remove_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobt remove",
        description="Remove entries from the registry.",
    )
    sub = parser.add_subparsers(dest="what", required=True)
    sub.add_parser("mail", help="forget the mailbox address")
    sub.add_parser("mail-token", help="delete the app password from the keychain")
    api = sub.add_parser("api-key", help="delete an API key from the keychain")
    api.add_argument("name", metavar="NAME")
    model = sub.add_parser("model", help="remove a registered model")
    model.add_argument("name", metavar="NAME")
    return parser


def run_remove(args: argparse.Namespace) -> int:
    registry = _open_registry()
    if args.what == "mail":
        registry.clear_mail()
        print("mail: removed")
    elif args.what == "mail-token":
        registry.clear_mail_token()
        print("mail token: removed from the OS keychain")
    elif args.what == "api-key":
        registry.remove_api_key(args.name)
        print(f"api key {args.name!r}: removed")
    elif args.what == "model":
        registry.remove_model(args.name)
        print(f"model {args.name!r}: removed")
    return 0


def build_use_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="jobt use",
        description="Choose a registry default.",
    )
    sub = parser.add_subparsers(dest="what", required=True)
    model = sub.add_parser("model", help="make a registered model the default")
    model.add_argument("name", metavar="NAME")
    return parser


def run_use(args: argparse.Namespace) -> int:
    registry = _open_registry()
    name = registry.set_default_model(args.name)
    print(f"default model: {name}")
    return 0


def run_list() -> int:
    registry = _open_registry()
    print(f"mail:          {registry.mail_address() or '(not set)'}")
    print(f"mail token:    {_mask_token(registry.mail_token())}")
    default = registry.default_model_name()
    models = registry.model_names()
    if not models:
        print("models:        (none)")
    else:
        print(f"default model: {default or '(none)'}")
        for name in models:
            entry = registry.get_model(name)
            marker = "  [default]" if name == default else ""
            base = entry.api_base or "provider default"
            print(f"  {name}: {entry.model}  key={entry.key}  base={base}{marker}")
    names = registry.api_key_names()
    print(f"api keys:      {', '.join(names) if names else '(none)'}")
    return 0


def _run_registry_command(argv: list[str]) -> int:
    command, rest = argv[0], argv[1:]
    if command == "add":
        return run_add(build_add_parser().parse_args(rest))
    if command == "list":
        if rest:
            raise ValueError("`jobt list` takes no arguments")
        return run_list()
    if command == "remove":
        return run_remove(build_remove_parser().parse_args(rest))
    if command == "use":
        return run_use(build_use_parser().parse_args(rest))
    raise ValueError(f"unknown command {command!r}")


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    try:
        if arguments and arguments[0] in ("add", "list", "remove", "use"):
            return _run_registry_command(arguments)
        parser = build_parser()
        args = parser.parse_args(arguments)
        return asyncio.run(run(args))
    except (FileNotFoundError, ValueError, RuntimeError) as exc:
        print(f"jobt: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
