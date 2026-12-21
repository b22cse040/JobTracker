"""Compare one call of each method on the same mail: relevance, then status.

Each target makes the **same two questions** and nothing else:

  1. is this mail relevant to a job application?
  2. if it is, which lifecycle status does it have?

That is the whole comparison — no segmentation, no entity nomination, no
verification. Those belong to NER, which makes many calls per mail by design and
would swamp a comparison of the two APIs.

The three targets answer those two questions differently:

  1. GPT-6-Luna (Generative)   one chat completion returning JSON
  2. GPT-6-Luna (Decisions)    typed `choice` questions
  3. TypeSafe Jev (Decisions)  typed `choice` questions

Relevance is asked first; the status question is only asked when the mail is
relevant, exactly as the product does. So a mail costs the target 1 request when
irrelevant and 2 when relevant.

Usage:
    venv\\Scripts\\python.exe expt\\compare.py
    venv\\Scripts\\python.exe expt\\compare.py --mail inbox --time 30d --limit 40
    venv\\Scripts\\python.exe expt\\compare.py --mail inbox --time 30d --limit 40 --append
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import matplotlib

matplotlib.use("Agg")  # headless: write files, never open a window

import matplotlib.pyplot as plt

from expt import raw
from mail import Mail
from pipeline import build_limit_pool_for
from registry import KeyringStore, SERVICE, open_registry
from settings import Settings
from usage import Usage, price_for

PLOT_DIR = ROOT / "plots"
DATA_PATH = PLOT_DIR / "comparison.json"
CHART_PATH = PLOT_DIR / "comparison.png"

RELEVANCE_INSTRUCTION = (
    "Is the passage above related to a job application, such as an employer or "
    "recruiter contacting the applicant about a role they applied to?"
)
RELEVANCE_CRITERIA = {
    "relevant": "An employer or recruiter message about a job application.",
    "irrelevant": "A newsletter, job alert, advertisement, or unrelated mail.",
}

STATUS_INSTRUCTION = (
    "The passage above is one email. Which single status best describes where it "
    "belongs in a job application? Choose the most specific status that applies."
)
STATUS_CRITERIA = {
    "Applied": "An application confirmation: the employer acknowledges it received the application.",
    "Assessment": "A take-home assignment, online test, coding challenge or case study.",
    "Interview": "An interview invitation, scheduling request, or progression to an interview.",
    "Communication": "Any other employer or recruiter message to note or act on.",
    "Rejection": "The application was rejected or the company is not moving forward.",
    "Offer": "A job offer, compensation details, background check, or contract.",
    "Not-Relevant": "A newsletter, job alert, advertisement, marketing, or unrelated message.",
}


@dataclass(frozen=True)
class Target:
    label: str
    model: str
    method: str  # "decision" or "generative"

    @property
    def provider(self) -> str:
        return self.model.split("/", 1)[0] if "/" in self.model else self.model


@dataclass
class Prediction:
    """One target's answer for one mail: the two labels, and nothing else."""

    mail_id: str
    is_relevant: bool
    status: str | None


@dataclass
class Result:
    target: Target
    seconds: float = 0.0
    runs: int = 0
    usage: Usage = field(default_factory=lambda: Usage(per_request=[]))
    mailed: int = 0       # mails processed
    statuses: int = 0     # status questions asked (relevant mails only)
    predictions: list[Prediction] = field(default_factory=list)
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.error is None

    @property
    def cost(self) -> float | None:
        return self.usage.cost_usd()


TARGETS = (
    Target("GPT-6-Luna\n(Decisions)", "openai/gpt-6-luna", "decision"),
    Target("TypeSafe Jev\n(Decisions)", "typesafe/jev-latest", "decision"),
)

# The generative row is off by default: the comparison of record is between the
# two decision backends. Pass --with-generative to include it.
GENERATIVE_TARGET = Target("GPT-6-Luna\n(Generative)", "openai/gpt-6-luna", "generative")

FACTORIES = {"decision": raw.create_decision, "generative": raw.create_generative}


def key_for(provider: str) -> str | None:
    """The API key the registry holds under `provider`'s name."""
    return open_registry(KeyringStore(SERVICE)).get_api_key(provider)


