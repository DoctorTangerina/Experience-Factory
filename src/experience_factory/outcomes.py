"""Outcomes: how well a Task went, judged per Goal, and revised when later signals arrive (#3,
BS-003).

The Analyst infers a Task's Outcome at the end of each analysis: one assessment per selected Goal in
force, rating the Task `positive`, `mixed` or `negative` for that Goal, made by the model the
Organization configured for the Outcome step (ADR-0005). Each completed analysis records the
Outcome's next revision; earlier revisions are kept, so the Outcome's history stays auditable.

A downstream signal, such as a revert of the Task's change, arrives after the Task ended. Reporting
one queues the Task for the Analyst again, and the re-analysis revises the Outcome with the signal
taken into account. Which other signals count, and how human judgment weighs against inferred
assessments, are not decided yet (#3, BS-003 Unresolved behavior).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum


class TaskNeverEndedError(ValueError):
    """A downstream signal names a Task that has never ended. Signals report what happened to a
    Task's change after the Task ended, so one for a Task still open for the first time is
    refused."""


class ExperienceFactoryStep(StrEnum):
    """An LLM step of the Experience Factory whose model the Organization configures (ADR-0005).
    Judged Metrics are not among them: each names its judge in its own definition."""

    OUTCOME_ASSESSMENT = "outcome_assessment"
    """The Analyst's assessment of a Task's Outcome per Goal."""

    LESSON_PROPOSAL = "lesson_proposal"
    """The Analyst's proposal of Lessons Learned for the Packager to admit."""

    GQM_PROPOSAL = "gqm_proposal"
    """The Analyst's proposal of Questions and Metrics for a human to approve. Its model is also the
    judge of the Judged Metrics it proposes (ADR-0013)."""


class OutcomeRating(StrEnum):
    """How well a Task went for one Goal."""

    POSITIVE = "positive"
    MIXED = "mixed"
    NEGATIVE = "negative"


class AssessmentSource(StrEnum):
    """Where a Goal's assessment came from. Human judgment, which weighs more, is not built yet."""

    INFERRED = "inferred"
    """Inferred by the Analyst from the Task's evidence and downstream signals."""


class DownstreamSignalKind(StrEnum):
    """What a downstream signal reports about a Task's change after the Task ended."""

    REVERT = "revert"
    """The Task's change was reverted."""


def signal_reference(task_id: str, number: int) -> str:
    """The reference an Outcome assessment cites a downstream signal of the Task by. A Task's
    signals are numbered from 1 in the order they were reported."""
    return f"{task_id}#signal-{number}"


@dataclass(frozen=True)
class DownstreamSignal:
    """A signal about a Task that arrived after it ended: its kind, a reference to what it is
    about (such as the reverting commit), and when it was reported."""

    kind: DownstreamSignalKind
    reference: str
    reported_at: datetime


@dataclass(frozen=True)
class GoalAssessment:
    """How well a Task went for the Goal `goal_id`, at the version the Task selected.

    `evidence` cites the Trace spans (`<task id>#span-<n>`), Evidence Pack claims
    (`<task id>#claim-<claim id>`) and downstream signals (`<task id>#signal-<n>`) of the Task it
    rests on, possibly none. Trace retention does not keep the spans it cites. `model` is the model
    that actually produced it.
    """

    goal_id: str
    goal_version: int
    rating: OutcomeRating
    reasoning: str
    evidence: tuple[str, ...]
    source: AssessmentSource
    model: str


@dataclass(frozen=True)
class Outcome:
    """One revision of a Task's Outcome: its assessments, one per Goal in the order the Task
    selected them, and the downstream signals it took into account, in the order reported.
    Revisions are numbered from 1."""

    task_id: str
    revision: int
    assessed_at: datetime
    assessments: tuple[GoalAssessment, ...]
    downstream_signals: tuple[DownstreamSignal, ...]
