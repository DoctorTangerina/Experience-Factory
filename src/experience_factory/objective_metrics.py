"""The computations Objective Metrics name: deterministic code over a Task's evidence (ADR-0009).

An Objective Metric's definition may name one of these computations by its id. The Analyst runs it
to measure the Metric for each finished Task. An Objective Metric that names none is not extracted
yet. Choosing a computation is part of a Metric's definition, so switching a Metric to another
computation creates a new Metric version.

Once an id is in use its meaning is frozen: fix its code only to do what its docstring says, and
put a different measurement under a new id.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from experience_factory.claim_cross_check import cross_check
from experience_factory.evidence_packs import EvidencePack
from experience_factory.traces import ToolCall, Trace


@dataclass(frozen=True)
class TaskEvidence:
    """What a computation measures a finished Task from: its whole Trace and its Evidence Pack,
    None if it has none."""

    trace: Trace
    evidence_pack: EvidencePack | None


def _tool_calls(evidence: TaskEvidence) -> float:
    """`trace.tool_calls`: the number of tool calls in the Trace, across all its segments."""
    return sum(isinstance(span.event, ToolCall) for span in evidence.trace.spans)


def _claim_trace_mismatches(evidence: TaskEvidence) -> float | None:
    """`evidence_pack.claim_trace_mismatches`: the number of Evidence Pack claims with at least one
    claim/Trace mismatch (`claim_cross_check`). Not measured for a Task with no Evidence Pack."""
    if evidence.evidence_pack is None:
        return None
    mismatches = cross_check(evidence.evidence_pack, evidence.trace)
    return len({mismatch.claim_id for mismatch in mismatches})


COMPUTATIONS: Mapping[str, Callable[[TaskEvidence], float | None]] = {
    "trace.tool_calls": _tool_calls,
    "evidence_pack.claim_trace_mismatches": _claim_trace_mismatches,
}
"""Computations over a Task's evidence, by id: what each id counts or measures. A computation
answers None for a Task it cannot measure, and the Analyst then records no value."""


def is_known_computation(computation: str) -> bool:
    """Whether `computation` is the id of a computation the Analyst can run."""
    return computation in COMPUTATIONS
