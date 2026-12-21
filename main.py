import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from ner.model import TraceNode
from test_samples import TESTS
from pipeline import invoke
from usage import Usage

TEXT = TESTS["rel-test-2"]


def print_trace(node: TraceNode, depth: int) -> None:
    """Print one decision-tree node and its children, indented by depth."""
    indent = "  " * depth
    head = f"{indent}[{node.level}] {node.text!r} -> {node.label or '-'} {node.score:.2f} ({node.decision})"
    print(head)
    if node.probabilities:
        top = sorted(node.probabilities.items(), key=lambda kv: -kv[1])
        probs = " ".join(f"{k}={v:.2f}" for k, v in top[:4])
        print(f"{indent}    {probs}")
    for child in node.children:
        print_trace(child, depth + 1)


def print_usage(usage: Usage) -> None:
    """Print aggregate usage and one line per request."""
    print("\nUsage:")
    print(f"  requests:      {usage.requests()}")
    print(f"  input tokens:  {usage.input_tokens()}")
    print(f"  output tokens: {usage.output_tokens()}")
    print(f"  total tokens:  {usage.total_tokens()}")
    if usage.per_request:
        print("  per request:")
        for i, r in enumerate(usage.per_request, 1):
            print(f"    {i:>2}. model={r.model} input={r.input_tokens} output={r.output_tokens}")


async def main() -> None:
    result = await invoke(TEXT)
    if not result.is_relevant:
        print("Content is not relevant to a job application; skipped recognition.")
        print_usage(result.usage)
        return

    print(f"text: {result.text!r}\n")
    print("entities:")
    for e in result.entities:
        print(f"  {e.label:12s} {e.text!r:22s} [{e.start},{e.end}) {e.score:.2f} {e.source}")

    print("\ntrace:")
    for node in result.trace:
        print_trace(node, 0)

    print_usage(result.usage)


if __name__ == "__main__":
    asyncio.run(main())