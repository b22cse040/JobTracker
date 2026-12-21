"""NERModel — an English zero-shot named-entity recognizer (the 'accurate' pipeline).

Recognition driven entirely by Jev's highest-probability label:

1. Traverse the text and cut it into sentences (hard punctuation).
2. Each sentence is cut straight to clauses; every clause is refined over its
   character/word windows with the "choice" strategy: one multiple-choice
   question per type group ("which option is exactly one complete Person /
   Organization / Role?"), the top-nominated windows are verified with the
   per-segment question, and a type keeps being asked until it nominates
   nothing new. Overlapping candidates are resolved in favour of the longest
   strongly-scoring span.
3. Every recognised span is boundary-polished (trim/extension variants) and its
   type re-asked and fused with the prior label.
4. Every recognised surface form is looked up in the rest of the document and
   each further occurrence is verified in its own sentence (propagation).

This implements only the 'accurate' preset — group nomination, boundary
refinement, retype, and propagation are all enabled.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field, replace

from .models.prompts import (
    BOUNDARY_REFINE_INSTRUCTION,
    MIXED,
    MIXED_DESC,
    NOMINATE_GROUP_INSTRUCTION,
    NOMINATE_INSTRUCTION,
    NONE,
    NONE_DESC,
    NONE_OPTION,
    PARTIAL,
    PARTIAL_DESC,
    RETYPE_INSTRUCTION,
    SEGMENT_INSTRUCTION,
    VOTE_SUFFIXES,
)
from choice_backend import ChoiceBackend
from lifecycle import NOT_RELEVANT
from usage import Usage
from .schema import DEFAULT_SCHEMA, EntityType, Schema
from .segmenter import (
    LEVEL_CLAUSE,
    LEVEL_NAMES,
    Segment,
    can_bound_window,
    is_meaningful,
    split,
    split_sentences,
    units,
)

MAX_OPTIONS = 254
MAX_OPTION_QUESTIONS = 1000

# 'accurate' preset knobs.
NOMINATE_GROUP_SIZE = 4
NOMINATE_TOP_GROUP = 5
NOMINATE_TOP = 3
NOMINATE_MIN = 0.1
STOP_NONE = 0.3
MAX_ROUNDS = 2
CONTAIN_MARGIN = 0.15
NGRAM_MIN_SCORE = 0.5
NGRAM_WINDOW = 32
NGRAM_MAX_UNITS = 64
LATIN_WINDOW = 12
MAX_STATE_CHARS = 4000
RETYPE_WEIGHT = 0.7

_EN_FUNCTION = {
    "and", "or", "but", "nor", "is", "was", "were", "are", "be", "been", "being", "has", "have", "had", "that",
    "which", "who", "whom", "whose", "this", "these", "those", "its", "their", "his", "her", "our", "your", "my",
    "it", "he", "she", "they", "we", "you", "than", "then", "also", "not", "including", "such", "while", "when",
}
_EN_PREPOSITIONS = {"of", "in", "on", "at", "to", "for", "with", "by", "from", "as", "into", "onto"}
START_STOP = _EN_FUNCTION
END_STOP = _EN_FUNCTION | _EN_PREPOSITIONS | {"the", "a", "an"}


@dataclass
class Entity:
    text: str
    label: str
    start: int
    end: int
    score: float
    source: str
    type_probs: dict[str, float] = field(default_factory=dict, repr=False, compare=False)


@dataclass
class TraceNode:
    text: str
    start: int
    end: int
    level: str
    label: str = ""
    score: float = 0.0
    probabilities: dict[str, float] = field(default_factory=dict)
    decision: str = ""
    children: list["TraceNode"] = field(default_factory=list)


@dataclass
class Result:
    text: str
    entities: list[Entity]
    trace: list[TraceNode]
    usage: Usage
    status: str | None = None
    action_required: bool = False

    @property
    def is_relevant(self) -> bool:
        return self.status != NOT_RELEVANT

    def as_dict(self) -> dict:
        return {
            "text": self.text,
            "status": self.status,
            "action_required": self.action_required,
            "is_relevant": self.is_relevant,
            "entities": [{k: v for k, v in asdict(e).items() if k != "type_probs"} for e in self.entities],
            "trace": [asdict(t) for t in self.trace],
            "usage": self.usage.as_dict(),
        }


def argmax(probs: dict[str, float]) -> tuple[str, float]:
    label = max(probs, key=lambda k: probs[k])
    return label, probs[label]


def _margin(probs: dict[str, float]) -> float:
    top = sorted(probs.values(), reverse=True)
    return top[0] - (top[1] if len(top) > 1 else 0.0)


def _overlaps(a_start: int, a_end: int, b_start: int, b_end: int) -> bool:
    return a_start < b_end and b_start < a_end


def _bad_edge(unit: str, stop: set[str]) -> bool:
    return unit.lower() in stop


async def _no_answers() -> list[dict[str, float]]:
    return []


async def _no_nominations() -> dict[str, dict[str, float]]:
    return {}


@dataclass
class NERModel:
    """Zero-shot NER over a `ChoiceBackend` (Jev), running the 'accurate' pipeline."""

    backend: ChoiceBackend
    schema: Schema | None = None
    use_context: bool = True
    # The 'accurate' preset enables every refinement stage. These flags exist so
    # the pipeline can be compared stage by stage, but they default to "on".
    boundary_refine: bool = True
    retype: bool = True
    retype_weight: float = RETYPE_WEIGHT
    propagate: bool = True
    vote_margin: float = 0.2
    vote_variants: int = 0
    min_score: float = 0.0
    ngram_min_score: float = NGRAM_MIN_SCORE
    contain_margin: float = CONTAIN_MARGIN
    nominate_top: int = NOMINATE_TOP
    nominate_min: float = NOMINATE_MIN
    max_rounds: int = MAX_ROUNDS
    stop_none: float = STOP_NONE
    max_state_chars: int = MAX_STATE_CHARS

    def __post_init__(self) -> None:
        if self.schema is None:
            raise ValueError("NERModel needs a schema — pass one (see ner.schema.DEFAULT_SCHEMA)")
        self.entity_types = self.schema.names()
        self.single_char_ok = any(t.min_chars <= 1 for t in self.schema.types)
        types = list(self.schema.types)
        size = NOMINATE_GROUP_SIZE
        self.groups: list[tuple[EntityType, ...]] = [tuple(types[i : i + size]) for i in range(0, len(types), size)]
        titles = "/".join(t.title for t in self.schema.types)
        self.segment_criteria = {
            **{t.name: t.criterion() for t in self.schema.types},
            NONE: NONE_DESC.format(titles=titles),
            MIXED: MIXED_DESC.format(titles=titles),
            PARTIAL: PARTIAL_DESC,
        }

    def _types_of(self, probs: dict[str, float]) -> dict[str, float]:
        return {k: probs[k] for k in self.entity_types if k in probs}

    def _instruction(self, frag: str) -> str:
        return SEGMENT_INSTRUCTION.format(frag=frag)

    def _state(self, sentence: Segment) -> str:
        return sentence.text[: self.max_state_chars] if self.use_context else ""

    async def _classify(self, state: str, frags: list[str]) -> list[dict[str, float]]:
        if not frags:
            return []
        probs_list = await self.backend.choose_many(
            state, [self._instruction(f) for f in frags], self.segment_criteria
        )
        k = min(self.vote_variants, len(VOTE_SUFFIXES))
        if k <= 0:
            return probs_list
        close = [i for i, p in enumerate(probs_list) if _margin(p) < self.vote_margin]
        if not close:
            return probs_list
        extra = await self.backend.choose_many(
            state,
            [self._instruction(frags[i]) + suffix for i in close for suffix in VOTE_SUFFIXES[:k]],
            self.segment_criteria,
        )
        probs_list = list(probs_list)
        for n, i in enumerate(close):
            samples = [probs_list[i], *extra[n * k : (n + 1) * k]]
            probs_list[i] = {key: sum(s[key] for s in samples) / len(samples) for key in self.segment_criteria}
        return probs_list

    async def recognize(self, text: str) -> Result:
        """Parse `text` and return its entities plus a decision trace."""
        sentences = split_sentences(text)
        outputs = await asyncio.gather(*(self._sentence(text, s) for s in sentences))
        entities: list[Entity] = []
        trace: list[TraceNode] = []
        for ents, node in outputs:
            entities.extend(ents)
            trace.append(node)
        if self.propagate and entities:
            entities.extend(await self._propagate(text, sentences, entities, trace))
        entities = [
            self._with_brackets(text, strip_article(text, e) if not self.boundary_refine else e)
            for e in entities
            if e.score >= self.min_score and len(e.text) >= self.schema.get(e.label).min_chars
        ]
        entities.sort(key=lambda e: (e.start, -e.end))
        raw_usage = getattr(self.backend, "usage", None)
        usage = Usage(per_request=list(raw_usage.per_request)) if raw_usage is not None else Usage(per_request=[])
        return Result(
            text=text,
            entities=merge_adjacent(text, entities),
            trace=trace,
            usage=usage,
        )

    def _with_brackets(self, text: str, ent: Entity) -> Entity:
        if (
            self.schema.get(ent.label).include_brackets
            and ent.start > 0
            and ent.end < len(text)
            and text[ent.start - 1] in "《〈" and text[ent.end] in "》〉"
        ):
            s, e = ent.start - 1, ent.end + 1
            return replace(ent, text=text[s:e], start=s, end=e)
        return ent

    async def _sentence(self, text: str, sentence: Segment) -> tuple[list[Entity], TraceNode]:
        """Flat mode: split the sentence straight to clauses and refine each as a leaf."""
        root = TraceNode(sentence.text, sentence.start, sentence.end, LEVEL_NAMES[sentence.level])
        state = self._state(sentence)
        parts = split(text, sentence.start, sentence.end, LEVEL_CLAUSE) or [sentence]
        leaves: list[Segment] = []
        for part in parts:
            child = TraceNode(part.text, part.start, part.end, LEVEL_NAMES[LEVEL_CLAUSE], decision="window")
            root.children.append(child)
            leaves.append(part)
        window_results = await asyncio.gather(
            *(self._refine_choice(text, state, seg, node) for seg, node in zip(leaves, root.children))
        )
        entities: list[Entity] = []
        for ents in window_results:
            entities.extend(ents)
        return entities, root

    def window_spans(self, text: str, seg: Segment) -> list[tuple[int, int]]:
        us = units(text, seg.start, seg.end)
        n = len(us)
        if n > NGRAM_MAX_UNITS:
            return []
        words = [text[s:e] for s, e in us]
        latin = [w[:1].isascii() and w[:1].isalnum() for w in words]
        spans: list[tuple[int, int]] = []
        for i in range(n):
            if _bad_edge(words[i], START_STOP):
                continue
            latin_count = 0
            for j in range(i + 1, min(n, i + NGRAM_WINDOW) + 1):
                latin_count += latin[j - 1]
                if latin_count > LATIN_WINDOW:
                    break
                if _bad_edge(words[j - 1], END_STOP):
                    continue
                s, e = us[i][0], us[j - 1][1]
                frag = text[s:e]
                if len(frag) == 1 and not self.single_char_ok:
                    continue
                if not can_bound_window(words[i]) or not can_bound_window(words[j - 1]):
                    continue
                if not is_meaningful(frag):
                    continue
                spans.append((s, e))
        return spans

    def _window_options(self, text: str, seg: Segment) -> dict[str, tuple[int, int]]:
        options: dict[str, tuple[int, int]] = {}
        for s, e in self.window_spans(text, seg):
            frag = text[s:e]
            if frag != NONE_OPTION:
                options.setdefault(frag, (s, e))
        return options

    @staticmethod
    def _group_key(group: tuple[EntityType, ...]) -> str:
        return "|".join(t.name for t in group)

    def _nominate_instruction(self, seg: Segment, group: tuple[EntityType, ...]) -> str:
        if len(group) == 1:
            etype = group[0]
            return NOMINATE_INSTRUCTION.format(seg=seg.text, title=etype.title, criterion=etype.criterion())
        lines = "\n".join(f"- {t.criterion()}" for t in group)
        return NOMINATE_GROUP_INSTRUCTION.format(seg=seg.text, criteria=lines)

    async def _nominate(
        self, state: str, seg: Segment, groups: list[tuple[EntityType, ...]], options: dict[str, tuple[int, int]]
    ) -> dict[str, dict[str, float]]:
        keys = list(options)
        chunks = [keys[i : i + MAX_OPTIONS] for i in range(0, len(keys), MAX_OPTIONS)]
        jobs: list[tuple[list[tuple[EntityType, ...]], list[str]]] = []
        for chunk in chunks:
            per_request = max(1, MAX_OPTION_QUESTIONS // (len(chunk) + 1))
            for i in range(0, len(groups), per_request):
                jobs.append((groups[i : i + per_request], chunk))
        answers = await asyncio.gather(
            *(
                self.backend.choose_many(
                    state,
                    [self._nominate_instruction(seg, g) for g in batch],
                    {**{k: None for k in chunk}, NONE_OPTION: None},
                )
                for batch, chunk in jobs
            )
        )
        merged: dict[str, dict[str, float]] = {self._group_key(g): {} for g in groups}
        for (batch, _), per_chunk in zip(jobs, answers):
            for group, probs in zip(batch, per_chunk):
                bucket = merged[self._group_key(group)]
                for k, v in probs.items():
                    bucket[k] = max(bucket.get(k, 0.0), v) if k == NONE_OPTION else v
        return merged

    def _boundary_variants(
        self, text: str, sentence: Segment, ent: Entity, taken: list[Entity]
    ) -> dict[str, tuple[int, int]]:
        """The entity plus copies with 1-3 units trimmed or 1-2 units added at either end."""
        us = units(text, sentence.start, sentence.end)
        inside = [i for i, (s, e) in enumerate(us) if s >= ent.start and e <= ent.end]
        if not inside:
            return {}
        first, last = inside[0], inside[-1]
        variants: dict[str, tuple[int, int]] = {ent.text: (ent.start, ent.end)}
        edits = [(a, b) for a in range(0, 4) for b in range(0, 4) if 0 < a + b <= 3]
        edits += [(-a, 0) for a in (1, 2)] + [(0, -b) for b in (1, 2)]
        min_chars = self.schema.get(ent.label).min_chars
        for lead, trail in edits:
            i, j = first + lead, last - trail
            if i < 0 or j >= len(us) or i > j:
                continue
            s, e = us[i][0], us[j][1]
            frag = text[s:e]
            if not (can_bound_window(text[us[i][0] : us[i][1]]) and can_bound_window(text[us[j][0] : us[j][1]])):
                continue
            if len(frag) < min_chars or not is_meaningful(frag) or frag == NONE_OPTION:
                continue
            if (lead < 0 or trail < 0) and any(o is not ent and _overlaps(s, e, o.start, o.end) for o in taken):
                continue
            variants.setdefault(frag, (s, e))
        return variants

    async def _polish_many(
        self, text: str, state: str, sentence: Segment, ents: list[Entity], taken: list[Entity], node: TraceNode
    ) -> list[Entity]:
        if not ents:
            return []
        boundary_jobs: list[tuple[int, dict[str, tuple[int, int]]]] = []
        if self.boundary_refine:
            for idx, ent in enumerate(ents):
                variants = self._boundary_variants(text, sentence, ent, taken)
                if len(variants) > 1:
                    boundary_jobs.append((idx, variants))

        async def ask_boundary(idx: int, variants: dict[str, tuple[int, int]]) -> dict[str, float]:
            etype = self.schema.get(ents[idx].label)
            instruction = BOUNDARY_REFINE_INSTRUCTION.format(
                orig=ents[idx].text, title=etype.title, criterion=etype.criterion()
            )
            return (await self.backend.choose_many(state, [instruction], {k: None for k in variants}))[0]

        retype_call = (
            self.backend.choose_many(
                state, [RETYPE_INSTRUCTION.format(span=e.text) for e in ents], self.schema.criteria()
            )
            if self.retype
            else _no_answers()
        )
        type_probs, *boundary_probs = await asyncio.gather(
            retype_call, *(ask_boundary(idx, variants) for idx, variants in boundary_jobs)
        )
        polished = list(ents)
        if type_probs:
            for idx, probs in enumerate(type_probs):
                e = polished[idx]
                prior = e.type_probs or {e.label: 1.0}
                total = sum(prior.values()) or 1.0
                w = self.retype_weight
                fused = {k: w * probs.get(k, 0.0) + (1 - w) * prior.get(k, 0.0) / total for k in self.entity_types}
                label, _ = argmax(fused)
                polished[idx] = replace(e, label=label, type_probs=fused)
        for (idx, variants), probs in zip(boundary_jobs, boundary_probs):
            best, p = argmax(probs)
            e = polished[idx]
            if best != e.text:
                s, t = variants[best]
                node.children.append(
                    TraceNode(best, s, t, "boundary", e.label, p, dict(probs), f"refined from {e.text}")
                )
                polished[idx] = replace(e, text=best, start=s, end=t)
        return polished

    async def _refine_choice(self, text: str, state: str, seg: Segment, node: TraceNode) -> list[Entity]:
        """'choice' window refinement: nominate windows per type group, verify, polish."""
        options = self._window_options(text, seg)
        options_all = dict(options)
        if not options:
            node.decision = "window-none"
            return []

        verified: dict[str, tuple[str, float]] = {}
        accepted: list[Entity] = []
        chosen: list[Entity] = []
        pending: list[str] = []
        active = list(self.groups)
        early = self.boundary_refine or self.retype
        polished: dict[tuple[int, int, str], Entity] = {}
        to_polish: list[Entity] = []

        for round_no in range(self.max_rounds + 1):
            nominate = bool(active) and bool(options) and round_no < self.max_rounds
            if not nominate and not pending and not to_polish:
                break
            nominate_call = self._nominate(state, seg, active, options) if nominate else _no_nominations()
            verify_call = self._classify(state, pending)
            polish_call = (
                self._polish_many(text, state, seg, to_polish, accepted, node) if to_polish else _no_answers()
            )
            nominations, verdicts, done = await asyncio.gather(nominate_call, verify_call, polish_call)
            for e, d in zip(to_polish, done):
                polished[(e.start, e.end, e.label)] = d
            to_polish = []
            for frag, probs in zip(pending, verdicts):
                label, score = argmax(probs)
                verified[frag] = (label, score)
                if label in self.entity_types:
                    s, e = options_all[frag]
                    accepted.append(Entity(frag, label, s, e, score, "window", self._types_of(probs)))
            pending = []
            chosen = resolve_overlaps(accepted, self.contain_margin)
            if early:
                to_polish = [c for c in chosen if (c.start, c.end, c.label) not in polished]
            if not nominations:
                continue
            confident: list[tuple[int, int]] = []
            still_active: list[tuple[EntityType, ...]] = []
            for group in active:
                probs = nominations[self._group_key(group)]
                top = self.nominate_top if len(group) == 1 else min(NOMINATE_TOP_GROUP, self.nominate_top + len(group))
                ranked = sorted(
                    ((k, v) for k, v in probs.items() if k != NONE_OPTION and k in options),
                    key=lambda kv: -kv[1],
                )
                picks = [(k, v) for k, v in ranked[:top] if v >= self.nominate_min]
                if picks and probs.get(NONE_OPTION, 0.0) < self.stop_none:
                    still_active.append(group)
                for k, v in picks:
                    if k not in pending:
                        pending.append(k)
                    if v >= 0.5:
                        confident.append(options[k])
            blocked = confident + [(c.start, c.end) for c in chosen]
            options = {
                k: (s, e)
                for k, (s, e) in options.items()
                if k not in pending and k not in verified and not any(_overlaps(s, e, bs, be) for bs, be in blocked)
            }
            active = still_active

        self._record_windows(node, accepted, chosen)
        if early:
            chosen = [polished.get((c.start, c.end, c.label), c) for c in chosen]
        return chosen

    def _record_windows(self, node: TraceNode, candidates: list[Entity], chosen: list[Entity]) -> None:
        for cand in sorted(candidates, key=lambda c: -c.score)[:12]:
            node.children.append(
                TraceNode(
                    cand.text, cand.start, cand.end, "window", cand.label, cand.score,
                    decision="entity" if cand in chosen else "rejected",
                )
            )
        node.children.sort(key=lambda c: (c.start, -c.end))

    async def _propagate(
        self, text: str, sentences: list[Segment], entities: list[Entity], trace: list[TraceNode]
    ) -> list[Entity]:
        taken = [(e.start, e.end) for e in entities]
        by_surface: dict[str, str] = {}
        for e in entities:
            if len(e.text) >= 2:
                by_surface.setdefault(e.text, e.label)
        jobs: dict[int, list[tuple[int, int, str]]] = {}
        for surface, label in by_surface.items():
            start = text.find(surface)
            while start >= 0:
                end = start + len(surface)
                if not any(_overlaps(start, end, s, e) for s, e in taken):
                    for idx, sent in enumerate(sentences):
                        if sent.start <= start and end <= sent.end:
                            jobs.setdefault(idx, []).append((start, end, label))
                            taken.append((start, end))
                            break
                start = text.find(surface, start + 1)
        if not jobs:
            return []

        async def check(idx: int, spans: list[tuple[int, int, str]]) -> list[Entity]:
            probs_list = await self._classify(self._state(sentences[idx]), [text[s:e] for s, e, _ in spans])
            found = []
            for (s, e, label), probs in zip(spans, probs_list):
                top, score = argmax(probs)
                ok = top == label
                trace[idx].children.append(
                    TraceNode(text[s:e], s, e, "propagate", top, score, probs, "entity" if ok else "rejected")
                )
                if ok:
                    found.append(Entity(text[s:e], label, s, e, score, "propagated", self._types_of(probs)))
            return found

        results = await asyncio.gather(*(check(i, spans) for i, spans in jobs.items()))
        return [e for group in results for e in group]


def resolve_overlaps(candidates: list[Entity], contain_margin: float) -> list[Entity]:
    """Prefer the longer window when it scores almost as well, then pick greedily without overlap."""
    kept = [
        c
        for c in candidates
        if not any(
            o is not c
            and o.start <= c.start
            and c.end <= o.end
            and (o.end - o.start) > (c.end - c.start)
            and o.score >= c.score - contain_margin
            for o in candidates
        )
    ]
    kept.sort(key=lambda c: (-c.score, -(c.end - c.start), c.start))
    chosen: list[Entity] = []
    for c in kept:
        if all(c.end <= o.start or c.start >= o.end for o in chosen):
            chosen.append(c)
    chosen.sort(key=lambda c: c.start)
    return chosen


def strip_article(text: str, ent: Entity) -> Entity:
    if ent.label != "person" and ent.text[:4].lower() == "the " and len(ent.text) > 4:
        start = ent.start + 4
        return replace(ent, text=text[start : ent.end], start=start)
    return ent


def _latin(text: str) -> bool:
    return all(ch.isascii() for ch in text)


def merge_adjacent(text: str, entities: list[Entity]) -> list[Entity]:
    """Re-join entities a delimiter split apart, e.g. 'Tim' + 'Cook'."""
    merged: list[Entity] = []
    for ent in entities:
        if merged:
            prev = merged[-1]
            gap = text[prev.end : ent.start]
            same = prev.label == ent.label and prev.end <= ent.start
            joinable = _latin(prev.text) and _latin(ent.text) and gap.strip() == ""
            if same and joinable:
                merged[-1] = Entity(
                    text[prev.start : ent.end], prev.label, prev.start, ent.end,
                    min(prev.score, ent.score), prev.source if prev.source == ent.source else "merged",
                )
                continue
        merged.append(ent)
    return merged