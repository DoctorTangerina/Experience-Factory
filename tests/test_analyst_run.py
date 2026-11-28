"""BS-005 and BS-001 (Objective Metrics): ending a Task queues it for the Analyst, which runs in a
separate worker process and records Objective Metric values computed from the Task's Trace in the
Data Packages. Driven through the core public API, the way a Harness Adapter, the detached worker
and the scheduled timer would."""

import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from experience_factory import (
    AnalysisFailedError,
    Claim,
    ClaimStatus,
    EvidenceItem,
    EvidencePack,
    Goal,
    Judge,
    Manifest,
    Metric,
    MetricKind,
    PlanLedger,
    Prompt,
    Rationale,
    RisksAndAssumptions,
    Task,
    ToolCall,
    TraceSegment,
    UnknownComputationError,
    UnknownTaskError,
    open_experience_base,
)
from experience_factory.cli import main
from tests.support import (
    CHARACTERIZATION,
    PROJECT,
    ArrangeableExperienceBase,
    FakeHarnessAdapter,
    define_project_goal,
    open_arrangeable_experience_base,
)

TOOL_CALLS = "trace.tool_calls"


def _tool_calls(count: int) -> tuple[ToolCall, ...]:
    return tuple(
        ToolCall(tool="bash", arguments={"command": f"step {n}"}, result="ok")
        for n in range(1, count + 1)
    )


def _segment(tool_calls: int) -> TraceSegment:
    return TraceSegment(
        events=(Prompt("Fix the flaky test"), *_tool_calls(tool_calls)), end_state="completed"
    )


def _tool_calls_metric(experience_base: ArrangeableExperienceBase, goal: Goal) -> Metric:
    question = experience_base.add_question(goal.id, text="How many tool calls does a Task make?")
    return experience_base.add_metric(
        question.id,
        name="tool calls per Task",
        definition="Number of tool calls in the Task's Trace.",
        kind=MetricKind.OBJECTIVE,
        computation=TOOL_CALLS,
    )


class RecordingWorker:
    """Stands in for the detached worker process: records each Task it was started for."""

    def __init__(self) -> None:
        self.started_for: list[str] = []

    def __call__(self, task_id: str) -> None:
        self.started_for.append(task_id)


def _started_task(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    *,
    goal_ids: list[str],
) -> Task:
    task = adapter.start_session()
    experience_base.record_task_start(
        task.id, characterization=CHARACTERIZATION, goal_ids=goal_ids, holdout=False
    )
    return task


PACK = EvidencePack(
    claims=(
        Claim(
            id="CLM-001",
            requirement="The flaky test passes",
            status=ClaimStatus.PASS,
            evidence_ids=("EVD-001",),
            source="issue #1",
            verification="pytest tests/test_io.py",
        ),
    ),
    plan=PlanLedger(
        conceptual_plan="Rerun the test alone, then fix the race",
        executed_approach="Reran the test alone, then fixed the race",
        deviations=(),
    ),
    rationale=Rationale(approach_taken="Fix the race", rejected_alternatives=(), trade_offs=()),
    exploration_archive=(),
    risks=RisksAndAssumptions(risks=(), assumptions=()),
    manifest=Manifest(
        overall_status=ClaimStatus.PASS,
        producer="claude-code",
        evidence=(
            EvidenceItem(
                id="EVD-001",
                category="test",
                status=ClaimStatus.PASS,
                claim_ids=("CLM-001",),
                command="uv run pytest tests/test_io.py",
                exit_code=0,
            ),
        ),
    ),
)


# BS-005: Analysis starts when a Task ends


