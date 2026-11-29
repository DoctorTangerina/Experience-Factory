"""Lesson Learned proposals: what the Analyst proposes for the Packager to admit (#3, BS-004).

The Analyst asks the model the Organization set for the Lesson Learned proposal step (ADR-0005)
for candidate lessons, then enforces "no Goal, no Lesson" itself (ADR-0003): a candidate keeps only
its links to the Task's selected Goals in force and only its citations that name a span of the
Task's Trace or a claim of its Evidence Pack, and a candidate left with no Goal or no citation is
not proposed. A proposal carries the Task's Characterization.

A proposal is not a Package. The Analyst never writes the Experience Base (ADR-0001): proposals
wait for the Packager to admit them as Lessons Learned, and until then Trace retention keeps the
spans they cite. Only the four written package types can be proposed (ADR-0012).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from experience_factory.packages import PackageType

if TYPE_CHECKING:
    from experience_factory.data_packages import Characterization
    from experience_factory.gqm import Goal

PROPOSABLE_TYPES: tuple[PackageType, ...] = (
    PackageType.PRODUCT,
    PackageType.PROCESS,
    PackageType.TOOL,
    PackageType.MANAGEMENT,
)
"""The package types a Lesson Learned may be proposed as. Relationship Packages are computed from
Data Packages and Data Packages come from extraction, so no LLM writes either (ADR-0003)."""


def claim_reference(task_id: str, claim_id: str) -> str:
    """The reference a Lesson Learned cites a claim of the Task's Evidence Pack by."""
    return f"{task_id}#claim-{claim_id}"


@dataclass(frozen=True)
class LessonLearnedProposal:
    """A lesson the Analyst proposed from one analysis of the Task `task_id`.

    `goals` are the selected Goals in force it serves, at the versions the Task selected, without
    their Questions. `evidence` cites the Trace spans (`<task id>#span-<n>`) and Evidence Pack
    claims (`<task id>#claim-<claim id>`) it rests on. `characterization` is the Task's, and
    `model` the one that actually proposed it.
    """

    task_id: str
    statement: str
    package_type: PackageType
    goals: tuple[Goal, ...]
    evidence: tuple[str, ...]
    characterization: Characterization
    model: str
    proposed_at: datetime


@dataclass(frozen=True)
class CandidateLesson:
    """A lesson as the model proposed it, before "no Goal, no Lesson" is enforced."""

    statement: str
    package_type: PackageType
    goal_ids: tuple[str, ...]
    evidence: tuple[str, ...]


def screen(
    candidate: CandidateLesson, goals: Mapping[str, Goal], citable: Iterable[str]
) -> tuple[tuple[Goal, ...], tuple[str, ...]] | None:
    """The Goals and citations `candidate` keeps, or None if it keeps no Goal or no citation.

    `goals` are the Task's selected Goals in force by id, at the versions the Task selected, and
    `citable` the references its Trace spans and Evidence Pack claims are cited by. Duplicates are
    kept once, in the order the model gave them."""
    resolvable = set(citable)
    kept_goals = tuple(goals[g] for g in dict.fromkeys(candidate.goal_ids) if g in goals)
    kept_evidence = tuple(ref for ref in dict.fromkeys(candidate.evidence) if ref in resolvable)
    if not kept_goals or not kept_evidence:
        return None
    return kept_goals, kept_evidence
