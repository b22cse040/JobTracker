import asyncio
import sys
from pathlib import Path

# src-layout: make the package importable when running this file directly.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ner.model import NERModel
from ner.schema import DEFAULT_SCHEMA


class MockBackend:
    """Deterministic fake Jev: a hand-written answer oracle for known entities."""

    def __init__(self):
        self.calls = []

    async def choose_many(self, state, instructions, criteria):
        self.calls.append((len(instructions), list(instructions)))
        out = []
        for inst in instructions:
            frag = _extract_frag(inst)
            kind = _kind(inst)
            if kind == "nominate":
                out.append(_nominate_answer(frag, inst, criteria))
            elif kind == "boundary":
                out.append(_boundary_answer(frag, inst, criteria))
            elif kind == "retype":
                out.append(_retype_answer(frag))
            else:  # segment / verify / propagate
                out.append(_segment_answer(frag))
        return out


def _extract_frag(inst):
    return inst.split("「", 1)[1].split("」", 1)[0] if "「" in inst else inst


def _kind(inst):
    if "which option" in inst:
        return "nominate"
    if "Into the" in inst:
        return "boundary"
    if "most precise category" in inst:
        return "retype"
    return "segment"


_knowledge = {
    "person": {"Avery Chen": 1.0, "Avery": 0.4, "Chen": 0.4},
    "organization": {"Northwind": 1.0, "Northwind Systems": 1.0, "Northwind Systems.": 1.0},
    "role": {"CTO": 1.0, "Chief Technology Officer": 1.0},
}


def _segment_answer(frag):
    best = next((k for k, v in _knowledge.items() if frag in v), None)
    if best is None:
        return {"none": 0.8, "mixed": 0.1, "partial": 0.05, "person": 0.02, "organization": 0.02, "role": 0.01}
    out = {"none": 0.03, "mixed": 0.05, "partial": 0.02, "person": 0.0, "organization": 0.0, "role": 0.0}
    out[best] = 0.9
    return out


def _nominate_answer(frag, inst, criteria):
    options = [k for k in criteria if k != "NONE"]
    # A group question describes every type at once, so score against all of them.
    targets = [lab for lab in _knowledge if lab.capitalize() in inst] or list(_knowledge)
    out = {"NONE": 0.1}
    matched = False
    for opt in options:
        score = 0.0
        for lab in targets:
            if opt in _knowledge[lab]:
                score = max(score, _knowledge[lab][opt])
                matched = True
        out[opt] = score
    if not matched:
        out["NONE"] = 0.9
    return out


def _boundary_answer(frag, inst, criteria):
    options = [k for k in criteria if k != "NONE"]
    best = frag if frag in options else (options[0] if options else "")
    return {o: (1.0 if o == best else 0.0) for o in options}


def _retype_answer(frag):
    label = next((k for k, v in _knowledge.items() if frag in v and v[frag] >= 0.9), None)
    if label is None:
        return {"person": 0.0, "organization": 0.0, "role": 0.0}
    return {k: (1.0 if k == label else 0.0) for k in _knowledge}


def _print_trace(node, depth):
    probs = " ".join(f"{k}={v:.2f}" for k, v in sorted(node.probabilities.items(), key=lambda x: -x[1])[:4])
    head = f"{'  ' * depth}[{node.level}] {node.text!r} -> {node.label or '-'} {node.score:.2f} ({node.decision})"
    print(head + (f"  {probs}" if probs else ""))
    for child in node.children:
        _print_trace(child, depth + 1)


async def main():
    text = "Avery Chen is the CTO of Northwind Systems."
    model = NERModel(MockBackend(), schema=DEFAULT_SCHEMA)
    result = await model.recognize(text)
    print("text:", text)
    print("entities:")
    for e in result.entities:
        print(f"  {e.label:12s} {e.text!r:22s} [{e.start},{e.end}) {e.score:.2f} {e.source}")
    print("trace:")
    for node in result.trace:
        _print_trace(node, 0)
    print(f"backend calls: {len(model.backend.calls)}")


if __name__ == "__main__":
    asyncio.run(main())