def collect_texts(args: argparse.Namespace) -> tuple[list[Mail], str]:
    """The mails every target runs on, plus a label describing where they came from.

    Mail is fetched once and reused for all three targets, so the comparison is
    always on identical input. Whole `Mail` objects are returned (not just text)
    so every prediction can be keyed back to the message it came from for scoring.
    """
    if not args.mail:
        from main import TEXT

        return [Mail(id="sample", subject="bundled sample", sender="", text=TEXT)], "bundled sample"

    from cli.collect import apply_limit, build_query, collect
    from cli.main import services_for
    from cli.parsing import TimeWindow, parse_duration, resolve_mailbox, split_mailboxes

    mailboxes = [resolve_mailbox(name) for name in split_mailboxes(args.mail)]
    window = TimeWindow(parse_duration(args.window))
    query = build_query(window=window)

    services = services_for(mailboxes)
    try:
        collection = collect(mailboxes, services, query, window, args.limit)
    finally:
        for service in services.values():
            service.close()

    selected = apply_limit(collection, args.limit)
    mails = [mail for mail, _ in selected if mail.text.strip()]
    return mails, f"{len(mails)} mail(s) from {', '.join(mailboxes)} over {args.window}"


async def classify(backend, text: str) -> tuple[bool, str | None]:
    """Ask relevance, then status only when relevant: at most two calls."""
    relevance = (
        await backend.choose_many(text, [RELEVANCE_INSTRUCTION], RELEVANCE_CRITERIA)
    )[0]
    if max(relevance, key=relevance.get) != "relevant":
        return False, None

    status = (await backend.choose_many(text, [STATUS_INSTRUCTION], STATUS_CRITERIA))[0]
    return True, max(status, key=status.get)


async def measure(
    target: Target, settings: Settings, mails: list[Mail], runs: int = 1
) -> Result:
    """Run `classify` over every mail and keep the median total time.

    Per-mail predictions are recorded on the last pass so `metrics.py` can score
    them against the hand-labelled ground truth. Usage is accumulated per call
    from the backend's request list, which is cumulative — so it is diffed per
    mail rather than summed outright, or every earlier mail would be counted again.
    """
    result = Result(target=target)
    key = key_for(target.provider)
    if not key:
        result.error = f"no API key named {target.provider!r}"
        return result

    pool_settings = settings.with_overrides(api_key=key)
    timings: list[float] = []

    for _ in range(max(runs, 1)):
        pool = build_limit_pool_for(target.model, pool_settings)
        backend = FACTORIES[target.method](
            model=target.model,
            api_key=key,
            api_base=settings.api_base,
            timeout=settings.timeout,
            pool=pool,
            name=target.label,
        )
        total = Usage(per_request=[])
        statuses = 0
        predictions: list[Prediction] = []
        started = time.monotonic()
        try:
            for mail in mails:
                before = len(backend.usage.per_request)
                relevant, status = await classify(backend, mail.text)
                total.per_request.extend(backend.usage.per_request[before:])
                statuses += int(relevant)
                predictions.append(Prediction(mail_id=mail.id, is_relevant=relevant, status=status))
        except Exception as exc:  # noqa: BLE001 - one target failing must not stop the rest
            timings.append(time.monotonic() - started)
            result.error = f"{type(exc).__name__}: {exc}"
            break
        else:
            timings.append(time.monotonic() - started)
            result.usage = total
            result.mailed = len(mails)
            result.statuses = statuses
            result.predictions = predictions
            result.error = None
        finally:
            backend.close()

    if timings:
        result.seconds = statistics.median(timings)
        result.runs = len(timings)
    return result


def price_line(target: Target) -> str:
    """Rates the method is billed at.

    A Decisions call bills input only: the API returns typed answers, not text, so
    its usage carries zero output tokens and the model's output rate never applies.
    """
    price = price_for(target.model)
    if price is None:
        return "price unknown"

    input_rate = f"${price[0] * 1e6:g}/1M in"
    if target.method == "decision":
        return f"{input_rate}, output not billed"
    return f"{input_rate}, ${price[1] * 1e6:g}/1M out"


def label_of(target: Target) -> str:
    """One canonical label form, used for the chart, the JSON and lookups."""
    return target.label.replace("\n", " ")


def describe(result: Result) -> None:
    target = result.target
    print(f"\n{label_of(target)}")
    print(f"  model:    {target.model} ({target.method})")
    if not result.ok:
        print(f"  skipped:  {result.error}")
        return
    cost = result.cost
    per_mail = result.usage.requests() / max(result.mailed, 1)
    print(f"  time:     {result.seconds:.2f}s (median of {result.runs})")
    print(f"  mails:    {result.mailed}   relevant: {result.statuses}")
    print(f"  requests: {result.usage.requests()}  ({per_mail:.2f} per mail)")
    print(f"  tokens:   {result.usage.input_tokens()} in / {result.usage.output_tokens()} out")
    print(f"  cost:     {'$%.6f' % cost if cost is not None else 'n/a (unknown price)'}")
    print(f"  billing:  {price_line(target)}")


