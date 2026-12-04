"""BS-006: proposed Metrics go to a human. When the Analyst finds a pattern the GQM plan cannot
measure, it proposes a Question or Metric for one of the Task's selected Goals in force, which
enters the GQM plan as proposed and stays out of force until a human approves it (ADR-0013).

Driven through the core public API, the way a Harness Adapter, the detached worker and the
scheduled timer would, with the deterministic fake foundation model at the boundary.
"""

from datetime import timedelta
from pathlib import Path

import pytest

from experience_factory import (
    AnalysisFailedError,
    ApprovalState,
    Characterization,
    Claim,
    ClaimStatus,
    DownstreamSignalKind,
    EvidencePack,
    ExperienceFactoryStep,
    Goal,
    GqmElement,
    JsonValue,
    Judge,
    Manifest,
    MetricKind,
    PlanLedger,
    Prompt,
    Question,
    Rationale,
    RisksAndAssumptions,
    StepModel,
    Task,
    ToolCall,
    TraceSegment,
)
from tests.support import (
    FAKE_PROVIDER,
    PROJECT,
    ArrangeableExperienceBase,
    FakeClock,
    FakeFoundationModel,
    FakeHarnessAdapter,
    define_project_goal,
    open_arrangeable_experience_base,
)

GQM_MODEL = StepModel(provider=FAKE_PROVIDER, model="fake-gqm-1", effort="medium")
CHARACTERIZATION = Characterization(schema_version="1", attributes={"task_type": "bugfix"})
PATTERN = "The agent reran the whole suite three times before running the failing test alone."


def _segment() -> TraceSegment:
    return TraceSegment(
        events=(
            Prompt("Fix the flaky test"),
            ToolCall(tool="bash", arguments={"command": "uv run pytest"}, result="1 failed"),
            ToolCall(tool="bash", arguments={"command": "uv run pytest"}, result="1 passed"),
        ),
        end_state="completed",
    )


def _pack() -> EvidencePack:
    return EvidencePack(
        claims=(Claim(id="CLM-001", requirement="The flaky test passes", status=ClaimStatus.PASS),),
        plan=PlanLedger(conceptual_plan="Fix the race", executed_approach="Fixed the race"),
        rationale=Rationale(approach_taken="Fix the race"),
        exploration_archive=(),
        risks=RisksAndAssumptions(),
        manifest=Manifest(overall_status=ClaimStatus.PASS, producer="claude-code"),
    )


def _goal_with_question(
    experience_base: ArrangeableExperienceBase, *, issue: str = "flaky test reruns"
) -> tuple[Goal, Question]:
    """An approved Project Goal with one Question in force, measured by one Metric in force."""
    goal = define_project_goal(experience_base, issue=issue)
    question = experience_base.add_question(goal.id, text="How often are tests rerun?")
    experience_base.add_metric(
        question.id,
        name="test runs per Task",
        definition="Number of test suite runs in the Task's Trace.",
        kind=MetricKind.OBJECTIVE,
    )
    return goal, question


def _ended_task(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter, goals: list[Goal]
) -> Task:
    task = adapter.start_session()
    experience_base.record_task_start(
        task.id,
        characterization=CHARACTERIZATION,
        goal_ids=[goal.id for goal in goals],
        holdout=False,
    )
    adapter.hand_over(task, _segment())
    adapter.submit(task, _pack())
    adapter.end_task(task)
    return task


def _metric(
    *,
    name: str = "full suite reruns before isolating a failure",
    kind: str = "objective",
    rubric: str | None = None,
    computation: str | None = None,
) -> dict[str, JsonValue]:
    return {
        "name": name,
        "definition": "Number of full test suite runs before the failing test is run alone.",
        "kind": kind,
        "rubric": rubric,
        "computation": computation,
    }


def _metric_proposal(
    question: str, evidence: list[str], *, metric: dict[str, JsonValue] | None = None
) -> dict[str, JsonValue]:
    return {
        "question": question,
        "metric": _metric() if metric is None else metric,
        "rationale": PATTERN,
        "evidence": list[JsonValue](evidence),
    }


def _question_proposal(
    goal: str,
    evidence: list[str],
    *,
    text: str = "How long does the agent take to isolate a failing test?",
    metrics: list[JsonValue] | None = None,
) -> dict[str, JsonValue]:
    return {
        "goal": goal,
        "text": text,
        "metrics": [_metric()] if metrics is None else metrics,
        "rationale": PATTERN,
        "evidence": list[JsonValue](evidence),
    }


def _answer(
    metrics: list[JsonValue] | None = None, questions: list[JsonValue] | None = None
) -> dict[str, JsonValue]:
    return {"metrics": metrics or [], "questions": questions or []}


# BS-006: Proposed Metrics go to a human


