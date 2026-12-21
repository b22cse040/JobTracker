"""Score the recorded predictions against the hand-labelled ground truth.

`compare.py` writes per-mail predictions for every target into
`plots/comparison.json` (inside each run) and the hand labels live in
`data/ground_truth.csv`. This script joins the two on `mail_id` and reports:

  * **is_relevant** — accuracy (a single binary label, so accuracy is the metric)
  * **status**      — macro F1 over the lifecycle statuses (a class-imbalanced
    multi-class label, where accuracy hides failures on the rare classes)

Both are computed per target per run, so a single run can be scored on its own
and successive runs can be compared. It then writes `plots/metrics.png` with
accuracy and macro F1 side by side, one group per target and one bar per run.

Usage:
    venv\\Scripts\\python.exe expt/metrics.py
    venv\\Scripts\\python.exe expt/metrics.py --data plots/comparison.json
"""

import argparse
import csv
import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import matplotlib

matplotlib.use("Agg")  # headless: write files, never open a window

import matplotlib.pyplot as plt

GROUND_TRUTH_PATH = ROOT / "data" / "ground_truth.csv"
DEFAULT_DATA_PATH = ROOT / "plots" / "comparison.json"
CHART_PATH = ROOT / "plots" / "metrics.png"


@dataclass(frozen=True)
class Label:
    """The hand-assigned truth for one mail."""

    is_relevant: bool
    status: str


@dataclass(frozen=True)
class TargetScore:
    """One target's scores within one run."""

    label: str
    method: str
    accuracy: float
    macro_f1: float
    scored: int      # mails joined to a ground-truth label
    missing: int     # predictions with no matching label


def load_ground_truth(path: Path) -> dict[str, Label]:
    """Read the CSV of hand labels, keyed by mail id.

    `is_relevant` is stored as `true`/`false`; anything else is a mistake in the
    label file, so it raises instead of silently reading as False.
    """
    if not path.exists():
        raise SystemExit(
            f"ground truth not found at {path}. Generate it first (see data/ground_truth.csv)."
        )

    truth: dict[str, Label] = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            flag = (row.get("is_relevant") or "").strip().lower()
            if flag not in ("true", "false"):
                raise SystemExit(
                    f"ground truth row {row.get('mail_id')!r} has is_relevant={flag!r}; "
                    "expected 'true' or 'false'."
                )
            truth[row["mail_id"].strip()] = Label(
                is_relevant=flag == "true",
                status=(row.get("status") or "").strip(),
            )
    if not truth:
        raise SystemExit(f"ground truth at {path} is empty.")
    return truth


