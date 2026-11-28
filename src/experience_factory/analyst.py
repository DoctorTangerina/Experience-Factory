"""The Analyst: the Experience Factory role that examines one finished Task (#3, AS-001).

Ending a Task queues it for the Analyst, in the database and atomically with the end, and starts a
detached worker process that analyses it (ADR-0004). The Analyst is a code-driven workflow in that
worker, never a harness session (ADR-0005) and never inside a Project Agent's session (ADR-0001).
Work left in the queue, because the worker crashed, failed or never started, is analysed by the
scheduled run. Tasks are analysed one at a time, synchronously; a Task whose analysis fails stays
queued and does not hold up the others.

Analysing a Task answers the Questions of its selected Goals in force: each Objective Metric that
names a computation is computed from the Task's Trace and recorded in the Data Packages. Judged
Metrics, the claim/Trace cross-check, Outcomes and Lessons Learned come in later tickets.

How a Task reopened after its analysis is analysed again is not decided yet
(docs/pending-decisions.md). For now every end queues the Task, and its analysis records only the
Metric values the Task does not have yet, so the values of an earlier analysis are kept.
"""

from __future__ import annotations

import contextlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from experience_factory.data_packages import DuplicateValueError
from experience_factory.gqm import MetricKind
from experience_factory.objective_metrics import TRACE_COMPUTATIONS
from experience_factory.tasks import require_task

if TYPE_CHECKING:
    from experience_factory.data_packages import DataPackages
    from experience_factory.gqm import GqmPlan, Metric
    from experience_factory.storage import AnalysisStore, TaskStore
    from experience_factory.tasks import Task
    from experience_factory.traces import Trace, Traces


class AnalysisFailedError(Exception):
    """The analysis of one or more queued Tasks failed. Each stays queued, so the next run retries
    it, and the other queued Tasks were analysed regardless.

    `failures` maps the id of each Task whose analysis failed to the error it failed with, in the
    order the Tasks were queued.
    """

    def __init__(self, failures: Mapping[str, Exception]) -> None:
        self.failures: Mapping[str, Exception] = dict(failures)
        listed = "; ".join(f"{task_id}: {error!r}" for task_id, error in self.failures.items())
        super().__init__(f"the analysis of {len(self.failures)} Task(s) failed: {listed}")


@dataclass(frozen=True)
class QueuedAnalysis:
    """A Task waiting in the analysis queue. `ticket` tells this end of the Task apart from a later
    one, which queues the Task again."""

    task_id: str
    ticket: int


class Analyst:
    """Analyses the Tasks queued for it, one at a time."""

    def __init__(
        self,
        store: AnalysisStore,
        tasks: TaskStore,
        plan: GqmPlan,
        traces: Traces,
        data_packages: DataPackages,
    ) -> None:
        self._store = store
        self._tasks = tasks
        self._plan = plan
        self._traces = traces
        self._data_packages = data_packages

    def queued(self) -> list[str]:
        return [queued.task_id for queued in self._store.queued_for_analysis()]

    def run(self, task_id: str | None) -> None:
        """Analyse the Task with id `task_id` if it is queued, or every queued Task if None, in the
        order queued. A queued Task that has been reopened stays queued until it ends again.

        A Task leaves the queue only once its analysis has completed, so one whose analysis fails,
        or whose worker dies, is retried by the next run; the values it recorded before are kept.
        A failure does not hold up the other queued Tasks: they are analysed first, then
        AnalysisFailedError names every Task that failed.
        """
        if task_id is not None:
            require_task(self._tasks, task_id)
        failures: dict[str, Exception] = {}
        for queued in self._store.queued_for_analysis():
            if task_id is not None and queued.task_id != task_id:
                continue
            task = require_task(self._tasks, queued.task_id)
            if task.is_open:
                continue
            try:
                self._analyse(task)
            except Exception as error:
                failures[task.id] = error
                continue
            self._store.remove_from_analysis_queue(queued)
        if failures:
            raise AnalysisFailedError(failures)

    def _analyse(self, task: Task) -> None:
        selected = set(self._store.selected_goal_ids(task.id))
        if not selected:
            # No start was recorded, so the Task has no Goals to answer (ADR-0008).
            return
        trace = self._traces.trace(task.id)
        for goal in self._plan.selectable_project_goals(task.project):
            if goal.id not in selected:
                continue
            for question in goal.questions:
                for metric in question.metrics:
                    self._extract(task, metric, trace)

    def _extract(self, task: Task, metric: Metric, trace: Trace) -> None:
        definition = metric.definition
        if definition.kind is not MetricKind.OBJECTIVE or definition.computation is None:
            return
        # A Trace computation measures the whole Trace. Once retention has reduced it, only the
        # values extracted before are kept (CONTEXT.md, Trace).
        if trace.is_reduced:
            return
        value = TRACE_COMPUTATIONS[definition.computation](trace)
        # If an earlier analysis of the Task already recorded the value, that value is kept.
        with contextlib.suppress(DuplicateValueError):
            self._data_packages.record_metric_value(
                task.id,
                metric_id=metric.id,
                metric_version=metric.version,
                value=value,
                judged_by_model=None,
            )