def plot(results: list[Result], where: str = "", history: list[dict] | None = None) -> Path:
    """Bar chart of time and cost, with a dotted marker per bar."""
    measured = [r for r in results if r.ok]
    if not measured:
        raise SystemExit("Nothing was measured; no chart written.")

    labels = [r.target.label for r in measured]
    method_colors = {"generative": "#E8833A", "decision": "#2E6DA4"}
    runs = history or []
    grouped = len(runs) > 1

    per_run: list[tuple[str, dict[str, tuple[float, float]]]] = []
    if grouped:
        for run in runs:
            values = {
                t["label"]: (t.get("seconds") or 0.0, (t.get("cost_usd") or 0.0) * 1000)
                for t in run.get("targets", [])
                if t.get("ok")
            }
            per_run.append((run.get("input", "run"), values))

    fig, (ax_time, ax_cost) = plt.subplots(1, 2, figsize=(13.5, 5.6))
    x_positions = list(range(len(measured)))

    for ax, title, ylabel, pick in (
        (ax_time, "Wall-clock time", "seconds", lambda v: v[0]),
        (ax_cost, "Cost", "millidollars (m$)", lambda v: v[1]),
    ):
        ax.set_title(title, fontsize=12, fontweight="bold")
        ax.set_ylabel(ylabel)
        ax.set_xticks(x_positions)
        ax.set_xticklabels(labels, fontsize=9)
        ax.grid(axis="y", alpha=0.25, zorder=0)

        if grouped:
            width = 0.8 / len(per_run)
            for run_index, (_, values) in enumerate(per_run):
                alpha = 0.4 + 0.6 * (run_index / max(len(per_run) - 1, 1))
                heights, offsets, colours = [], [], []
                for target_index, result in enumerate(measured):
                    pair = values.get(label_of(result.target))
                    if pair is None:
                        continue
                    heights.append(pick(pair))
                    offsets.append(x_positions[target_index] - 0.4 + width * (run_index + 0.5))
                    colours.append(method_colors.get(result.target.method, "#666666"))
                if not heights:
                    continue
                bars = ax.bar(offsets, heights, width=width, color=colours, alpha=alpha, zorder=2)
                for bar, value in zip(bars, heights):
                    ax.axhline(
                        y=value, color=bar.get_facecolor(), linestyle=":",
                        linewidth=1.4, alpha=min(1.0, alpha + 0.1), zorder=3,
                    )
        else:
            frames = [r.seconds if ax is ax_time else (r.cost or 0.0) * 1000 for r in measured]
            colours = [method_colors.get(r.target.method, "#666666") for r in measured]
            bars = ax.bar(x_positions, frames, color=colours, width=0.6, zorder=2)
            for bar, value in zip(bars, frames):
                ax.axhline(
                    y=value, color=bar.get_facecolor(), linestyle=":",
                    linewidth=1.7, alpha=0.9, zorder=3,
                )
                ax.annotate(
                    f"{value:.2f}s" if ax is ax_time else f"${value / 1000:.6f}",
                    xy=(bar.get_x() + bar.get_width() / 2, value),
                    xytext=(0, 5), textcoords="offset points",
                    ha="center", va="bottom", fontsize=9, fontweight="bold",
                )

        heights_all = [p.get_height() for p in ax.patches] or [1.0]
        ax.set_ylim(0, (max(heights_all) or 1.0) * 1.18)

    # Only legend the methods actually drawn.
    present = {r.target.method for r in measured}
    handles, legends = [], []
    if "generative" in present:
        handles.append(plt.Rectangle((0, 0), 1, 1, color=method_colors["generative"]))
        legends.append("generative (JSON call)")
    if "decision" in present:
        handles.append(plt.Rectangle((0, 0), 1, 1, color=method_colors["decision"]))
        legends.append("decisions (typed choice)")
    if grouped:
        handles.append(plt.Rectangle((0, 0), 1, 1, color="#999999", alpha=0.5))
        legends.append(f"{len(per_run)} runs (lightest oldest)")

    fig.legend(
        handles, legends, loc="lower center", ncol=len(legends),
        frameon=False, fontsize=9, bbox_to_anchor=(0.5, -0.03),
    )
    fig.suptitle(
        "Relevance + status per mail: time and cost" + (f"\n{where}" if where else ""),
        fontsize=13, fontweight="bold",
    )
    fig.tight_layout(rect=(0, 0.05, 1, 1))

    PLOT_DIR.mkdir(parents=True, exist_ok=True)
    fig.savefig(CHART_PATH, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return CHART_PATH


def target_record(result: Result) -> dict:
    """One target's measurements, as stored in the JSON."""
    return {
        "label": label_of(result.target),
        "model": result.target.model,
        "method": result.target.method,
        "ok": result.ok,
        "error": result.error,
        "runs": result.runs,
        "seconds": round(result.seconds, 4) if result.ok else None,
        "mails": result.mailed if result.ok else None,
        "relevant": result.statuses if result.ok else None,
        "requests": result.usage.requests() if result.ok else None,
        "requests_per_mail": (
            round(result.usage.requests() / max(result.mailed, 1), 2) if result.ok else None
        ),
        "input_tokens": result.usage.input_tokens() if result.ok else None,
        "output_tokens": result.usage.output_tokens() if result.ok else None,
        "cost_usd": result.cost if result.ok else None,
    }


def prediction_record(result: Result) -> dict:
    """One target's per-mail answers, as stored in `predictions.json`."""
    return {
        "label": label_of(result.target),
        "model": result.target.model,
        "method": result.target.method,
        "ok": result.ok,
        "predictions": [
            {"mail_id": p.mail_id, "is_relevant": p.is_relevant, "status": p.status}
            for p in result.predictions
        ],
    }


def new_run(results: list[Result], where: str) -> dict:
    """One complete comparison, as stored in the JSON's `runs` list."""
    return {
        "recorded_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "input": where,
        "targets": [target_record(r) for r in results],
        "predictions": [prediction_record(r) for r in results if r.ok],
    }


def load_runs() -> list[dict]:
    """Existing runs, tolerating the older single-run shape."""
    if not DATA_PATH.exists():
        return []
    try:
        data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []

    if isinstance(data, list):
        return [r for r in data if isinstance(r, dict)]
    if "runs" in data and isinstance(data["runs"], list):
        return [r for r in data["runs"] if isinstance(r, dict)]
    if "targets" in data:
        return [
            {
                "recorded_at": data.get("recorded_at", "unknown"),
                "input": data.get("input", "unknown"),
                "targets": data["targets"],
            }
        ]
    return []


def write_data(runs: list[dict]) -> Path:
    """Persist every run, newest last, so history survives `--append`."""
    PLOT_DIR.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(json.dumps({"runs": runs}, indent=2), encoding="utf-8")
    return DATA_PATH


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="compare.py",
        description="Compare one JSON call against one typed-choice call.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  compare.py\n"
            "  compare.py --mail inbox --time 30d --limit 40\n"
            "  compare.py --mail inbox --time 30d --limit 40 --append\n"
        ),
    )
    parser.add_argument(
        "--mail", nargs="+", default=None, metavar="MAILBOX",
        help="folders to read; omit to use the bundled sample",
    )
    parser.add_argument(
        "--time", dest="window", default="30d", metavar="DURATION",
        help="how far back to look (default: 30d)",
    )
    parser.add_argument(
        "--limit", type=int, default=40, metavar="N",
        help="newest N messages across all folders (default: 40)",
    )
    parser.add_argument(
        "--runs", type=int, default=1, metavar="N",
        help="repeat each target N times and report the median time (default: 1)",
    )
    parser.add_argument(
        "--append", action="store_true",
        help="keep earlier runs in comparison.json and replot every run",
    )
    parser.add_argument(
        "--with-generative", action="store_true",
        help="also measure the generative JSON call (off by default)",
    )
    return parser