def test_ending_a_task_queues_it_for_the_analyst(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = adapter.start_session()
    adapter.hand_over(task, _segment(tool_calls=3))
    adapter.submit(task, PACK)

    adapter.end_task(task)

    assert experience_base.queued_for_analysis() == [task.id]


def test_ending_a_task_starts_the_analyst_worker_for_it(db_path: Path) -> None:
    worker = RecordingWorker()
    with open_arrangeable_experience_base(db_path, start_analyst=worker) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        task = adapter.start_session()
        adapter.hand_over(task, _segment(tool_calls=3))

        adapter.end_task(task)

    assert worker.started_for == [task.id]


# BS-001: An Objective Metric value is recorded from the Trace


def test_the_analyst_records_an_objective_metric_value_computed_from_the_trace(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
    metric = _tool_calls_metric(experience_base, goal)
    task = _started_task(experience_base, adapter, goal_ids=[goal.id])
    adapter.hand_over(task, _segment(tool_calls=14))
    adapter.end_task(task)

    experience_base.run_analyst(task.id)

    [record] = experience_base.data_package_records()
    assert (record.task_id, record.metric.id, record.value) == (task.id, metric.id, 14)
    assert experience_base.queued_for_analysis() == []


def test_the_analyst_answers_only_the_metrics_in_force_of_the_tasks_selected_goals(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    selected = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
    in_force = _tool_calls_metric(experience_base, selected)
    experience_base.propose_metric(
        in_force.question_id,
        name="tool calls per Task, proposed",
        definition="Number of tool calls in the Task's Trace.",
        kind=MetricKind.OBJECTIVE,
        computation=TOOL_CALLS,
    )
    not_selected = define_project_goal(experience_base, PROJECT, issue="long Tasks")
    _tool_calls_metric(experience_base, not_selected)
    task = _started_task(experience_base, adapter, goal_ids=[selected.id])
    adapter.hand_over(task, _segment(tool_calls=2))
    adapter.end_task(task)

    experience_base.run_analyst(task.id)

    assert [r.metric.id for r in experience_base.data_package_records()] == [in_force.id]


def test_an_objective_metric_naming_no_computation_and_a_judged_metric_get_no_value_yet(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
    question = experience_base.add_question(goal.id, text="How did the Task go?")
    experience_base.add_metric(
        question.id,
        name="tool calls per Task",
        definition="Number of tool calls in the Task's Trace.",
        kind=MetricKind.OBJECTIVE,
    )
    experience_base.add_metric(
        question.id,
        name="plan quality",
        definition="How sound the Task's plan was.",
        kind=MetricKind.JUDGED,
        rubric="1: no plan ... 5: a plan that anticipated every failure",
        judge=Judge(provider="anthropic", model="claude-haiku-5-5", effort="low"),
    )
    task = _started_task(experience_base, adapter, goal_ids=[goal.id])
    adapter.hand_over(task, _segment(tool_calls=2))
    adapter.end_task(task)

    experience_base.run_analyst(task.id)

    assert experience_base.data_package_records() == []
    assert experience_base.queued_for_analysis() == []


def test_a_task_with_no_recorded_start_is_analysed_without_recording_values(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = adapter.start_session()
    adapter.hand_over(task, _segment(tool_calls=2))
    adapter.end_task(task)

    experience_base.run_analyst(task.id)

    assert experience_base.data_package_records() == []
    assert experience_base.queued_for_analysis() == []


def test_a_trace_that_spans_several_sessions_is_measured_whole(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
    _tool_calls_metric(experience_base, goal)
    task = _started_task(experience_base, adapter, goal_ids=[goal.id])
    adapter.hand_over(task, _segment(tool_calls=9))
    adapter.hand_over(task, _segment(tool_calls=5))
    adapter.end_task(task)

    experience_base.run_analyst(task.id)

    assert [r.value for r in experience_base.data_package_records()] == [14]


# Queued work survives a crashed or missing worker and is retried by the scheduled run (ADR-0004)


def test_the_scheduled_run_analyses_every_task_still_queued(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
    _tool_calls_metric(experience_base, goal)
    first = _started_task(experience_base, adapter, goal_ids=[goal.id])
    adapter.hand_over(first, _segment(tool_calls=4))
    second = _started_task(experience_base, adapter, goal_ids=[goal.id])
    adapter.hand_over(second, _segment(tool_calls=7))
    adapter.end_task(first)
    adapter.end_task(second)

    experience_base.run_analyst()

    records = experience_base.data_package_records()
    assert [(r.task_id, r.value) for r in records] == [(first.id, 4), (second.id, 7)]
    assert experience_base.queued_for_analysis() == []


def test_queued_tasks_survive_closing_the_experience_base(db_path: Path) -> None:
    with open_arrangeable_experience_base(db_path) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        task = adapter.start_session()
        adapter.end_task(task)

    with open_arrangeable_experience_base(db_path) as reopened:
        assert reopened.queued_for_analysis() == [task.id]


def test_running_the_analyst_for_one_task_leaves_the_others_queued(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    first = adapter.start_session()
    second = adapter.start_session()
    adapter.end_task(first)
    adapter.end_task(second)

    experience_base.run_analyst(second.id)

    assert experience_base.queued_for_analysis() == [first.id]


def test_running_the_analyst_for_a_task_that_does_not_exist_is_refused(
    experience_base: ArrangeableExperienceBase,
) -> None:
    with pytest.raises(UnknownTaskError):
        experience_base.run_analyst("no-such-task")


def test_the_cli_runs_the_analyst_over_the_queued_tasks(db_path: Path) -> None:
    with open_arrangeable_experience_base(db_path) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
        _tool_calls_metric(experience_base, goal)
        task = _started_task(experience_base, adapter, goal_ids=[goal.id])
        adapter.hand_over(task, _segment(tool_calls=14))
        adapter.end_task(task)

    exit_code = main(["--db", str(db_path), "analyst", "run"])

    assert exit_code == 0
    with open_arrangeable_experience_base(db_path) as experience_base:
        assert [r.value for r in experience_base.data_package_records()] == [14]
        assert experience_base.queued_for_analysis() == []


@pytest.mark.detached_worker
@pytest.mark.filterwarnings("ignore:subprocess .* is still running:ResourceWarning")
def test_ending_a_task_analyses_it_in_a_detached_worker_process(db_path: Path) -> None:
    with open_experience_base(db_path) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
        question = experience_base.add_question(goal.id, text="How many tool calls?")
        experience_base.add_metric(
            question.id,
            name="tool calls per Task",
            definition="Number of tool calls in the Task's Trace.",
            kind=MetricKind.OBJECTIVE,
            computation=TOOL_CALLS,
        )
        task = adapter.start_session()
        experience_base.record_task_start(
            task.id, characterization=CHARACTERIZATION, goal_ids=[goal.id], holdout=False
        )
        adapter.hand_over(task, _segment(tool_calls=14))

        adapter.end_task(task)

    deadline = time.monotonic() + 30
    while _queued_for_analysis(db_path) and time.monotonic() < deadline:
        time.sleep(0.05)
    with open_experience_base(db_path) as experience_base:
        assert experience_base.queued_for_analysis() == []
        assert [r.value for r in experience_base.data_package_records()] == [14]


def _queued_for_analysis(db_path: Path) -> list[str]:
    """What is queued now, read afresh as another process would."""
    with open_experience_base(db_path) as experience_base:
        return experience_base.queued_for_analysis()


# A Task ended again after a reopening (interim rule; docs/pending-decisions.md)


def test_a_task_reopened_before_its_analysis_stays_queued_until_it_ends_again(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
    _tool_calls_metric(experience_base, goal)
    task = _started_task(experience_base, adapter, goal_ids=[goal.id])
    adapter.hand_over(task, _segment(tool_calls=3))
    adapter.end_task(task)
    adapter.start_session(continues=task)

    experience_base.run_analyst()

    assert experience_base.data_package_records() == []
    assert experience_base.queued_for_analysis() == [task.id]


def test_a_task_ended_again_is_queued_again_and_keeps_the_values_already_recorded(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
    _tool_calls_metric(experience_base, goal)
    task = _started_task(experience_base, adapter, goal_ids=[goal.id])
    adapter.hand_over(task, _segment(tool_calls=14))
    adapter.end_task(task)
    experience_base.run_analyst(task.id)
    adapter.start_session(continues=task)
    adapter.hand_over(task, _segment(tool_calls=5))

    adapter.end_task(task)

    assert experience_base.queued_for_analysis() == [task.id]
    experience_base.run_analyst(task.id)
    assert [r.value for r in experience_base.data_package_records()] == [14]
    assert experience_base.queued_for_analysis() == []


def test_a_trace_reduced_by_retention_is_not_measured(db_path: Path) -> None:
    clock = FakeClock()
    with open_arrangeable_experience_base(db_path, clock=clock) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
        _tool_calls_metric(experience_base, goal)
        experience_base.set_trace_retention_window(PROJECT, timedelta(days=1))
        task = _started_task(experience_base, adapter, goal_ids=[goal.id])
        adapter.hand_over(task, _segment(tool_calls=14))
        adapter.end_task(task)
        clock.now += timedelta(days=2)
        experience_base.apply_trace_retention()

        experience_base.run_analyst(task.id)

        assert experience_base.data_package_records() == []
        assert experience_base.queued_for_analysis() == []


class FakeClock:
    """The time the core reads, moved forward by the test."""

    def __init__(self) -> None:
        self.now = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now


# The computation is part of an Objective Metric's definition


def test_a_metric_naming_a_computation_the_analyst_does_not_have_is_refused(
    experience_base: ArrangeableExperienceBase,
) -> None:
    goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
    question = experience_base.add_question(goal.id, text="How many tool calls?")

    with pytest.raises(UnknownComputationError):
        experience_base.add_metric(
            question.id,
            name="tool calls per Task",
            definition="Number of tool calls in the Task's Trace.",
            kind=MetricKind.OBJECTIVE,
            computation="trace.no_such_computation",
        )


def test_changing_a_metrics_computation_creates_a_new_version_that_names_it(
    experience_base: ArrangeableExperienceBase,
) -> None:
    goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
    question = experience_base.add_question(goal.id, text="How many tool calls?")
    metric = experience_base.add_metric(
        question.id,
        name="tool calls per Task",
        definition="Number of tool calls in the Task's Trace.",
        kind=MetricKind.OBJECTIVE,
    )

    redefined = experience_base.redefine_metric(
        metric.id,
        definition="Number of tool calls in the Task's Trace.",
        kind=MetricKind.OBJECTIVE,
        computation=TOOL_CALLS,
    )

    assert redefined.version == 2
    [held] = experience_base.metrics_in_force(question.id)
    assert (held.version, held.definition.computation) == (2, TOOL_CALLS)


# Crash recovery: a worker that dies or fails leaves its Task queued for the scheduled run


_WORKER_DYING_AFTER_FIRST_VALUE = """
import os
import sys
from pathlib import Path

from experience_factory.core import ExperienceBase
from experience_factory.sqlite_store import SqliteStore


class DiesAfterFirstValue(SqliteStore):
    recorded = False

    def add_metric_value(self, *args, **kwargs):
        if self.recorded:
            os._exit(137)  # the process dies with no clean-up, as on SIGKILL or power loss
        super().add_metric_value(*args, **kwargs)
        self.recorded = True


ExperienceBase(DiesAfterFirstValue(Path(sys.argv[1]))).run_analyst(sys.argv[2])
"""


def test_a_worker_that_dies_mid_analysis_leaves_the_task_for_the_scheduled_run(
    db_path: Path,
) -> None:
    with open_arrangeable_experience_base(db_path) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
        first = _tool_calls_metric(experience_base, goal)
        effort = experience_base.add_question(goal.id, text="How much work does a Task take?")
        second = experience_base.add_metric(
            effort.id,
            name="tool calls as effort",
            definition="Number of tool calls in the Task's Trace, read as effort.",
            kind=MetricKind.OBJECTIVE,
            computation=TOOL_CALLS,
        )
        task = _started_task(experience_base, adapter, goal_ids=[goal.id])
        adapter.hand_over(task, _segment(tool_calls=14))
        adapter.end_task(task)

    worker = subprocess.run(
        [sys.executable, "-c", _WORKER_DYING_AFTER_FIRST_VALUE, str(db_path), task.id],
        check=False,
    )

    assert worker.returncode == 137
    with open_arrangeable_experience_base(db_path) as experience_base:
        assert [r.metric.id for r in experience_base.data_package_records()] == [first.id]
        assert experience_base.queued_for_analysis() == [task.id]

        experience_base.run_analyst()

        records = experience_base.data_package_records()
        assert [(r.metric.id, r.value) for r in records] == [(first.id, 14), (second.id, 14)]
        assert experience_base.queued_for_analysis() == []


def _lose_trace_files(db_path: Path) -> None:
    """Delete every stored Trace segment file, as a disk fault or a stray clean-up would. The files
    live next to the database (ADR-0004)."""
    for file in (db_path.parent / f"{db_path.stem}-traces").rglob("*"):
        if file.is_file():
            file.unlink()


def _broken_and_healthy_tasks(
    experience_base: ArrangeableExperienceBase, db_path: Path
) -> tuple[Task, Task]:
    """Two ended Tasks selecting a Goal with "tool calls per Task": the first one's Trace files are
    lost, so its analysis fails; the second one has no Trace, so it measures 0."""
    adapter = FakeHarnessAdapter(experience_base)
    goal = define_project_goal(experience_base, PROJECT, issue="wasted tool calls")
    _tool_calls_metric(experience_base, goal)
    broken = _started_task(experience_base, adapter, goal_ids=[goal.id])
    adapter.hand_over(broken, _segment(tool_calls=3))
    healthy = _started_task(experience_base, adapter, goal_ids=[goal.id])
    adapter.end_task(broken)
    adapter.end_task(healthy)
    _lose_trace_files(db_path)
    return broken, healthy


def test_a_task_whose_analysis_fails_stays_queued_without_holding_up_the_others(
    db_path: Path,
) -> None:
    with open_arrangeable_experience_base(db_path) as experience_base:
        broken, healthy = _broken_and_healthy_tasks(experience_base, db_path)

        with pytest.raises(AnalysisFailedError) as failed:
            experience_base.run_analyst()

        assert list(failed.value.failures) == [broken.id]
        records = experience_base.data_package_records()
        assert [(r.task_id, r.value) for r in records] == [(healthy.id, 0)]
        assert experience_base.queued_for_analysis() == [broken.id]


def test_the_cli_reports_tasks_whose_analysis_failed_and_exits_non_zero(
    db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_arrangeable_experience_base(db_path) as experience_base:
        broken, healthy = _broken_and_healthy_tasks(experience_base, db_path)

    exit_code = main(["--db", str(db_path), "analyst", "run"])

    assert exit_code == 1
    assert broken.id in capsys.readouterr().err
    with open_arrangeable_experience_base(db_path) as experience_base:
        assert experience_base.queued_for_analysis() == [broken.id]
        assert [r.task_id for r in experience_base.data_package_records()] == [healthy.id]
