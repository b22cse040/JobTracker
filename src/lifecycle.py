"""Mail lifecycle status taxonomy and the gate that classifies a message.

Every mail is classified into exactly one status. Only `NOT_RELEVANT` mail is
dropped by the JSONL writer; every other status is a real event in a job
application. `action_required` is asked separately, and only for the statuses
where the applicant might have to do something.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator

from choice_backend import ChoiceBackend

APPLIED = "Applied"
ASSESSMENT = "Assessment"
INTERVIEW = "Interview"
COMMUNICATION = "Communication"
REJECTION = "Rejection"
OFFER = "Offer"
NOT_RELEVANT = "Not-Relevant"

STATUS_CRITERIA: dict[str, str] = {
    APPLIED: "An application confirmation: the employer acknowledges it received the application.",
    ASSESSMENT: "A take-home assignment, online test, coding challenge or case study the applicant must complete.",
    INTERVIEW: "An interview invitation, scheduling request, or progression to an interview stage.",
    COMMUNICATION: "Any other employer or recruiter message: a task to complete, or information to note.",
    REJECTION: "The application was rejected or the company is not moving forward.",
    OFFER: "A job offer, compensation details, a background check, or a contract.",
    NOT_RELEVANT: "A newsletter, job alert, advertisement, marketing, or unrelated personal message.",
}

STATUS_INSTRUCTION = (
    "The passage above is one email. Which single status best describes where it belongs "
    "in a job application? Choose the most specific status that applies."
)

# Statuses where the applicant may have to act.
ACTION_STATUSES = frozenset({ASSESSMENT, INTERVIEW, COMMUNICATION})

ACTION_CRITERIA: dict[str, str] = {
    "yes": "The applicant must act: complete an assessment, schedule or attend an interview, or reply.",
    "no": "No action is needed; the message is information only.",
}
ACTION_INSTRUCTION = (
    "Does the passage above require the applicant to take an action, such as completing an "
    "assessment, scheduling or attending an interview, or replying?"
)
ACTION_THRESHOLD = 0.5


class LifecycleDecision(BaseModel):
    """The gate's verdict for one message.

    Validated so a decision can never carry a status outside the taxonomy or a
    probability outside `[0, 1]` — the classifier's raw output is model-produced,
    so it is a trust boundary rather than something to assume well-formed.
    """

    model_config = ConfigDict(frozen=True)

    status: str = Field(description="One of the lifecycle statuses, e.g. 'Interview' or 'Not-Relevant'")
    action_required: bool = Field(description="Whether the applicant must act on this message")
    probability: float = Field(
        ge=0.0, le=1.0, description="The chosen status's probability from the model"
    )

    @field_validator("status")
    @classmethod
    def _known_status(cls, value: str) -> str:
        if value not in STATUS_CRITERIA:
            raise ValueError(f"unknown lifecycle status {value!r}; expected one of {sorted(STATUS_CRITERIA)}")
        return value

    @property
    def is_relevant(self) -> bool:
        return self.status != NOT_RELEVANT


async def classify_lifecycle(backend: ChoiceBackend, text: str) -> LifecycleDecision:
    """Classify `text` into the lifecycle taxonomy.

    `action_required` is only asked for statuses where an action is possible;
    every other status forces it to False without a second request.
    """
    probs = (await backend.choose_many(text, [STATUS_INSTRUCTION], STATUS_CRITERIA))[0]
    status, probability = max(probs.items(), key=lambda item: item[1])
    if status not in ACTION_STATUSES:
        return LifecycleDecision(status=status, action_required=False, probability=probability)
    action = (await backend.choose_many(text, [ACTION_INSTRUCTION], ACTION_CRITERIA))[0]
    return LifecycleDecision(
        status=status,
        action_required=action.get("yes", 0.0) >= ACTION_THRESHOLD,
        probability=probability,
    )