async def main() -> None:
    args = build_parser().parse_args()
    settings = Settings.from_environment()

    mails, where = collect_texts(args)
    if not mails:
        raise SystemExit("No messages matched, so there is nothing to compare.")

    targets = TARGETS + ((GENERATIVE_TARGET,) if args.with_generative else ())

    print("Comparing relevance + status per mail (at most 2 calls each)")
    print(f"  input: {where} ({sum(len(m.text) for m in mails)} chars total)")
    print(f"  each target timed {args.runs}x, median reported")
    for target in targets:
        key_state = "key set" if key_for(target.provider) else "no key"
        print(f"  {target.model:24s} {target.method:11s} {price_line(target):34s} ({key_state})")

    results: list[Result] = []
    for target in targets:
        print(f"\nmeasuring {label_of(target)} ...", flush=True)
        result = await measure(target, settings, mails, runs=args.runs)
        results.append(result)
        describe(result)

    measured = [r for r in results if r.ok]
    if not measured:
        print("\nNo target could run; register keys with `jobt add api-key openai=<key>` "
              "and/or `jobt add api-key typesafe=<key>`.")
        return

    print("\nSummary:")
    print(f"  {'target':26s} {'time':>9s} {'requests':>9s} {'per mail':>9s} {'cost':>12s}")
    for r in measured:
        cost = f"${r.cost:.6f}" if r.cost is not None else "n/a"
        per_mail = r.usage.requests() / max(r.mailed, 1)
        print(
            f"  {label_of(r.target):26s} "
            f"{r.seconds:8.2f}s {r.usage.requests():9d} {per_mail:8.2f} {cost:>12s}"
        )

    history = (load_runs() if args.append else []) + [new_run(results, where)]

    print(f"\nchart: {plot(results, where, history=history)}")
    print(f"data:  {write_data(history)}")
    if args.append:
        print(f"       ({len(history)} run(s) kept in comparison.json)")


if __name__ == "__main__":
    asyncio.run(main())
