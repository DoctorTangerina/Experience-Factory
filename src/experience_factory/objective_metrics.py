"""The computations Objective Metrics name: deterministic code over a Task's evidence (#17).

An Objective Metric's definition may name one of these computations by its id. The Analyst runs it
to measure the Metric for each finished Task. An Objective Metric that names none is not extracted
yet. Adding a computation here is a code change; choosing one for a Metric is part of the Metric's
definition, so switching a Metric to another computation creates a new Metric version.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping

from experience_factory.traces import ToolCall, Trace


def _tool_calls(trace: Trace) -> float:
    return sum(isinstance(span.event, ToolCall) for span in trace.spans)


TRACE_COMPUTATIONS: Mapping[str, Callable[[Trace], float]] = {
    "trace.tool_calls": _tool_calls,
}
"""Computations over a Task's whole Trace, by id: what each id counts or measures."""


def is_known_computation(computation: str) -> bool:
    """Whether `computation` is the id of a computation the Analyst can run."""
    return computation in TRACE_COMPUTATIONS
