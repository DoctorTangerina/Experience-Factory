"""BS-004: no Goal, no Lesson. The Analyst proposes Lessons Learned, each with a tentative package
type, links to the selected Goals in force it serves, the Trace spans and Evidence Pack claims it
rests on, and the Task's Characterization. Proposals wait for the Packager (ADR-0001).

Driven through the core public API, the way a Harness Adapter, the detached worker and the
scheduled timer would, with the deterministic fake foundation model at the boundary.
"""

from datetime import timedelta
from pathlib import Path

import pytest

from experience_factory import (
    AnalysisFailedError,
    Characterization,
    Claim,
    ClaimStatus,
    DownstreamSignalKind,
    EvidencePack,
    ExperienceFactoryStep,
    Goal,
    JsonValue,
    Manifest,
    PackageType,
    PlanLedger,
    Prompt,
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

LESSON_MODEL = StepModel(provider=FAKE_PROVIDER, model="fake-lessons-1", effort="medium")
OUTCOME_MODEL = StepModel(provider=FAKE_PROVIDER, model="fake-outcome-1", effort="medium")
CHARACTERIZATION = Characterization(
    schema_version="1", attributes={"task_type": "bugfix", "language": "python"}
)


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


def _lesson(
    goals: list[str],
    evidence: list[str],
    *,
    statement: str = "Rerun the failing test alone before rerunning the suite.",
    package_type: str = "process",
) -> dict[str, JsonValue]:
    return {
        "statement": statement,
        "package_type": package_type,
        "goals": list[JsonValue](goals),
        "evidence": list[JsonValue](evidence),
    }


# BS-004: No Goal, no Lesson


def test_a_proposed_lesson_carries_its_type_goal_evidence_and_characterization(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.lesson_answer = {
        "lessons": [_lesson([goal.id], [f"{task.id}#span-2", f"{task.id}#claim-CLM-001"])]
    }

    experience_base.run_analyst(task.id)

    (proposal,) = experience_base.proposed_lessons_learned(task.id)
    assert proposal.statement == "Rerun the failing test alone before rerunning the suite."
    assert proposal.package_type is PackageType.PROCESS
    assert [(g.id, g.version) for g in proposal.goals] == [(goal.id, 1)]
    assert proposal.evidence == (f"{task.id}#span-2", f"{task.id}#claim-CLM-001")
    assert proposal.characterization == CHARACTERIZATION


def test_a_candidate_lesson_linked_to_no_goal_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base, issue="flaky test reruns")
    unselected = define_project_goal(experience_base, issue="wasted tool calls")
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    span = f"{task.id}#span-2"
    fake_model.lesson_answer = {
        "lessons": [
            _lesson([], [span], statement="Linked to nothing."),
            _lesson([unselected.id], [span], statement="Linked to a Goal the Task did not select."),
            _lesson(["no-such-goal"], [span], statement="Linked to no Goal there is."),
            _lesson([goal.id], [span], statement="Serves the selected Goal."),
        ]
    }

    experience_base.run_analyst(task.id)

    assert [p.statement for p in experience_base.proposed_lessons_learned(task.id)] == [
        "Serves the selected Goal."
    ]


def test_a_lessons_links_to_goals_not_in_force_are_dropped(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    kept = define_project_goal(experience_base, issue="flaky test reruns")
    retired = define_project_goal(experience_base, issue="wasted tool calls")
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
    task = _ended_task(experience_base, adapter, [kept, retired])
    experience_base.retire_goal(retired.id)
    fake_model.lesson_answer = {"lessons": [_lesson([retired.id, kept.id], [f"{task.id}#span-2"])]}

    experience_base.run_analyst(task.id)

    (proposal,) = experience_base.proposed_lessons_learned(task.id)
    assert [goal.id for goal in proposal.goals] == [kept.id]


def test_a_citation_naming_nothing_in_the_tasks_trace_or_evidence_pack_is_dropped(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    other = _ended_task(experience_base, adapter, [goal])
    fake_model.lesson_answer = {
        "lessons": [
            _lesson(
                [goal.id],
                [
                    f"{task.id}#span-2",
                    f"{task.id}#span-9",
                    f"{other.id}#span-1",
                    f"{task.id}#claim-CLM-404",
                    "span 2",
                ],
            )
        ]
    }

    experience_base.run_analyst(task.id)

    (proposal,) = experience_base.proposed_lessons_learned(task.id)
    assert proposal.evidence == (f"{task.id}#span-2",)


def test_a_candidate_lesson_resting_on_no_evidence_is_not_proposed(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.lesson_answer = {
        "lessons": [
            _lesson([goal.id], [], statement="Cites nothing."),
            _lesson([goal.id], [f"{task.id}#span-9"], statement="Cites a span the Trace lacks."),
        ]
    }

    experience_base.run_analyst(task.id)

    assert experience_base.proposed_lessons_learned(task.id) == []


def test_no_lesson_is_proposed_while_the_proposal_step_has_no_step_model(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.lesson_answer = {"lessons": [_lesson([goal.id], [f"{task.id}#span-2"])]}

    experience_base.run_analyst(task.id)

    assert [run.completed for run in experience_base.analyst_runs()] == [True]
    assert experience_base.queued_for_analysis() == []
    assert experience_base.proposed_lessons_learned(task.id) == []


@pytest.mark.parametrize("package_type", ["relationship", "data"])
def test_a_lesson_typed_as_a_package_no_llm_writes_fails_the_analysis(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
    package_type: str,
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, OUTCOME_MODEL)
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.lesson_answer = {
        "lessons": [_lesson([goal.id], [f"{task.id}#span-2"], package_type=package_type)]
    }

    with pytest.raises(AnalysisFailedError):
        experience_base.run_analyst(task.id)

    assert experience_base.proposed_lessons_learned(task.id) == []
    assert experience_base.outcome(task.id) is None
    assert experience_base.queued_for_analysis() == [task.id]


def test_each_analysis_proposes_its_own_lessons_and_keeps_the_earlier_ones(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    span = f"{task.id}#span-2"
    fake_model.lesson_answer = {"lessons": [_lesson([goal.id], [span], statement="First.")]}
    experience_base.run_analyst(task.id)
    fake_model.lesson_answer = {"lessons": [_lesson([goal.id], [span], statement="Reverted.")]}

    experience_base.report_downstream_signal(
        task.id, DownstreamSignalKind.REVERT, reference="abc123"
    )
    experience_base.run_analyst()

    assert [p.statement for p in experience_base.proposed_lessons_learned(task.id)] == [
        "First.",
        "Reverted.",
    ]


def test_lessons_are_proposed_from_what_trace_retention_kept(
    db_path: Path, fake_model: FakeFoundationModel
) -> None:
    clock = FakeClock()
    with open_arrangeable_experience_base(
        db_path, clock=clock, foundation_models=[fake_model]
    ) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        goal = define_project_goal(experience_base)
        experience_base.set_trace_retention_window(PROJECT, timedelta(days=30))
        experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
        task = _ended_task(experience_base, adapter, [goal])
        kept, dropped = f"{task.id}#span-2", f"{task.id}#span-1"
        fake_model.lesson_answer = {"lessons": [_lesson([goal.id], [kept], statement="First.")]}
        experience_base.run_analyst(task.id)
        clock.advance(timedelta(days=31))
        experience_base.apply_trace_retention()
        assert experience_base.trace(task.id).is_reduced
        fake_model.lesson_answer = {
            "lessons": [_lesson([goal.id], [kept, dropped], statement="After the revert.")]
        }

        experience_base.report_downstream_signal(
            task.id, DownstreamSignalKind.REVERT, reference="abc123"
        )
        experience_base.run_analyst()

        proposals = experience_base.proposed_lessons_learned(task.id)
    assert [(p.statement, p.evidence) for p in proposals] == [
        ("First.", (kept,)),
        ("After the revert.", (kept,)),
    ]


def test_trace_retention_keeps_the_spans_a_proposed_lesson_cites(
    db_path: Path, fake_model: FakeFoundationModel
) -> None:
    clock = FakeClock()
    with open_arrangeable_experience_base(
        db_path, clock=clock, foundation_models=[fake_model]
    ) as experience_base:
        adapter = FakeHarnessAdapter(experience_base)
        goal = define_project_goal(experience_base)
        experience_base.set_trace_retention_window(PROJECT, timedelta(days=30))
        experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
        task = _ended_task(experience_base, adapter, [goal])
        fake_model.lesson_answer = {"lessons": [_lesson([goal.id], [f"{task.id}#span-2"])]}
        experience_base.run_analyst(task.id)
        clock.advance(timedelta(days=31))

        experience_base.apply_trace_retention()

        trace = experience_base.trace(task.id)
    assert trace.is_reduced
    assert [span.reference for span in trace.spans] == [f"{task.id}#span-2"]


# Proposals wait for the Packager, the only writer of the Experience Base (ADR-0001)


def test_a_proposed_lesson_is_not_written_to_the_experience_base(
    experience_base: ArrangeableExperienceBase,
    adapter: FakeHarnessAdapter,
    fake_model: FakeFoundationModel,
) -> None:
    goal = define_project_goal(experience_base)
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
    task = _ended_task(experience_base, adapter, [goal])
    fake_model.lesson_answer = {"lessons": [_lesson([goal.id], [f"{task.id}#span-2"])]}

    experience_base.run_analyst(task.id)

    assert len(experience_base.proposed_lessons_learned(task.id)) == 1
    assert experience_base.packages() == []
