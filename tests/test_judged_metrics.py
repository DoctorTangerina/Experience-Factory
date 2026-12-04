"""BS-001 (Judged Metrics): the Analyst assesses each Judged Metric of a Task's selected Goals with
the judge its definition names, through the foundation-model boundary (ADR-0005), and records the
value marked as Judged with the model that actually produced it, flagged if that is not the judge's
model. Token usage and cost are recorded per Analyst run (BS-007).

Driven through the core public API, with the deterministic fake foundation model at the boundary.
"""

from datetime import timedelta
from pathlib import Path

import pytest

from experience_factory import (
    AnalysisFailedError,
    Goal,
    Judge,
    Metric,
    MetricKind,
    ModelUsage,
    Prompt,
    Task,
    ToolCall,
    TraceSegment,
    UnknownProviderError,
)
from experience_factory.foundation_model import InvalidModelOutputError
from tests.support import (
    CHARACTERIZATION,
    FAKE_PROVIDER,
    PROJECT,
    ArrangeableExperienceBase,
    FakeClock,
    FakeFoundationModel,
    FakeHarnessAdapter,
    define_project_goal,
    open_arrangeable_experience_base,
)

JUDGE = Judge(provider=FAKE_PROVIDER, model="fake-judge-1", effort="low")


def _segment() -> TraceSegment:
    return TraceSegment(
        events=(
            Prompt("Fix the flaky test"),
            ToolCall(tool="bash", arguments={"command": "uv run pytest"}, result="1 failed"),
            ToolCall(tool="bash", arguments={"command": "uv run pytest"}, result="1 passed"),
        ),
        end_state="completed",
    )


def _plan_quality_metric(
    experience_base: ArrangeableExperienceBase, goal: Goal, judge: Judge = JUDGE
) -> Metric:
    question = experience_base.add_question(goal.id, text="How well was the Task planned?")
    return experience_base.add_metric(
        question.id,
        name="plan quality",
        definition="How sound the Task's plan was.",
        kind=MetricKind.JUDGED,
        rubric="1: no plan ... 5: a plan that anticipated every failure",
        judge=judge,
    )


def _ended_task(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter, goal: Goal
) -> Task:
    task = adapter.start_session()
    experience_base.record_task_start(
        task.id, characterization=CHARACTERIZATION, goal_ids=[goal.id], holdout=False
    )
    adapter.hand_over(task, _segment())
    adapter.end_task(task)
    return task


# BS-001: A Judged Metric value is recorded as Judged


