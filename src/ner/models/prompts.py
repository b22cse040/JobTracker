"""Prompt surface shared by every `ChoiceBackend`.

These constants describe every label and every question `NERModel` poses. They
are provider-agnostic: the same text is sent through Jev's decision endpoint or
any other model that answers `choice` questions, so changing how an entity is
described, or how a question is worded, only ever happens here.
"""

from __future__ import annotations

# Control labels shared by NERModel and the prompt text.
NONE = "none"
MIXED = "mixed"
PARTIAL = "partial"
NONE_OPTION = "NONE"

# The Decisions API accepts at most 128 named questions per request.
MAX_QUESTIONS = 128

# --- Label descriptions -------------------------------------------------------

NONE_DESC = (
    "none of the above: ordinary words or sentences, dates, numbers, amounts, "
    "phone numbers, emails, URLs, job titles, product names, etc., containing no {titles}"
)
MIXED_DESC = (
    "contains one or more {titles} but also other words (verbs, prepositions, "
    "titles, modifiers); not a single complete entity"
)
PARTIAL_DESC = "a truncated piece of an entity, e.g. part of a name with the beginning or end cut off"

# --- Question templates -------------------------------------------------------

SEGMENT_INSTRUCTION = (
    "In the passage above, which category best describes the whole fragment「{frag}」? "
    "Judge only this fragment: is it exactly one complete entity?"
)

NOMINATE_INSTRUCTION = (
    "In the fragment「{seg}」above, which option is exactly one complete「{title}」? {criterion}. "
    "The option must be the complete{title} itself, not truncated and without extra words; "
    "if there is no such option, choose NONE."
)
NOMINATE_GROUP_INSTRUCTION = (
    "In the fragment「{seg}」above, which option is exactly one complete entity and belongs to "
    "one of the following types?\n{criteria}\n"
    "The option must be the complete entity itself, not truncated and without extra words; "
    "if there is no such option, choose NONE."
)
BOUNDARY_REFINE_INSTRUCTION = (
    "Into the「{orig}」occurrence above, which option is exactly one complete「{title}」? {criterion}. "
    "The boundary follows this type's definition and examples: usually no extra joining "
    "words, prepositions, pronouns, articles, quantifiers or modifiers, and not truncated; "
    "keep those words only when the name itself or the definition/examples include them."
)
RETYPE_INSTRUCTION = (
    "What is the most precise category for「{span}」above? Choose the more specific type when it applies."
)

# Extra whitespace variations used to resample a close call without rewording it.
VOTE_SUFFIXES = (" ", "\n", "  ")
