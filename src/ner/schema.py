"""Zero-shot entity schema: a name, a one-line definition and a few examples per type."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

RESERVED = {"none", "mixed", "partial", "NONE"}


@dataclass(frozen=True)
class EntityType:
    name: str
    title: str
    description: str
    examples: tuple[str, ...] = field(default_factory=tuple)
    counter_examples: tuple[str, ...] = field(default_factory=tuple)
    include_brackets: bool = False
    min_chars: int = 2

    def criterion(self, compact: bool = False) -> str:
        text = f"{self.title}: {self.description}"
        if compact:
            return text
        if self.examples:
            text += f", e.g. {'、'.join(self.examples)}"
        if self.counter_examples:
            text += f" (excluding {'、'.join(self.counter_examples)})"
        return text


@dataclass(frozen=True)
class Schema:
    types: tuple[EntityType, ...]

    def __post_init__(self):
        if not self.types:
            raise ValueError("schema needs at least one entity type")
        names = [t.name for t in self.types]
        if len(set(names)) != len(names):
            raise ValueError("duplicate entity type names")
        for name in names:
            if name in RESERVED:
                raise ValueError(f"'{name}' is a reserved label")

    def names(self) -> list[str]:
        return [t.name for t in self.types]

    def titles(self) -> str:
        return "/".join(t.title for t in self.types)

    def get(self, name: str) -> EntityType:
        for t in self.types:
            if t.name == name:
                return t
        raise KeyError(name)

    def criteria(self) -> dict[str, str]:
        return {t.name: t.criterion() for t in self.types}

    @classmethod
    def from_dict(cls, data: dict) -> "Schema":
        """Accepts {"entities": {name: {...}}}, {name: {...}} or {name: "description"}."""
        entities = data.get("entities", data)
        types = []
        for name, spec in entities.items():
            if isinstance(spec, str):
                spec = {"description": spec}
            types.append(
                EntityType(
                    name=name,
                    title=spec.get("title", name),
                    description=spec.get("description", ""),
                    examples=tuple(spec.get("examples", ())),
                    counter_examples=tuple(spec.get("counter_examples", ())),
                    include_brackets=bool(spec.get("include_brackets", False)),
                    min_chars=int(spec.get("min_chars", 2)),
                )
            )
        return cls(tuple(types))

    @classmethod
    def load(cls, path: str | Path) -> "Schema":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))

DEFAULT_SCHEMA = Schema(
    (
        EntityType(
            "person", "Person",
            "the name of a specific person, without titles or job roles such as Mr, Professor or CEO",
            ("Avery Chen", "Morgan Ellis", "Priya Raman"),
        ),
        EntityType(
            "organization", "Organization",
            "the name of a company, school, hospital, bank, government body, association or other organization",
            ("Northwind Systems", "Rivendell University", "Meridian Health Authority"),
        ),
        EntityType(
            "role", "Role",
            "a job title or professional role — an occupation or position, without a person's name",
            ("Software Engineer", "Chief Executive Officer", "Data Scientist"),
            counter_examples=("the team", "employees", "candidates"),
        ),
    )
)