def load_runs(path: Path) -> list[dict]:
    """Read the runs `compare.py` recorded, tolerating the older single-run shape."""
    if not path.exists():
        raise SystemExit(
            f"no comparison data at {path}. Run compare.py first (see the README)."
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise SystemExit(f"could not read {path}: {exc}") from exc

    if isinstance(data, list):
        runs = data
    elif isinstance(data.get("runs"), list):
        runs = data["runs"]
    elif "targets" in data:
        runs = [
            {
                "recorded_at": data.get("recorded_at", "unknown"),
                "input": data.get("input", "unknown"),
                "targets": data["targets"],
                "predictions": data.get("predictions", []),
            }
        ]
    else:
        runs = []

    runs = [r for r in runs if isinstance(r, dict)]
    if not runs:
        raise SystemExit(f"{path} contains no runs.")
    return runs


def predicted_status(prediction: dict) -> str:
    """The status a prediction stands for.

    An irrelevant verdict carries no status, and the ground truth records those
    mails as `Not-Relevant`. Mapping them the same way keeps the status metric
    comparable across every mail rather than quietly scoring only the relevant
    subset, which would hide a target that wrongly rejects mail.
    """
    if not prediction.get("is_relevant"):
        return "Not-Relevant"
    return prediction.get("status") or "Not-Relevant"


def accuracy(pairs: list[tuple[bool, bool]]) -> float:
    """Fraction of relevance verdicts that match."""
    if not pairs:
        return 0.0
    return sum(1 for truth, predicted in pairs if truth == predicted) / len(pairs)


def macro_f1(pairs: list[tuple[str, str]]) -> float:
    """Unweighted mean of per-class F1 over every label present in either side.

    Macro (not weighted) averaging is deliberate: a target that never predicts a
    rare status — a rejection, an offer — should be penalised even though those
    classes are a small share of the mail.
    """
    if not pairs:
        return 0.0

    labels = sorted({truth for truth, _ in pairs} | {predicted for _, predicted in pairs})
    scores: list[float] = []
    for label in labels:
        true_positive = sum(1 for truth, pred in pairs if truth == label and pred == label)
        false_positive = sum(1 for truth, pred in pairs if truth != label and pred == label)
        false_negative = sum(1 for truth, pred in pairs if truth == label and pred != label)
        denominator = 2 * true_positive + false_positive + false_negative
        scores.append(0.0 if denominator == 0 else 2 * true_positive / denominator)
    return sum(scores) / len(scores)


def score_target(target: dict, truth: dict[str, Label]) -> TargetScore | None:
    """Join one target's predictions to the labels and score both tasks."""
    predictions = target.get("predictions") or []
    if not predictions:
        return None

    relevance_pairs: list[tuple[bool, bool]] = []
    status_pairs: list[tuple[str, str]] = []
    missing = 0
    for prediction in predictions:
        mail_id = str(prediction.get("mail_id", "")).strip()
        label = truth.get(mail_id)
        if label is None:
            missing += 1
            continue
        relevance_pairs.append((label.is_relevant, bool(prediction.get("is_relevant"))))
        status_pairs.append((label.status, predicted_status(prediction)))

    if not relevance_pairs:
        return None
    return TargetScore(
        label=target.get("label", "unknown"),
        method=target.get("method", "unknown"),
        accuracy=accuracy(relevance_pairs),
        macro_f1=macro_f1(status_pairs),
        scored=len(relevance_pairs),
        missing=missing,
    )


def score_run(run: dict, truth: dict[str, Label]) -> list[TargetScore]:
    """Score every target that recorded predictions in this run."""
    scores: list[TargetScore] = []
    for target in run.get("predictions", []):
        score = score_target(target, truth)
        if score is not None:
            scores.append(score)
    return scores


def plot(scored_runs: list[tuple[str, list[TargetScore]]]) -> Path:
    """Grouped bars of accuracy and macro F1, one group per target."""
    labels: list[str] = []
    for _, scores in scored_runs:
        for score in scores:
            if score.label not in labels:
                labels.append(score.label)
    if not labels:
        raise SystemExit("No predictions could be scored; nothing to plot.")

    fig, (ax_acc, ax_f1) = plt.subplots(1, 2, figsize=(13.5, 5.6), sharey=True)
    colours = {"generative": "#E8833A", "decision": "#2E6DA4"}
    width = 0.8 / max(len(scored_runs), 1)
    positions = list(range(len(labels)))

    for ax, title, pick in (
        (ax_acc, "is_relevant accuracy", lambda s: s.accuracy),
        (ax_f1, "status macro F1", lambda s: s.macro_f1),
    ):
        ax.set_title(title, fontsize=12, fontweight="bold")
        ax.set_xticks(positions)
        ax.set_xticklabels(labels, fontsize=9)
        ax.set_ylim(0, 1.05)
        ax.grid(axis="y", alpha=0.25, zorder=0)

        for run_index, (_, scores) in enumerate(scored_runs):
            by_label = {score.label: score for score in scores}
            alpha = 0.4 + 0.6 * (run_index / max(len(scored_runs) - 1, 1))
            heights, offsets, bars_colours = [], [], []
            for target_index, label in enumerate(labels):
                score = by_label.get(label)
                if score is None:
                    continue
                heights.append(pick(score))
                offsets.append(positions[target_index] - 0.4 + width * (run_index + 0.5))
                bars_colours.append(colours.get(score.method, "#666666"))
            if not heights:
                continue
            bars = ax.bar(offsets, heights, width=width, color=bars_colours, alpha=alpha, zorder=2)
            for bar, value in zip(bars, heights):
                ax.annotate(
                    f"{value:.2f}",
                    xy=(bar.get_x() + bar.get_width() / 2, value),
                    xytext=(0, 4), textcoords="offset points",
                    ha="center", va="bottom", fontsize=8, fontweight="bold",
                )

    handles, legends = [], []
    present = {score.method for _, scores in scored_runs for score in scores}
    if "generative" in present:
        handles.append(plt.Rectangle((0, 0), 1, 1, color=colours["generative"]))
        legends.append("generative (JSON call)")
    if "decision" in present:
        handles.append(plt.Rectangle((0, 0), 1, 1, color=colours["decision"]))
        legends.append("decisions (typed choice)")
    if len(scored_runs) > 1:
        handles.append(plt.Rectangle((0, 0), 1, 1, color="#999999", alpha=0.5))
        legends.append(f"{len(scored_runs)} runs (lightest oldest)")

    fig.legend(
        handles, legends, loc="lower center", ncol=max(len(legends), 1),
        frameon=False, fontsize=9, bbox_to_anchor=(0.5, -0.03),
    )
    fig.suptitle("Prediction quality against the hand labels", fontsize=13, fontweight="bold")
    fig.tight_layout(rect=(0, 0.05, 1, 1))

    CHART_PATH.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(CHART_PATH, dpi=150, bbox_inches="tight")
    plt.close(fig)
    return CHART_PATH


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="metrics.py",
        description="Score compare.py predictions: is_relevant accuracy and status macro F1.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "examples:\n"
            "  metrics.py\n"
            "  metrics.py --data plots/comparison.json\n"
        ),
    )
    parser.add_argument(
        "--data", default=str(DEFAULT_DATA_PATH), metavar="PATH",
        help=f"compare.py output to score (default: {DEFAULT_DATA_PATH})",
    )
    parser.add_argument(
        "--ground-truth", default=str(GROUND_TRUTH_PATH), metavar="PATH",
        help=f"hand-labelled CSV (default: {GROUND_TRUTH_PATH})",
    )
    return parser


def main() -> None:
    args = build_parser().parse_args()
    truth = load_ground_truth(Path(args.ground_truth))
    runs = load_runs(Path(args.data))

    scored_runs: list[tuple[str, list[TargetScore]]] = []
    for run in runs:
        scores = score_run(run, truth)
        if scores:
            scored_runs.append((run.get("input", "run"), scores))

    if not scored_runs:
        raise SystemExit(
            "No run recorded per-mail predictions, so nothing can be scored. "
            "Re-run compare.py (it now stores predictions with each run)."
        )

    print(f"ground truth: {len(truth)} labelled mail(s)")
    for where, scores in scored_runs:
        print(f"\n{where}")
        print(f"  {'target':26s} {'accuracy':>9s} {'macro F1':>9s} {'scored':>7s} {'missing':>8s}")
        for score in scores:
            print(
                f"  {score.label:26s} "
                f"{score.accuracy:9.3f} {score.macro_f1:9.3f} {score.scored:7d} {score.missing:8d}"
            )

    print(f"\nchart: {plot(scored_runs)}")


if __name__ == "__main__":
    main()
