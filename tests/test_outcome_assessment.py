"""BS-003: the Analyst judges a Task's Outcome per selected Goal, and revises it when a downstream
signal, such as a revert, is reported after the Task ended.

Driven through the core public API, the way a Harness Adapter, the detached worker and the
scheduled timer would, with the deterministic fake foundation model at the boundary.
"""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest

from experience_factory import (
    AnalysisFailedError,
    AssessmentSource,
    Claim,
    ClaimStatus,
    DownstreamSignalKind,
    EvidencePack,
    ExperienceFactoryStep,
    Goal,
    JsonValue,
    Manifest,
    ModelRequest,
    ModelResponse,
    ModelUsage,
    OutcomeRating,
    PlanLedger,
    Prompt,
    Rationale,
    RisksAndAssumptions,
    StepModel,
    Task,
    TaskNeverEndedError,
    ToolCall,
    TraceSegment,
    UnknownTaskError,
)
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

OUTCOME_MODEL = StepModel(provider=FAKE_PROVIDER, model="fake-outcome-1", effort="medium")


def _segment() -> TraceSegment:
    return TraceSegment(
        events=(
            Prompt("Fix the flaky test"),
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


def _citing(*evidence: str) -> dict[str, JsonValue]:
    """An Outcome assessment resting on `evidence`."""
    return {
        "reasoning": "The flaky test passes.",
        "rating": "positive",
        "evidence": list[JsonValue](evidence),
    }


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
    adapter.end_task(task)
    return task


# BS-003: Outcomes are judged per Goal and can be revised


def test_the_outcome_has_one_assessment_per_selected_goal(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    reruns = define_project_goal(experience_base, issue="flaky test reruns")
    tool_calls = define_project_goal(experience_base, issue="wasted tool calls")
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
    task = _ended_task(experience_base, adapter, [reruns, tool_calls])

    experience_base.run_analyst(task.id)

    outcome = experience_base.outcome(task.id)
    assert outcome is not None
    assert [assessment.goal_id for assessment in outcome.assessments] == [
        reruns.id,
        tool_calls.id,
    ]


def test_a_goals_assessment_rates_the_task_and_names_the_model_that_produced_it(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
    fake_model.outcome_answer = {
        "reasoning": "The test passes, but only after three reruns.",
        "rating": "mixed",
        "evidence": [],
    }
    fake_model.served_by = "fake-outcome-1-20261101"
    task = _ended_task(experience_base, adapter, [goal])

    experience_base.run_analyst(task.id)

    outcome = experience_base.outcome(task.id)
    assert outcome is not None
    (assessment,) = outcome.assessments
    assert assessment.rating is OutcomeRating.MIXED
    assert assessment.model == "fake-outcome-1-20261101"
    assert assessment.source is AssessmentSource.INFERRED


def test_an_assessment_cites_the_revert_it_rests_on(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    other = _ended_task(experience_base, adapter, [goal])
    for reverted, commit in ((task, "abc123"), (other, "bcd234"), (task, "cde345")):
        experience_base.report_downstream_signal(
            reverted.id, DownstreamSignalKind.REVERT, reference=commit
        )
    fake_model.outcome_answer = _citing(
        f"{task.id}#signal-2", f"{task.id}#signal-3", f"{other.id}#signal-1"
    )

    experience_base.run_analyst(task.id)

    outcome = experience_base.outcome(task.id)
    assert outcome is not None
    (assessment,) = outcome.assessments
    assert assessment.evidence == (f"{task.id}#signal-2",)
    assert outcome.downstream_signals[1].reference == "cde345"


def test_a_citation_naming_nothing_in_the_tasks_trace_evidence_pack_or_signals_is_dropped(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    other = _ended_task(experience_base, adapter, [goal])
    adapter.submit(task, _pack())
    fake_model.outcome_answer = _citing(
        f"{task.id}#span-2",
        f"{task.id}#span-9",
        f"{other.id}#span-1",
        f"{task.id}#claim-CLM-001",
        f"{task.id}#claim-CLM-404",
        f"{task.id}#signal-1",
        "span 2",
        f"{task.id}#span-2",
    )

    experience_base.run_analyst(task.id)

    outcome = experience_base.outcome(task.id)
    assert outcome is not None
    (assessment,) = outcome.assessments
    assert assessment.evidence == (f"{task.id}#span-2", f"{task.id}#claim-CLM-001")


def test_an_assessment_left_with_no_citation_is_still_recorded(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.outcome_answer = _citing(f"{task.id}#span-9")

    experience_base.run_analyst(task.id)

    outcome = experience_base.outcome(task.id)
    assert outcome is not None
    assert [(a.goal_id, a.evidence) for a in outcome.assessments] == [(goal.id, ())]


def test_no_outcome_is_assessed_while_the_outcome_step_has_no_step_model(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base)
    task = _ended_task(experience_base, adapter, [goal])

    experience_base.run_analyst(task.id)

    assert [run.completed for run in experience_base.analyst_runs()] == [True]
    assert experience_base.queued_for_analysis() == []
    assert experience_base.outcome(task.id) is None


def _analysed_task(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter, goal: Goal
) -> Task:
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    experience_base.run_analyst(task.id)
    return task


REVERTED: dict[str, JsonValue] = {
    "reasoning": "The fix was reverted, so the flaky test is back.",
    "rating": "negative",
    "evidence": [],
}


def test_a_later_revert_revises_the_outcome_and_triggers_re_analysis(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    task = _analysed_task(experience_base, adapter, goal)
    fake_model.outcome_answer = dict(REVERTED)

    experience_base.report_downstream_signal(
        task.id, DownstreamSignalKind.REVERT, reference="abc123"
    )

    assert experience_base.queued_for_analysis() == [task.id]
    experience_base.run_analyst()
    outcome = experience_base.outcome(task.id)
    assert outcome is not None
    assert outcome.revision == 2
    assert [assessment.rating for assessment in outcome.assessments] == [OutcomeRating.NEGATIVE]
    assert [(signal.kind, signal.reference) for signal in outcome.downstream_signals] == [
        (DownstreamSignalKind.REVERT, "abc123")
    ]


def test_reporting_a_downstream_signal_starts_the_analysts_worker(
    db_path: Path, fake_model: FakeFoundationModel
) -> None:
    started_for: list[str] = []
    with open_arrangeable_experience_base(
        db_path, start_analyst=started_for.append, foundation_models=[fake_model]
    ) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        task = _ended_task(experience_base, adapter, [define_project_goal(experience_base)])

        experience_base.report_downstream_signal(
            task.id, DownstreamSignalKind.REVERT, reference="abc123"
        )

    assert started_for == [task.id, task.id]


def test_a_revised_outcome_keeps_its_earlier_revisions(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    task = _analysed_task(experience_base, adapter, goal)
    fake_model.outcome_answer = dict(REVERTED)
    experience_base.report_downstream_signal(
        task.id, DownstreamSignalKind.REVERT, reference="abc123"
    )
    experience_base.run_analyst()

    revisions = experience_base.outcome_revisions(task.id)

    assert [revision.revision for revision in revisions] == [1, 2]
    first, revised = revisions
    assert [assessment.rating for assessment in first.assessments] == [OutcomeRating.POSITIVE]
    assert first.downstream_signals == ()
    assert [assessment.rating for assessment in revised.assessments] == [OutcomeRating.NEGATIVE]
    assert [signal.reference for signal in revised.downstream_signals] == ["abc123"]


def test_a_downstream_signal_for_a_task_that_never_ended_is_refused(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    task = adapter.start_session()

    with pytest.raises(TaskNeverEndedError):
        experience_base.report_downstream_signal(
            task.id, DownstreamSignalKind.REVERT, reference="abc123"
        )

    assert experience_base.queued_for_analysis() == []


def test_a_downstream_signal_for_a_reopened_task_is_accepted(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base)
    task = _analysed_task(experience_base, adapter, goal)
    adapter.start_session(continues=task)

    experience_base.report_downstream_signal(
        task.id, DownstreamSignalKind.REVERT, reference="abc123"
    )

    assert experience_base.queued_for_analysis() == [task.id]


def test_a_downstream_signal_for_an_unknown_task_is_refused(
    experience_base: ArrangeableExperienceBase,
) -> None:
    with pytest.raises(UnknownTaskError):
        experience_base.report_downstream_signal(
            "no-such-task", DownstreamSignalKind.REVERT, reference="abc123"
        )


def test_an_outcome_is_revised_from_what_trace_retention_kept(
    db_path: Path, fake_model: FakeFoundationModel
) -> None:
    clock = FakeClock()
    with open_arrangeable_experience_base(
        db_path, clock=clock, foundation_models=[fake_model]
    ) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        goal = define_project_goal(experience_base)
        experience_base.set_trace_retention_window(PROJECT, timedelta(days=30))
        task = _analysed_task(experience_base, adapter, goal)
        clock.advance(timedelta(days=31))
        experience_base.apply_trace_retention()
        assert experience_base.trace(task.id).is_reduced
        fake_model.outcome_answer = dict(REVERTED)

        experience_base.report_downstream_signal(
            task.id, DownstreamSignalKind.REVERT, reference="abc123"
        )
        experience_base.run_analyst()

        outcome = experience_base.outcome(task.id)
    assert outcome is not None
    assert outcome.revision == 2
    assert [assessment.rating for assessment in outcome.assessments] == [OutcomeRating.NEGATIVE]


def test_trace_retention_drops_a_span_that_only_an_outcome_assessment_cites(
    db_path: Path, fake_model: FakeFoundationModel
) -> None:
    clock = FakeClock()
    with open_arrangeable_experience_base(
        db_path, clock=clock, foundation_models=[fake_model]
    ) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        goal = define_project_goal(experience_base)
        experience_base.set_trace_retention_window(PROJECT, timedelta(days=30))
        experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
        task = _ended_task(experience_base, adapter, [goal])
        span = f"{task.id}#span-2"
        fake_model.outcome_answer = _citing(span)
        experience_base.run_analyst(task.id)
        clock.advance(timedelta(days=31))

        experience_base.apply_trace_retention()

        assert span not in [kept.reference for kept in experience_base.trace(task.id).spans]
        outcome = experience_base.outcome(task.id)
        assert outcome is not None
        assert [assessment.evidence for assessment in outcome.assessments] == [(span,)]

        # A revision is screened against what retention kept, and the earlier one is not rewritten.
        experience_base.report_downstream_signal(
            task.id, DownstreamSignalKind.REVERT, reference="abc123"
        )
        fake_model.outcome_answer = _citing(span, f"{task.id}#signal-1")
        experience_base.run_analyst()

        assert [
            revision.assessments[0].evidence
            for revision in experience_base.outcome_revisions(task.id)
        ] == [(span,), (f"{task.id}#signal-1",)]


def test_each_analysis_of_a_reopened_task_revises_its_outcome(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base)
    task = _analysed_task(experience_base, adapter, goal)
    adapter.start_session(continues=task)
    adapter.hand_over(task, _segment())
    adapter.end_task(task)

    experience_base.run_analyst()

    outcome = experience_base.outcome(task.id)
    assert outcome is not None
    assert outcome.revision == 2
    assert outcome.downstream_signals == ()


class FailsAfterOneAssessment(FakeFoundationModel):
    """Assesses the first Goal it is asked about, and gives any later one an invalid rating."""

    def __init__(self) -> None:
        super().__init__()
        self.assessed = 0

    def complete(self, request: ModelRequest) -> ModelResponse:
        response = super().complete(request)
        if "rating" not in response.output:
            return response
        self.assessed += 1
        if self.assessed == 1:
            return response
        return replace(response, output={**response.output, "rating": "fine"})


def test_a_failed_analysis_records_no_outcome_revision(db_path: Path) -> None:
    model = FailsAfterOneAssessment()
    with open_arrangeable_experience_base(db_path, foundation_models=[model]) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        reruns = define_project_goal(experience_base, issue="flaky test reruns")
        tool_calls = define_project_goal(experience_base, issue="wasted tool calls")
        experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
        task = _ended_task(experience_base, adapter, [reruns, tool_calls])

        with pytest.raises(AnalysisFailedError):
            experience_base.run_analyst(task.id)

        assert model.assessed == 2
        assert experience_base.outcome(task.id) is None
        assert experience_base.queued_for_analysis() == [task.id]


def test_the_outcome_steps_tokens_count_towards_the_analyst_run(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base)
    _analysed_task(experience_base, adapter, goal)

    (run,) = experience_base.analyst_runs()

    assert run.usage == (
        ModelUsage(
            provider=FAKE_PROVIDER,
            model="fake-outcome-1",
            input_tokens=500,
            output_tokens=50,
            cost_usd=0.0006,
        ),
    )


def test_a_task_with_no_recorded_start_has_no_outcome(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
    task = adapter.start_session()
    adapter.end_task(task)

    experience_base.run_analyst(task.id)

    assert experience_base.outcome(task.id) is None


def test_a_selected_goal_no_longer_in_force_gets_no_assessment(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    kept = define_project_goal(experience_base, issue="flaky test reruns")
    retired = define_project_goal(experience_base, issue="wasted tool calls")
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
    task = _ended_task(experience_base, adapter, [kept, retired])
    experience_base.retire_goal(retired.id)

    experience_base.run_analyst(task.id)

    outcome = experience_base.outcome(task.id)
    assert outcome is not None
    assert [assessment.goal_id for assessment in outcome.assessments] == [kept.id]


def test_an_assessment_names_the_goal_version_the_task_selected(
    experience_base: ArrangeableExperienceBase, adapter: FakeHarnessAdapter
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    experience_base.redefine_goal(
        goal.id, purpose="reduce", issue="flaky reruns", object="agent Tasks", viewpoint="the Team"
    )

    experience_base.run_analyst(task.id)

    outcome = experience_base.outcome(task.id)
    assert outcome is not None
    assert [(a.goal_id, a.goal_version) for a in outcome.assessments] == [(goal.id, 1)]