def test_a_metric_proposal_is_recorded_as_proposed_not_in_force(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.gqm_answer = _answer(metrics=[_metric_proposal(question.id, [f"{task.id}#span-2"])])

    experience_base.run_analyst(task.id)

    (proposal,) = experience_base.gqm_proposals(task.id)
    assert proposal.question is None
    (metric,) = proposal.metrics
    assert metric.question_id == question.id
    assert metric.name == "full suite reruns before isolating a failure"
    assert metric.definition.kind is MetricKind.OBJECTIVE
    assert experience_base.approval_state(GqmElement.METRIC, metric.id) is ApprovalState.PROPOSED
    assert [m.name for m in experience_base.metrics_in_force(question.id)] == ["test runs per Task"]


def test_a_metric_the_analyst_proposed_is_extracted_only_once_a_human_approves_it(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    tool_calls = _metric(name="tool calls per Task", computation="trace.tool_calls")
    fake_model.gqm_answer = _answer(
        metrics=[_metric_proposal(question.id, [f"{task.id}#span-2"], metric=tool_calls)]
    )
    experience_base.run_analyst(task.id)
    [proposal] = experience_base.gqm_proposals(task.id)
    [metric] = proposal.metrics
    fake_model.gqm_answer = _answer()

    before = _ended_task(experience_base, adapter, [goal])
    experience_base.run_analyst(before.id)
    assert experience_base.data_package_records() == []

    experience_base.approve_metric(metric.id)
    after = _ended_task(experience_base, adapter, [goal])
    experience_base.run_analyst(after.id)
    records = experience_base.data_package_records()
    assert [(r.task_id, r.metric.id, r.value) for r in records] == [(after.id, metric.id, 2)]


def test_a_question_proposal_is_recorded_with_its_metrics_as_proposed_not_in_force(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.gqm_answer = _answer(questions=[_question_proposal(goal.id, [f"{task.id}#span-2"])])

    experience_base.run_analyst(task.id)

    (proposal,) = experience_base.gqm_proposals(task.id)
    assert proposal.question is not None
    assert proposal.question.goal_id == goal.id
    assert proposal.question.text == "How long does the agent take to isolate a failing test?"
    (metric,) = proposal.metrics
    assert metric.question_id == proposal.question.id
    assert metric.name == "full suite reruns before isolating a failure"
    states = [
        experience_base.approval_state(GqmElement.QUESTION, proposal.question.id),
        experience_base.approval_state(GqmElement.METRIC, metric.id),
    ]
    assert states == [ApprovalState.PROPOSED, ApprovalState.PROPOSED]
    [listed] = experience_base.selectable_project_goals(PROJECT)
    assert [q.id for q in listed.questions] == [question.id]


def test_a_gqm_proposal_carries_its_task_rationale_evidence_and_model(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.gqm_answer = _answer(metrics=[_metric_proposal(question.id, [f"{task.id}#span-2"])])

    experience_base.run_analyst(task.id)

    (proposal,) = experience_base.gqm_proposals(task.id)
    assert proposal.task_id == task.id
    assert proposal.rationale == PATTERN
    assert proposal.evidence == (f"{task.id}#span-2",)
    assert proposal.model == "fake-gqm-1"


def test_a_metric_for_a_question_outside_the_tasks_selected_goals_in_force_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, _ = _goal_with_question(experience_base, issue="flaky test reruns")
    _, unselected_question = _goal_with_question(experience_base, issue="wasted tool calls")
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    span = f"{task.id}#span-2"
    fake_model.gqm_answer = _answer(
        metrics=[
            _metric_proposal(unselected_question.id, [span]),
            _metric_proposal("no-such-question", [span]),
        ]
    )

    experience_base.run_analyst(task.id)

    assert experience_base.gqm_proposals(task.id) == []
    assert [m.name for m in experience_base.metrics_in_force(unselected_question.id)] == [
        "test runs per Task"
    ]


def test_a_question_for_a_goal_outside_the_tasks_selected_goals_in_force_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    kept, _ = _goal_with_question(experience_base, issue="flaky test reruns")
    retired, _ = _goal_with_question(experience_base, issue="wasted tool calls")
    unselected, _ = _goal_with_question(experience_base, issue="slow reviews")
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [kept, retired])
    experience_base.retire_goal(retired.id)
    span = f"{task.id}#span-2"
    fake_model.gqm_answer = _answer(
        questions=[
            _question_proposal(retired.id, [span], text="For the retired Goal?"),
            _question_proposal(unselected.id, [span], text="For a Goal the Task did not select?"),
            _question_proposal(kept.id, [span], text="For the Goal in force?"),
        ]
    )

    experience_base.run_analyst(task.id)

    proposals = experience_base.gqm_proposals(task.id)
    assert [p.question.text for p in proposals if p.question] == ["For the Goal in force?"]


def test_a_proposal_resting_on_nothing_in_the_tasks_trace_or_evidence_pack_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    other = _ended_task(experience_base, adapter, [goal])
    fake_model.gqm_answer = _answer(
        metrics=[
            _metric_proposal(question.id, [f"{task.id}#span-9"]),
            _metric_proposal(question.id, [f"{other.id}#span-2", f"{task.id}#claim-CLM-404"]),
            _metric_proposal(question.id, []),
        ]
    )

    experience_base.run_analyst(task.id)

    assert experience_base.gqm_proposals(task.id) == []
    assert (
        experience_base.approval_state(GqmElement.QUESTION, question.id) is ApprovalState.APPROVED
    )


def test_a_citation_naming_nothing_in_the_tasks_trace_or_evidence_pack_is_dropped(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.gqm_answer = _answer(
        metrics=[
            _metric_proposal(
                question.id,
                [f"{task.id}#span-9", f"{task.id}#claim-CLM-001", f"{task.id}#span-2", "span 2"],
            )
        ]
    )

    experience_base.run_analyst(task.id)

    (proposal,) = experience_base.gqm_proposals(task.id)
    assert proposal.evidence == (f"{task.id}#claim-CLM-001", f"{task.id}#span-2")


def test_a_proposed_judged_metric_is_judged_by_the_gqm_proposal_steps_step_model(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    rubric = "1: isolated the failure at once; 5: reran the full suite repeatedly first."
    judged = _metric(name="failure isolation", kind="judged", rubric=rubric)
    fake_model.gqm_answer = _answer(
        metrics=[_metric_proposal(question.id, [f"{task.id}#span-2"], metric=judged)]
    )

    experience_base.run_analyst(task.id)

    (proposal,) = experience_base.gqm_proposals(task.id)
    (metric,) = proposal.metrics
    assert metric.definition.kind is MetricKind.JUDGED
    assert metric.definition.rubric == rubric
    assert metric.definition.judge == Judge(
        provider=GQM_MODEL.provider, model=GQM_MODEL.model, effort=GQM_MODEL.effort
    )


@pytest.mark.parametrize("rubric", [None, "", "   "])
def test_a_judged_metric_proposed_with_a_blank_rubric_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
    rubric: str | None,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    judged = _metric(name="failure isolation", kind="judged", rubric=rubric)
    fake_model.gqm_answer = _answer(
        metrics=[_metric_proposal(question.id, [f"{task.id}#span-2"], metric=judged)]
    )

    experience_base.run_analyst(task.id)

    assert experience_base.gqm_proposals(task.id) == []
    assert experience_base.queued_for_analysis() == []


@pytest.mark.parametrize(
    "metrics",
    [
        pytest.param([], id="no Metric"),
        pytest.param([_metric(kind="judged", rubric=" ")], id="only a blank-rubric Judged Metric"),
    ],
)
def test_a_question_left_with_no_metric_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
    metrics: list[JsonValue],
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.gqm_answer = _answer(
        questions=[_question_proposal(goal.id, [f"{task.id}#span-2"], metrics=metrics)]
    )

    experience_base.run_analyst(task.id)

    assert experience_base.gqm_proposals(task.id) == []
    [listed] = experience_base.selectable_project_goals(PROJECT)
    assert [q.id for q in listed.questions] == [question.id]


def test_an_objective_metric_naming_an_unknown_computation_fails_the_analysis(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    unknown = _metric(computation="trace.suite_reruns")
    fake_model.gqm_answer = _answer(
        metrics=[_metric_proposal(question.id, [f"{task.id}#span-2"], metric=unknown)]
    )

    with pytest.raises(AnalysisFailedError):
        experience_base.run_analyst(task.id)

    assert experience_base.gqm_proposals(task.id) == []
    assert experience_base.queued_for_analysis() == [task.id]


def test_a_metric_repeating_the_name_of_one_of_its_questions_metrics_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    rejected = experience_base.propose_metric(
        question.id,
        name="Full suite reruns before isolating a failure",
        definition="Number of full suite runs before the failing test runs alone.",
        kind=MetricKind.OBJECTIVE,
    )
    experience_base.reject_metric(rejected.id)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    span = f"{task.id}#span-2"
    fake_model.gqm_answer = _answer(
        metrics=[
            _metric_proposal(
                question.id,
                [span],
                metric=_metric(name=" full suite reruns before isolating a failure "),
            ),
            _metric_proposal(question.id, [span], metric=_metric(name="TEST RUNS PER TASK")),
        ]
    )

    experience_base.run_analyst(task.id)

    assert experience_base.gqm_proposals(task.id) == []


def test_a_metric_repeating_a_name_proposed_earlier_in_the_same_analysis_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    span = f"{task.id}#span-2"
    fake_model.gqm_answer = _answer(
        metrics=[
            _metric_proposal(question.id, [span], metric=_metric(name="time to isolate a failure")),
            _metric_proposal(question.id, [span], metric=_metric(name="Time to isolate a failure")),
        ]
    )

    experience_base.run_analyst(task.id)

    proposals = experience_base.gqm_proposals(task.id)
    assert [m.name for p in proposals for m in p.metrics] == ["time to isolate a failure"]


def test_a_question_repeating_the_text_of_one_of_its_goals_questions_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, _ = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.gqm_answer = _answer(
        questions=[
            _question_proposal(goal.id, [f"{task.id}#span-2"], text="how often are tests rerun? ")
        ]
    )

    experience_base.run_analyst(task.id)

    assert experience_base.gqm_proposals(task.id) == []


def test_a_question_repeating_a_text_proposed_earlier_in_the_same_analysis_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, _ = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    span = f"{task.id}#span-2"
    fake_model.gqm_answer = _answer(
        questions=[
            _question_proposal(goal.id, [span], text="Why do tests fail?"),
            _question_proposal(goal.id, [span], text=" why do tests fail? "),
        ]
    )

    experience_base.run_analyst(task.id)

    proposals = experience_base.gqm_proposals(task.id)
    assert [p.question.text for p in proposals if p.question] == ["Why do tests fail?"]


def test_nothing_is_proposed_to_the_gqm_plan_while_the_gqm_proposal_step_has_no_step_model(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.gqm_answer = _answer(metrics=[_metric_proposal(question.id, [f"{task.id}#span-2"])])

    experience_base.run_analyst(task.id)

    assert experience_base.analyst_runs()[-1].completed
    assert experience_base.gqm_proposals(task.id) == []
    [listed] = experience_base.selectable_project_goals(PROJECT)
    assert [m.name for q in listed.questions for m in q.metrics] == ["test runs per Task"]


def test_a_failed_analysis_proposes_nothing_to_the_gqm_plan(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    experience_base.set_step_model(
        ExperienceFactoryStep.LESSON_PROPOSAL,
        StepModel(provider=FAKE_PROVIDER, model="fake-lessons-1", effort="medium"),
    )
    task = _ended_task(experience_base, adapter, [goal])
    span = f"{task.id}#span-2"
    fake_model.gqm_answer = _answer(metrics=[_metric_proposal(question.id, [span])])
    fake_model.lesson_answer = {
        "lessons": [
            {
                "statement": "Baselines move with every run.",
                "package_type": "relationship",
                "goals": [goal.id],
                "evidence": [span],
            }
        ]
    }

    with pytest.raises(AnalysisFailedError):
        experience_base.run_analyst(task.id)

    assert experience_base.gqm_proposals(task.id) == []
    assert [m.name for m in experience_base.metrics_in_force(question.id)] == ["test runs per Task"]
    assert experience_base.queued_for_analysis() == [task.id]


def test_each_analysis_makes_its_own_gqm_proposals_and_keeps_the_earlier_ones(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal, question = _goal_with_question(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    span = f"{task.id}#span-2"
    fake_model.gqm_answer = _answer(metrics=[_metric_proposal(question.id, [span])])
    experience_base.run_analyst(task.id)
    fake_model.gqm_answer = _answer(
        metrics=[_metric_proposal(question.id, [span], metric=_metric(name="reverted fixes"))]
    )

    experience_base.report_downstream_signal(
        task.id, DownstreamSignalKind.REVERT, reference="abc123"
    )
    experience_base.run_analyst(task.id)

    proposals = experience_base.gqm_proposals(task.id)
    assert [m.name for p in proposals for m in p.metrics] == [
        "full suite reruns before isolating a failure",
        "reverted fixes",
    ]


def test_trace_retention_drops_a_span_that_only_a_gqm_proposal_cites(
    db_path: Path, fake_model: FakeFoundationModel
) -> None:
    clock = FakeClock()
    with open_arrangeable_experience_base(
        db_path, clock=clock, foundation_models=[fake_model]
    ) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        goal, question = _goal_with_question(experience_base)
        experience_base.set_trace_retention_window(PROJECT, timedelta(days=30))
        experience_base.set_step_model(ExperienceFactoryStep.GQM_PROPOSAL, GQM_MODEL)
        task = _ended_task(experience_base, adapter, [goal])
        span = f"{task.id}#span-2"
        fake_model.gqm_answer = _answer(metrics=[_metric_proposal(question.id, [span])])
        experience_base.run_analyst(task.id)
        clock.advance(timedelta(days=31))

        experience_base.apply_trace_retention()

        assert span not in [kept.reference for kept in experience_base.trace(task.id).spans]
        (proposal,) = experience_base.gqm_proposals(task.id)
        assert proposal.evidence == (span,)
