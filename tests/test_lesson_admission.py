"""BS-008: the Packager admits the Lessons Learned the Analyst proposed, on its periodic run and on
demand for a starting Task's Predecessor Tasks.

Driven through the core public API, the way the scheduled timer and the Advisor would, with the
deterministic fake foundation model at the boundary.
"""

from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from experience_factory import (
    ApplicabilityScope,
    DownstreamSignalKind,
    ExperienceFactoryStep,
    Goal,
    PackageState,
    PackageType,
    Prompt,
    Provenance,
    StepModel,
    Task,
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
    open_started_task,
)

LESSON_MODEL = StepModel(provider=FAKE_PROVIDER, model="fake-lessons-1", effort="medium")


def _end_task(experience_base: ArrangeableExperienceBase, goals: Sequence[Goal]) -> Task:
    """A Task that selected `goals` and ended with a Trace of two spans, not analysed yet."""
    adapter = FakeHarnessAdapter(experience_base)
    task = open_started_task(experience_base, goal_ids=[goal.id for goal in goals])
    adapter.hand_over(
        task,
        TraceSegment(events=(Prompt("Fix the flaky test"), Prompt("Go on")), end_state="completed"),
    )
    adapter.end_task(task)
    return task


def _propose_lesson(
    experience_base: ArrangeableExperienceBase,
    fake_model: FakeFoundationModel,
    goals: Sequence[Goal],
    statement: str = "Rerun the failing test alone first.",
) -> Task:
    """An ended Task the Analyst proposed the Lesson Learned `statement` for."""
    task = _end_task(experience_base, goals)
    _analyse(experience_base, fake_model, task, goals, statement)
    return task


def _analyse(
    experience_base: ArrangeableExperienceBase,
    fake_model: FakeFoundationModel,
    task: Task,
    goals: Sequence[Goal],
    statement: str,
) -> None:
    """Analyse `task`, proposing the Lesson Learned `statement`, which cites the Trace's span 1."""
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, LESSON_MODEL)
    fake_model.lesson_answer = {
        "lessons": [
            {
                "statement": statement,
                "package_type": "process",
                "goals": [goal.id for goal in goals],
                "evidence": [f"{task.id}#span-1"],
            }
        ]
    }
    experience_base.run_analyst(task.id)


def _lessons(experience_base: ArrangeableExperienceBase) -> list[str]:
    """What the Lessons Learned in the Experience Base say, in the order admitted."""
    return [p.content for p in experience_base.packages(state=PackageState.LESSON_LEARNED)]


# BS-008: Admitting Lessons Learned


def test_the_periodic_run_admits_a_proposed_lesson_learned(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    task = _propose_lesson(experience_base, fake_model, [goal])

    experience_base.run_packager()

    (lesson,) = experience_base.packages()
    assert lesson.state is PackageState.LESSON_LEARNED
    assert lesson.type is PackageType.PROCESS
    assert lesson.content == "Rerun the failing test alone first."
    assert lesson.scope == ApplicabilityScope(project=PROJECT, attributes={})
    assert lesson.goal_ids == (goal.id,)
    assert lesson.evidence == (f"{task.id}#span-1",)
    assert lesson.provenance == Provenance(project=PROJECT, task_ids=(task.id,))


def test_a_lesson_learned_is_admitted_once(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    _propose_lesson(experience_base, fake_model, [define_project_goal(experience_base)])
    experience_base.run_packager()

    experience_base.run_packager()

    assert _lessons(experience_base) == ["Rerun the failing test alone first."]


def test_a_dependent_tasks_start_admits_only_its_predecessor_tasks_lessons_learned(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    predecessor = _propose_lesson(experience_base, fake_model, [goal], "From the Predecessor Task.")
    _propose_lesson(experience_base, fake_model, [goal], "From an unrelated Task.")
    dependent = FakeHarnessAdapter(experience_base).start_session(depends_on=[predecessor])

    experience_base.admit_predecessor_lessons(dependent.id)

    assert _lessons(experience_base) == ["From the Predecessor Task."]


def test_a_proposal_whose_goals_were_all_retired_is_declined(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    _propose_lesson(experience_base, fake_model, [goal])
    experience_base.retire_goal(goal.id)

    experience_base.run_packager()

    assert experience_base.packages() == []


def test_trace_retention_drops_the_spans_only_a_declined_proposal_cites(
    db_path: Path, fake_model: FakeFoundationModel
) -> None:
    clock = FakeClock()
    with open_arrangeable_experience_base(
        db_path, clock=clock, foundation_models=[fake_model]
    ) as experience_base:
        goal = define_project_goal(experience_base)
        experience_base.set_trace_retention_window(PROJECT, timedelta(days=30))
        task = _propose_lesson(experience_base, fake_model, [goal])
        experience_base.retire_goal(goal.id)
        experience_base.run_packager()
        clock.advance(timedelta(days=31))

        experience_base.apply_trace_retention()

        assert experience_base.trace(task.id).spans == ()


def test_trace_retention_keeps_an_admitted_lessons_spans_only_while_it_is_live(
    db_path: Path, fake_model: FakeFoundationModel
) -> None:
    clock = FakeClock()
    with open_arrangeable_experience_base(
        db_path, clock=clock, foundation_models=[fake_model]
    ) as experience_base:
        goal = define_project_goal(experience_base)
        experience_base.set_trace_retention_window(PROJECT, timedelta(days=30))
        task = _propose_lesson(experience_base, fake_model, [goal])
        experience_base.run_packager()
        (lesson,) = experience_base.packages()
        clock.advance(timedelta(days=31))

        experience_base.apply_trace_retention()
        while_live = experience_base.trace(task.id).spans
        experience_base.arrange_state_change(lesson.id, PackageState.RETIRED)
        experience_base.apply_trace_retention()

        assert [span.reference for span in while_live] == [f"{task.id}#span-1"]
        assert experience_base.trace(task.id).spans == ()


def test_a_lesson_learned_that_still_serves_a_goal_in_force_is_admitted(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    kept = define_project_goal(experience_base, issue="flaky test reruns")
    retired = define_project_goal(experience_base, issue="wasted tool calls")
    _propose_lesson(experience_base, fake_model, [kept, retired])
    experience_base.retire_goal(retired.id)

    experience_base.run_packager()

    (lesson,) = experience_base.packages()
    assert lesson.state is PackageState.LESSON_LEARNED
    assert lesson.goal_ids == (kept.id, retired.id)


def test_a_predecessor_task_not_analysed_yet_has_its_lessons_learned_admitted_by_a_later_run(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    adapter = FakeHarnessAdapter(experience_base)
    predecessor = _end_task(experience_base, [goal])
    dependent = adapter.start_session(depends_on=[predecessor])

    experience_base.admit_predecessor_lessons(dependent.id)
    admitted_at_start = _lessons(experience_base)
    _analyse(experience_base, fake_model, predecessor, [goal], "Proposed late.")
    experience_base.run_packager()

    assert admitted_at_start == []
    assert _lessons(experience_base) == ["Proposed late."]


def test_a_lesson_proposed_again_by_a_re_analysis_is_admitted_separately_from_the_same_task(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    task = _propose_lesson(experience_base, fake_model, [goal], "Same lesson.")
    experience_base.run_packager()
    experience_base.report_downstream_signal(
        task.id, DownstreamSignalKind.REVERT, reference="abc123"
    )
    _analyse(experience_base, fake_model, task, [goal], "Same lesson.")

    experience_base.run_packager()

    assert _lessons(experience_base) == ["Same lesson.", "Same lesson."]
    assert {p.provenance.task_ids for p in experience_base.packages()} == {(task.id,)}