def test_a_judged_metric_value_is_recorded_as_judged(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    metric = _plan_quality_metric(experience_base, goal)
    task = _ended_task(experience_base, adapter, goal)
    fake_model.answer = {"reasoning": "The plan anticipated the race.", "value": 4}

    experience_base.run_analyst(task.id)

    [record] = experience_base.data_package_records()
    assert (record.task_id, record.metric.id, record.value) == (task.id, metric.id, 4)
    assert record.is_judged
    assert experience_base.queued_for_analysis() == []


# BS-001: A Judged Metric value produced by a model other than its judge is flagged


def test_a_judged_value_records_the_judge_model_its_definition_names(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base)
    _plan_quality_metric(experience_base, goal)
    task = _ended_task(experience_base, adapter, goal)

    experience_base.run_analyst(task.id)

    [record] = experience_base.data_package_records()
    assert record.judged_by_model == "fake-judge-1"
    assert not record.judged_by_other_model


def test_a_judged_value_from_a_dated_snapshot_of_the_judge_model_is_not_flagged(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    _plan_quality_metric(experience_base, goal)
    task = _ended_task(experience_base, adapter, goal)
    fake_model.served_by = "fake-judge-1-20261001"

    experience_base.run_analyst(task.id)

    [record] = experience_base.data_package_records()
    assert record.judged_by_model == "fake-judge-1-20261001"
    assert not record.judged_by_other_model


def test_a_judged_value_produced_by_another_model_is_flagged(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    _plan_quality_metric(experience_base, goal)
    task = _ended_task(experience_base, adapter, goal)
    # Such as after a refusal fallback: the provider served the request with another model.
    fake_model.served_by = "fake-fallback-2"

    experience_base.run_analyst(task.id)

    [record] = experience_base.data_package_records()
    assert record.judged_by_model == "fake-fallback-2"
    assert record.judged_by_other_model


def test_an_objective_value_is_neither_judged_nor_flagged(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base)
    question = experience_base.add_question(goal.id, text="How many tool calls?")
    experience_base.add_metric(
        question.id,
        name="tool calls per Task",
        definition="Number of tool calls in the Task's Trace.",
        kind=MetricKind.OBJECTIVE,
        computation="trace.tool_calls",
    )
    task = _ended_task(experience_base, adapter, goal)

    experience_base.run_analyst(task.id)

    [record] = experience_base.data_package_records()
    assert not record.is_judged
    assert not record.judged_by_other_model


def test_each_judged_metric_is_assessed_by_its_own_judge(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base)
    first = _plan_quality_metric(experience_base, goal)
    second = _plan_quality_metric(
        experience_base, goal, Judge(provider=FAKE_PROVIDER, model="fake-judge-2", effort="high")
    )
    task = _ended_task(experience_base, adapter, goal)

    experience_base.run_analyst(task.id)

    records = experience_base.data_package_records()
    assert [(r.metric.id, r.judged_by_model) for r in records] == [
        (first.id, "fake-judge-1"),
        (second.id, "fake-judge-2"),
    ]


# The boundary returns a validated object


def test_an_answer_that_does_not_match_the_output_schema_fails_the_analysis(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    _plan_quality_metric(experience_base, goal)
    task = _ended_task(experience_base, adapter, goal)
    fake_model.answer = {"reasoning": "Looks fine.", "value": "four"}

    with pytest.raises(AnalysisFailedError) as failed:
        experience_base.run_analyst(task.id)

    assert isinstance(failed.value.failures[task.id], InvalidModelOutputError)
    assert experience_base.data_package_records() == []
    assert experience_base.queued_for_analysis() == [task.id]


def test_a_judge_from_a_provider_with_no_adapter_fails_the_analysis(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base)
    _plan_quality_metric(
        experience_base, goal, Judge(provider="no-such-provider", model="m", effort="low")
    )
    task = _ended_task(experience_base, adapter, goal)

    with pytest.raises(AnalysisFailedError) as failed:
        experience_base.run_analyst(task.id)

    assert isinstance(failed.value.failures[task.id], UnknownProviderError)
    assert experience_base.queued_for_analysis() == [task.id]


# BS-007: An Analyst run records its token usage and cost per model


def test_an_analyst_run_records_its_token_usage_and_cost_per_model(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    _plan_quality_metric(experience_base, goal)
    _plan_quality_metric(
        experience_base, goal, Judge(provider=FAKE_PROVIDER, model="fake-judge-2", effort="low")
    )
    task = _ended_task(experience_base, adapter, goal)
    fake_model.input_tokens, fake_model.output_tokens = 1_000, 200

    experience_base.run_analyst(task.id)

    [run] = experience_base.analyst_runs()
    assert run.task_id == task.id
    assert run.completed
    # The fake charges $1 per million input tokens and $2 per million output tokens.
    assert run.usage == (
        ModelUsage(FAKE_PROVIDER, "fake-judge-1", 1_000, 200, cost_usd=0.0014),
        ModelUsage(FAKE_PROVIDER, "fake-judge-2", 1_000, 200, cost_usd=0.0014),
    )
    assert (run.input_tokens, run.output_tokens) == (2_000, 400)
    assert run.cost_usd == pytest.approx(0.0028)


def test_an_analyst_run_that_calls_no_model_uses_no_tokens(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base)
    task = _ended_task(experience_base, adapter, goal)

    experience_base.run_analyst(task.id)

    [run] = experience_base.analyst_runs()
    assert (run.task_id, run.usage, run.cost_usd) == (task.id, (), 0)


def test_a_failed_analyst_run_still_records_the_tokens_it_used(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    _plan_quality_metric(experience_base, goal)
    task = _ended_task(experience_base, adapter, goal)
    fake_model.answer = {"value": 4}

    with pytest.raises(AnalysisFailedError):
        experience_base.run_analyst(task.id)

    [run] = experience_base.analyst_runs()
    assert not run.completed
    assert run.input_tokens > 0


def test_a_cost_the_provider_cannot_price_is_unknown(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    _plan_quality_metric(experience_base, goal)
    task = _ended_task(experience_base, adapter, goal)
    fake_model.served_by = "fake-unpriced"

    experience_base.run_analyst(task.id)

    [run] = experience_base.analyst_runs()
    assert run.usage[0].cost_usd is None
    assert run.cost_usd is None


def test_a_value_already_judged_is_not_judged_again(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    _plan_quality_metric(experience_base, goal)
    task = _ended_task(experience_base, adapter, goal)
    experience_base.run_analyst(task.id)
    adapter.start_session(continues=task)
    adapter.end_task(task)
    fake_model.answer = {"reasoning": "Changed my mind.", "value": 1}

    experience_base.run_analyst(task.id)

    assert [r.value for r in experience_base.data_package_records()] == [3]
    assert [run.usage for run in experience_base.analyst_runs()][1] == ()


def test_analyst_runs_survive_closing_the_experience_base(db_path: Path) -> None:
    fake_model = FakeFoundationModel()
    with open_arrangeable_experience_base(db_path, foundation_models=[fake_model]) as opened:
        adapter = FakeHarnessAdapter(opened)
        goal = define_project_goal(opened)
        _plan_quality_metric(opened, goal)
        task = _ended_task(opened, adapter, goal)
        opened.run_analyst(task.id)

    with open_arrangeable_experience_base(db_path) as reopened:
        [run] = reopened.analyst_runs()
        assert run.task_id == task.id
        assert [usage.model for usage in run.usage] == ["fake-judge-1"]


def test_a_trace_reduced_by_retention_is_not_judged(db_path: Path) -> None:
    clock = FakeClock()
    with open_arrangeable_experience_base(
        db_path, clock=clock, foundation_models=[FakeFoundationModel()]
    ) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        goal = define_project_goal(experience_base)
        _plan_quality_metric(experience_base, goal)
        experience_base.set_trace_retention_window(PROJECT, timedelta(days=1))
        task = _ended_task(experience_base, adapter, goal)
        clock.now += timedelta(days=2)
        experience_base.apply_trace_retention()

        experience_base.run_analyst(task.id)

        assert experience_base.data_package_records() == []
        assert [run.usage for run in experience_base.analyst_runs()] == [()]
