"""BS-009: the Analyst finds the Lessons Learned that the Trace of the Task it analyses contradicts.

Driven through the core public API with the deterministic fake foundation model at the boundary.
"""

import pytest

from experience_factory import (
    ApplicabilityScope,
    ExperienceFactoryStep,
    Goal,
    JsonValue,
    LessonContradiction,
    Package,
    PackageState,
    Prompt,
    StepModel,
    Task,
    TraceSegment,
)
from tests.support import (
    FAKE_PROVIDER,
    PROJECT,
    ArrangeableExperienceBase,
    FakeFoundationModel,
    FakeHarnessAdapter,
    define_project_goal,
    open_started_task,
)

MODEL = StepModel(provider=FAKE_PROVIDER, model="fake-check-1", effort="low")


@pytest.fixture
def goal(experience_base: ArrangeableExperienceBase) -> Goal:
    return define_project_goal(experience_base)


def _end_task(experience_base: ArrangeableExperienceBase, task: Task) -> Task:
    """`task`, ended with a Trace of two spans and not analysed yet."""
    adapter = FakeHarnessAdapter(experience_base)
    adapter.hand_over(
        task,
        TraceSegment(events=(Prompt("Fix the flaky test"), Prompt("Go on")), end_state="completed"),
    )
    adapter.end_task(task)
    return task


def _analyse(
    experience_base: ArrangeableExperienceBase,
    fake_model: FakeFoundationModel,
    task: Task,
    lesson: Package,
    evidence: list[JsonValue],
) -> None:
    """Analyse `task`, the model finding that its Trace contradicts `lesson` at `evidence`."""
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_TRACE_CHECK, MODEL)
    fake_model.contradiction_answer = {
        "contradictions": [
            {"lesson": lesson.id, "reasoning": "It hid the failure.", "evidence": evidence}
        ]
    }
    experience_base.run_analyst(task.id)


def test_the_analyst_records_the_lesson_learned_a_trace_contradicts(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel, goal: Goal
) -> None:
    lesson = experience_base.arrange_package(goal_ids=[goal.id])
    task = _end_task(experience_base, open_started_task(experience_base, goal_ids=[goal.id]))

    _analyse(experience_base, fake_model, task, lesson, [f"{task.id}#span-2", f"{task.id}#span-9"])

    assert experience_base.lesson_contradictions(task.id) == [
        LessonContradiction(
            task_id=task.id,
            lesson_id=lesson.id,
            reasoning="It hid the failure.",
            evidence=(f"{task.id}#span-2",),
            model="fake-check-1",
        )
    ]


def test_a_contradiction_that_cites_no_span_of_the_trace_is_not_recorded(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel, goal: Goal
) -> None:
    lesson = experience_base.arrange_package(goal_ids=[goal.id])
    task = _end_task(experience_base, open_started_task(experience_base, goal_ids=[goal.id]))

    _analyse(experience_base, fake_model, task, lesson, [f"{task.id}#span-9"])

    assert experience_base.lesson_contradictions(task.id) == []


def test_a_task_that_selected_no_goal_is_checked_too(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel, goal: Goal
) -> None:
    lesson = experience_base.arrange_package(goal_ids=[goal.id])
    task = _end_task(experience_base, experience_base.start_session(PROJECT))

    _analyse(experience_base, fake_model, task, lesson, [f"{task.id}#span-1"])

    assert [c.lesson_id for c in experience_base.lesson_contradictions(task.id)] == [lesson.id]


@pytest.mark.parametrize(
    ("project", "state"),
    [("another-project", PackageState.LESSON_LEARNED), (PROJECT, PackageState.RETIRED)],
)
def test_a_trace_is_checked_only_against_its_own_projects_lessons_learned(
    experience_base: ArrangeableExperienceBase,
    fake_model: FakeFoundationModel,
    goal: Goal,
    project: str,
    state: PackageState,
) -> None:
    unchecked = experience_base.arrange_package(
        state, goal_ids=[goal.id], scope=ApplicabilityScope(project=project, attributes={})
    )
    task = _end_task(experience_base, open_started_task(experience_base, goal_ids=[goal.id]))

    _analyse(experience_base, fake_model, task, unchecked, [f"{task.id}#span-1"])

    assert experience_base.lesson_contradictions(task.id) == []
    assert experience_base.analyst_runs()[-1].usage == ()
