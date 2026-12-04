"""Lesson Learned admission: the Packager brings the Analyst's proposals into the Experience Base
(#4, BS-008, ADR-0001).

"No Goal, no Lesson" (ADR-0003) holds at admission too: a proposal whose Goals all went out of force
since it was proposed is declined. Admission never waits for the Analyst: it admits what is already
proposed. Each proposal becomes its own Lesson Learned, so re-analyses of one Task can leave it with
several that say the same; `provenance` names the Task, so they are not a recurrence across Tasks.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from experience_factory.gqm import ApprovalState, GqmElement
from experience_factory.packages import (
    ApplicabilityScope,
    Package,
    PackageState,
    Provenance,
    StateChange,
)
from experience_factory.tasks import require_task

if TYPE_CHECKING:
    from experience_factory.gqm import Goal, GqmPlan
    from experience_factory.lessons import LessonLearnedProposal
    from experience_factory.storage import LessonProposalStore, TaskStore


class LessonAdmission:
    """Admits the Analyst's Lesson Learned proposals to the Experience Base."""

    def __init__(self, store: LessonProposalStore, tasks: TaskStore, plan: GqmPlan) -> None:
        self._store = store
        self._tasks = tasks
        self._plan = plan

    def admit_all(self) -> None:
        """Admit every proposal awaiting admission."""
        for proposal in self._store.lesson_proposals_awaiting_admission():
            self._admit(proposal)

    def admit_predecessors_of(self, task_id: str) -> None:
        """Admit the proposals awaiting admission of the Task's Predecessor Tasks, and no others."""
        predecessor_ids = require_task(self._tasks, task_id).predecessor_ids
        for proposal in self._store.lesson_proposals_awaiting_admission():
            if proposal.task_id in predecessor_ids:
                self._admit(proposal)

    def _admit(self, proposal: LessonLearnedProposal) -> None:
        """Admit `proposal`, or decline it if it serves no Goal in force any more."""
        if any(self._is_in_force(goal) for goal in proposal.goals):
            self._store.admit_lesson_proposal(proposal.id, self._lesson(proposal))
        else:
            self._store.decline_lesson_proposal(proposal.id)

    def _is_in_force(self, goal: Goal) -> bool:
        return self._plan.approval_state(GqmElement.GOAL, goal.id) is ApprovalState.APPROVED

    def _lesson(self, proposal: LessonLearnedProposal) -> Package:
        """The Lesson Learned `proposal` is admitted as, which applies to its own Project only."""
        project = require_task(self._tasks, proposal.task_id).project
        return Package(
            id=uuid.uuid4().hex,
            type=proposal.package_type,
            title=proposal.statement,
            summary=proposal.statement,
            content=proposal.statement,
            scope=ApplicabilityScope(project=project, attributes={}),
            goal_ids=tuple(goal.id for goal in proposal.goals),
            evidence=proposal.evidence,
            provenance=Provenance(project=project, task_ids=(proposal.task_id,)),
            history=(StateChange(PackageState.LESSON_LEARNED, "proposed by the Analyst"),),
        )
