"""What one analysis of a Task knows, and how the Analyst's LLM steps see it.

The Outcome, Lesson Learned and GQM proposal steps (`outcomes`, `lessons`, `gqm_proposals`) all work
from the same `TaskAnalysis`: they build their prompts from its documents, and their answers may
cite only what it holds.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Container, Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from experience_factory.evidence_packs import ClaimReference, encode_pack
from experience_factory.traces import encode_event

if TYPE_CHECKING:
    from experience_factory.claim_cross_check import ClaimTraceMismatch
    from experience_factory.data_packages import DataPackageRecord
    from experience_factory.evidence_packs import EvidencePack
    from experience_factory.foundation_model import Spend
    from experience_factory.gqm import Goal
    from experience_factory.objective_metrics import TaskEvidence
    from experience_factory.outcomes import DownstreamSignal, GoalAssessment
    from experience_factory.traces import JsonValue, Trace, TraceSpan


@dataclass(frozen=True)
class SelectedGoal:
    """A Goal the Task selected that is still in force: at the version the Task `selected`, without
    its Questions, and at the version `in_force`, with its Questions and Metrics in force."""

    selected: Goal
    in_force: Goal


@dataclass(frozen=True)
class TaskAnalysis:
    """One analysis of the Task `task_id`, once its Metrics are extracted.

    `goals` are the Task's selected Goals in force, in the order selected. `records` are the Task's
    Data Package records, `mismatches` its claim/Trace mismatches and `signals` its downstream
    signals in the order reported. `assessments` are the Outcome assessments this analysis made,
    None if it made none (yet). `on_spend` learns what each model call of the analysis used.
    """

    task_id: str
    goals: tuple[SelectedGoal, ...]
    evidence: TaskEvidence
    records: tuple[DataPackageRecord, ...]
    mismatches: tuple[ClaimTraceMismatch, ...]
    signals: tuple[DownstreamSignal, ...]
    on_spend: Callable[[Spend], None]
    assessments: tuple[GoalAssessment, ...] | None = None

    @property
    def citable_claims(self) -> list[str]:
        """The references the claims of the Task's Evidence Pack are cited by."""
        pack = self.evidence.evidence_pack
        if pack is None:
            return []
        return [str(ClaimReference(self.task_id, claim.id)) for claim in pack.claims]

    @property
    def citable(self) -> set[str]:
        """The references a proposal may cite: the Task's Trace spans and Evidence Pack claims. An
        Outcome assessment may also cite its downstream signals."""
        return {span.reference for span in self.evidence.trace.spans}.union(self.citable_claims)

    def goal_document(self, goal: SelectedGoal) -> dict[str, JsonValue]:
        """A Goal, at the version the Task selected, and the Task's Metric values for it (from the
        version in force, which holds its Metrics) as LLM input."""
        metric_ids = {
            metric.id for question in goal.in_force.questions for metric in question.metrics
        }
        statement = goal.selected.statement
        return {
            "goal": {
                "purpose": statement.purpose,
                "issue": statement.issue,
                "object": statement.object,
                "viewpoint": statement.viewpoint,
            },
            "metric_values": [
                {
                    "metric": record.metric.name,
                    "definition": record.metric.definition.text,
                    "value": record.value,
                    "judged": record.is_judged,
                }
                for record in self.records
                if record.metric.id in metric_ids
            ],
        }

    def evidence_document(self) -> dict[str, JsonValue]:
        """The Task's Trace spans, Evidence Pack and claim/Trace mismatches as LLM input, with the
        references its spans and claims are cited by."""
        trace = self.evidence.trace
        return {
            "trace": trace_document(trace, identify=lambda span: span.reference),
            "trace_is_reduced": trace.is_reduced,
            "evidence_pack": pack_document(self.evidence.evidence_pack),
            "citable_claims": [*self.citable_claims],
            "claim_trace_mismatches": [
                {
                    "claim": mismatch.claim_id,
                    "evidence_item": mismatch.evidence_id,
                    "command": mismatch.command,
                    "reasons": [reason.value for reason in mismatch.reasons],
                    "span": mismatch.span,
                }
                for mismatch in self.mismatches
            ],
        }

    def proposal_document(self, *, with_questions: bool = False) -> dict[str, JsonValue]:
        """What the proposal steps propose from, as LLM input: the selected Goals in force with the
        Task's Metric values for them (and their Questions and Metrics in force if
        `with_questions`), its evidence, mismatches and downstream signals, and this analysis's
        Outcome assessments."""
        return {
            "goals": [
                {
                    "id": goal.selected.id,
                    **self.goal_document(goal),
                    **({"questions": _questions_document(goal.in_force)} if with_questions else {}),
                }
                for goal in self.goals
            ],
            **self.evidence_document(),
            "downstream_signals": [signal_document(signal) for signal in self.signals],
            "outcome": None
            if self.assessments is None
            else [
                {
                    "goal": assessment.goal_id,
                    "rating": assessment.rating.value,
                    "reasoning": assessment.reasoning,
                }
                for assessment in self.assessments
            ],
        }


def keep_citations(cited: Iterable[str], citable: Container[str]) -> tuple[str, ...]:
    """The references in `cited` that are `citable`, once each in the order given."""
    return tuple(reference for reference in dict.fromkeys(cited) if reference in citable)


def trace_document(trace: Trace, *, identify: Callable[[TraceSpan], str | int]) -> list[JsonValue]:
    """The Trace's spans as LLM input, each under the name `identify` gives it."""
    return [{"span": identify(span), **encode_event(span.event)} for span in trace.spans]


def pack_document(pack: EvidencePack | None) -> JsonValue:
    """The Evidence Pack, if any, as LLM input."""
    return None if pack is None else json.loads(encode_pack(pack))


def signal_document(signal: DownstreamSignal) -> dict[str, JsonValue]:
    """A downstream signal as LLM input."""
    return {
        "kind": signal.kind.value,
        "reference": signal.reference,
        "reported_at": signal.reported_at.isoformat(),
    }


def _questions_document(goal: Goal) -> list[JsonValue]:
    """A Goal's Questions in force and their Metrics in force, as LLM input."""
    return [
        {
            "id": question.id,
            "text": question.text,
            "metrics": [
                {
                    "name": metric.name,
                    "definition": metric.definition.text,
                    "kind": metric.definition.kind.value,
                    "computation": metric.definition.computation,
                }
                for metric in question.metrics
            ],
        }
        for question in goal.questions
    ]
