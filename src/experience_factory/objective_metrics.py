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

from experience_factory.traces import ToolCall, Trace


def _tool_calls(trace: Trace) -> float:
    """`trace.tool_calls`: the number of tool calls in the Trace, across all its segments."""
    return sum(isinstance(span.event, ToolCall) for span in trace.spans)


TRACE_COMPUTATIONS: Mapping[str, Callable[[Trace], float]] = {
    "trace.tool_calls": _tool_calls,
}
"""Computations over a Task's whole Trace, by id: what each id counts or measures."""


def is_known_computation(computation: str) -> bool:
    """Whether `computation` is the id of a computation the Analyst can run."""
    return computation in TRACE_COMPUTATIONS
