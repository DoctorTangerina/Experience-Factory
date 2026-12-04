"""BS-001: the Packager promotes Lessons Learned that recur across Tasks, and that no Trace
contradicts, to Candidate Packages, and expires those that stop recurring.

Driven through the core public API with the deterministic fake foundation model at the boundary. The
lessons come from the whole pipeline: the Analyst proposes each, and a Packager run admits it.
"""

from collections.abc import Iterator, Sequence
from datetime import timedelta
from pathlib import Path

import pytest

from experience_factory import (
    ApplicabilityScope,
    DownstreamSignalKind,
    ExperienceFactoryStep,
    Goal,
    InvalidExpiryWindowError,
    InvalidRecurrenceThresholdError,
    LessonPromotionFailedError,
    ModelRefusalError,
    Package,
    PackageState,
    PackageType,
    Prompt,
    Provenance,
    StateChange,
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

MODEL = StepModel(provider=FAKE_PROVIDER, model="fake-packager-1", effort="medium")
STATEMENT = "Rerun the failing test alone first."


def _end_task(
    experience_base: ArrangeableExperienceBase, goal: Goal, *, project: str = PROJECT
) -> Task:
    """An ended Task that selected `goal`, with a Trace of two spans."""
    adapter = FakeHarnessAdapter(experience_base, project=project)
    task = open_started_task(experience_base, goal_ids=[goal.id], project=project)
    adapter.hand_over(
        task,
        TraceSegment(events=(Prompt("Fix the flaky test"), Prompt("Go on")), end_state="completed"),
    )
    adapter.end_task(task)
    return task


def _learn(
    experience_base: ArrangeableExperienceBase,
    fake_model: FakeFoundationModel,
    goal: Goal,
    *,
    project: str = PROJECT,
    statement: str = STATEMENT,
) -> Package:
    """A Lesson Learned from a Task of its own, citing span 1 of the Task's Trace."""
    task = _end_task(experience_base, goal, project=project)
    return _learn_from(experience_base, fake_model, goal, task, statement=statement)


def _learn_from(
    experience_base: ArrangeableExperienceBase,
    fake_model: FakeFoundationModel,
    goal: Goal,
    task: Task,
    *,
    statement: str = STATEMENT,
) -> Package:
    """The Lesson Learned a new analysis of `task` leads to."""
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, MODEL)
    fake_model.lesson_answer = {
        "lessons": [
            {
                "statement": statement,
                "package_type": "management",
                "goals": [goal.id],
                "evidence": [f"{task.id}#span-1"],
            }
        ]
    }
    experience_base.run_analyst(task.id)
    experience_base.run_packager()
    return experience_base.packages()[-1]


def _say_the_same(
    fake_model: FakeFoundationModel, *groups: Sequence[Package], package_type: str = "process"
) -> None:
    """Make the model find that the lessons in each group say the same."""
    fake_model.comparison_answer = {
        "groups": [
            {
                "lessons": [lesson.id for lesson in group],
                "statement": "Rerun a failing test alone before the suite.",
                "package_type": package_type,
            }
            for group in groups
        ],
        "repeats": [],
    }


def _contradict(fake_model: FakeFoundationModel, span: str) -> None:
    """Make the model find that the Trace holding `span` contradicts any lesson, at that span."""
    fake_model.contradiction_answer = {
        "reasoning": "Rerunning it alone hid the failure.",
        "contradicted_by": [span],
    }


def _set_up_promotion(experience_base: ArrangeableExperienceBase, *, threshold: int) -> None:
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_COMPARISON, MODEL)
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_TRACE_CHECK, MODEL)
    experience_base.set_recurrence_threshold(threshold)


def _set_up_expiry(experience_base: ArrangeableExperienceBase) -> None:
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_COMPARISON, MODEL)
    experience_base.set_lesson_expiry_window(timedelta(days=30))


def _states(experience_base: ArrangeableExperienceBase) -> list[PackageState]:
    return [package.state for package in experience_base.packages()]


# BS-001: Promotion to Candidate Package


def test_a_recurring_uncontradicted_lesson_learned_becomes_a_candidate_package(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    lessons = [_learn(experience_base, fake_model, goal) for _ in range(3)]
    _say_the_same(fake_model, lessons)
    _set_up_promotion(experience_base, threshold=3)

    experience_base.run_packager()

    (candidate,) = experience_base.packages(state=PackageState.CANDIDATE)
    assert candidate.content == "Rerun a failing test alone before the suite."


def test_promotion_combines_the_recurring_lessons_learned(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goals = [
        define_project_goal(experience_base, issue="flaky test reruns"),
        define_project_goal(experience_base, issue="wasted tool calls"),
    ]
    lessons = [_learn(experience_base, fake_model, goal) for goal in goals]
    _say_the_same(fake_model, lessons)
    _set_up_promotion(experience_base, threshold=2)

    experience_base.run_packager()

    (candidate,) = experience_base.packages(state=PackageState.CANDIDATE)
    task_ids = tuple(lesson.provenance.task_ids[0] for lesson in lessons)
    assert candidate.provenance == Provenance(project=PROJECT, task_ids=task_ids)
    assert candidate.evidence == tuple(f"{task_id}#span-1" for task_id in task_ids)
    assert candidate.goal_ids == (goals[0].id, goals[1].id)
    assert candidate.scope == ApplicabilityScope(project=PROJECT, attributes={})
    superseded = experience_base.packages(state=PackageState.SUPERSEDED)
    assert [p.id for p in superseded] == [lesson.id for lesson in lessons]
    assert {p.superseded_by for p in superseded} == {candidate.id}


def test_the_packager_retypes_a_lesson_on_promotion(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    lessons = [_learn(experience_base, fake_model, goal) for _ in range(2)]
    _say_the_same(fake_model, lessons, package_type="process")
    _set_up_promotion(experience_base, threshold=2)

    experience_base.run_packager()

    (candidate,) = experience_base.packages(state=PackageState.CANDIDATE)
    assert {lesson.type for lesson in lessons} == {PackageType.MANAGEMENT}
    assert candidate.type is PackageType.PROCESS


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def timed_base(
    db_path: Path, clock: FakeClock, fake_model: FakeFoundationModel
) -> Iterator[ArrangeableExperienceBase]:
    """An Experience Base whose time is `clock`."""
    with open_arrangeable_experience_base(
        db_path, clock=clock, foundation_models=[fake_model]
    ) as opened:
        yield opened


@pytest.mark.parametrize("package_type", ["product", "management"])
def test_a_recurring_lesson_of_a_type_not_built_yet_stays_a_lesson_learned(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel, package_type: str
) -> None:
    goal = define_project_goal(experience_base)
    lessons = [_learn(experience_base, fake_model, goal) for _ in range(2)]
    _say_the_same(fake_model, lessons, package_type=package_type)
    _set_up_promotion(experience_base, threshold=2)

    experience_base.run_packager()

    assert experience_base.packages() == lessons


def test_a_lesson_repeated_only_by_re_analyses_of_one_task_does_not_recur(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    first = _learn(experience_base, fake_model, goal)
    task = experience_base.get_task(first.provenance.task_ids[0])
    experience_base.report_downstream_signal(
        task.id, DownstreamSignalKind.REVERT, reference="abc123"
    )
    again = _learn_from(experience_base, fake_model, goal, task)
    _say_the_same(fake_model, [first, again])
    _set_up_promotion(experience_base, threshold=2)

    experience_base.run_packager()

    assert first.id != again.id
    assert experience_base.packages() == [first, again]


def test_lessons_from_different_projects_are_not_a_recurrence(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    lessons = [
        _learn(
            experience_base,
            fake_model,
            define_project_goal(experience_base, project),
            project=project,
        )
        for project in ("project-a", "project-b")
    ]
    _say_the_same(fake_model, lessons)
    _set_up_promotion(experience_base, threshold=2)

    experience_base.run_packager()

    assert experience_base.packages() == lessons


def test_a_recurring_lesson_learned_contradicted_by_a_trace_stays_a_lesson_learned(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    lessons = [_learn(experience_base, fake_model, goal) for _ in range(2)]
    _say_the_same(fake_model, lessons)
    _contradict(fake_model, f"{lessons[1].provenance.task_ids[0]}#span-2")
    _set_up_promotion(experience_base, threshold=2)

    experience_base.run_packager()

    assert _states(experience_base) == [PackageState.LESSON_LEARNED] * 2


def test_a_trace_from_a_task_the_lesson_did_not_come_from_can_contradict_it(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    lessons = [_learn(experience_base, fake_model, goal) for _ in range(2)]
    unrelated = _end_task(experience_base, goal)
    _say_the_same(fake_model, lessons)
    _contradict(fake_model, f"{unrelated.id}#span-2")
    _set_up_promotion(experience_base, threshold=2)

    experience_base.run_packager()

    assert _states(experience_base) == [PackageState.LESSON_LEARNED] * 2


def test_the_trace_of_an_open_task_is_not_checked(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(experience_base)
    lessons = [_learn(experience_base, fake_model, goal) for _ in range(2)]
    adapter = FakeHarnessAdapter(experience_base)
    still_open = adapter.start_session()
    adapter.hand_over(
        still_open, TraceSegment(events=(Prompt("Rerun it alone"),), end_state="completed")
    )
    _say_the_same(fake_model, lessons)
    _contradict(fake_model, f"{still_open.id}#span-1")
    _set_up_promotion(experience_base, threshold=2)

    experience_base.run_packager()

    assert len(experience_base.packages(state=PackageState.CANDIDATE)) == 1


def test_a_contradiction_found_once_still_counts_after_trace_retention(
    timed_base: ArrangeableExperienceBase, clock: FakeClock, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(timed_base)
    lessons = [_learn(timed_base, fake_model, goal) for _ in range(2)]
    contradicting = lessons[0].provenance.task_ids[0]
    _say_the_same(fake_model, lessons)
    _contradict(fake_model, f"{contradicting}#span-2")
    _set_up_promotion(timed_base, threshold=2)
    timed_base.run_packager()
    timed_base.set_trace_retention_window(PROJECT, timedelta(days=30))
    clock.advance(timedelta(days=31))
    timed_base.apply_trace_retention()

    timed_base.run_packager()

    kept = [span.reference for span in timed_base.trace(contradicting).spans]
    assert kept == [f"{contradicting}#span-1"]
    assert _states(timed_base) == [PackageState.LESSON_LEARNED] * 2


@pytest.mark.parametrize("state", [PackageState.CANDIDATE, PackageState.VALIDATED])
def test_a_lesson_that_repeats_an_existing_package_is_superseded_by_it(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel, state: PackageState
) -> None:
    goal = define_project_goal(experience_base)
    existing = experience_base.arrange_package(state, goal_ids=[goal.id])
    lesson = _learn(experience_base, fake_model, goal)
    fake_model.comparison_answer = {
        "groups": [],
        "repeats": [{"lesson": lesson.id, "package": existing.id}],
    }
    _set_up_promotion(experience_base, threshold=2)

    experience_base.run_packager()

    assert experience_base.package(lesson.id).state is PackageState.SUPERSEDED
    assert experience_base.package(lesson.id).superseded_by == existing.id
    assert experience_base.package(existing.id) == existing


@pytest.mark.parametrize(
    "missing",
    [
        "threshold",
        ExperienceFactoryStep.LESSON_COMPARISON,
        ExperienceFactoryStep.LESSON_TRACE_CHECK,
    ],
)
def test_nothing_is_promoted_while_a_setting_is_missing(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel, missing: str
) -> None:
    goal = define_project_goal(experience_base)
    lessons = [_learn(experience_base, fake_model, goal) for _ in range(2)]
    _say_the_same(fake_model, lessons)
    for step in (ExperienceFactoryStep.LESSON_COMPARISON, ExperienceFactoryStep.LESSON_TRACE_CHECK):
        if step != missing:
            experience_base.set_step_model(step, MODEL)
    if missing != "threshold":
        experience_base.set_recurrence_threshold(2)
    experience_base.set_lesson_expiry_window(timedelta(days=30))

    experience_base.run_packager()

    assert experience_base.packages() == lessons


def test_a_recurrence_threshold_below_two_tasks_is_refused(
    experience_base: ArrangeableExperienceBase,
) -> None:
    with pytest.raises(InvalidRecurrenceThresholdError):
        experience_base.set_recurrence_threshold(1)

    assert experience_base.recurrence_threshold() is None


def test_one_projects_failure_does_not_hold_up_the_others(
    experience_base: ArrangeableExperienceBase, fake_model: FakeFoundationModel
) -> None:
    lessons = {
        project: [
            _learn(experience_base, fake_model, goal, project=project, statement=f"In {project}.")
            for _ in range(2)
        ]
        for project in ("project-a", "project-b")
        for goal in [define_project_goal(experience_base, project)]
    }
    _say_the_same(fake_model, *lessons.values())
    _set_up_promotion(experience_base, threshold=2)
    fake_model.refuses = "In project-a."

    with pytest.raises(LessonPromotionFailedError) as failed:
        experience_base.run_packager()

    (candidate,) = experience_base.packages(state=PackageState.CANDIDATE)
    assert candidate.provenance.project == "project-b"
    assert list(failed.value.failures) == ["project-a"]
    assert isinstance(failed.value.failures["project-a"], ModelRefusalError)


@pytest.mark.parametrize("contradicted", [False, True])
def test_another_process_writing_during_a_model_call_does_not_fail_the_run(
    db_path: Path,
    experience_base: ArrangeableExperienceBase,
    fake_model: FakeFoundationModel,
    contradicted: bool,
) -> None:
    goal = define_project_goal(experience_base)
    lessons = [_learn(experience_base, fake_model, goal) for _ in range(2)]
    _say_the_same(fake_model, lessons)
    if contradicted:
        _contradict(fake_model, f"{lessons[0].provenance.task_ids[0]}#span-2")
    _set_up_promotion(experience_base, threshold=2)

    with open_arrangeable_experience_base(db_path) as other_process:
        fake_model.while_answering = lambda: other_process.start_session(PROJECT)
        experience_base.run_packager()

    candidates = experience_base.packages(state=PackageState.CANDIDATE)
    assert len(candidates) == (0 if contradicted else 1)


# BS-001: Expiry


def test_a_lesson_learned_that_does_not_recur_within_the_expiry_window_expires(
    timed_base: ArrangeableExperienceBase, clock: FakeClock, fake_model: FakeFoundationModel
) -> None:
    lesson = _learn(timed_base, fake_model, define_project_goal(timed_base))
    _set_up_expiry(timed_base)
    clock.advance(timedelta(days=30))
    timed_base.run_packager()
    within_the_window = timed_base.package(lesson.id)
    clock.advance(timedelta(days=1))

    timed_base.run_packager()

    assert within_the_window == lesson
    assert timed_base.package(lesson.id).history[-1] == StateChange(
        PackageState.RETIRED, "did not recur"
    )


def test_a_lesson_learned_another_task_repeated_within_the_window_does_not_expire(
    timed_base: ArrangeableExperienceBase, clock: FakeClock, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(timed_base)
    old = _learn(timed_base, fake_model, goal)
    clock.advance(timedelta(days=20))
    repeated = _learn(timed_base, fake_model, goal)
    _say_the_same(fake_model, [old, repeated])
    _set_up_expiry(timed_base)
    clock.advance(timedelta(days=20))

    timed_base.run_packager()

    assert timed_base.packages() == [old, repeated]


def test_a_re_analysis_of_the_same_task_does_not_keep_a_lesson_learned_from_expiring(
    timed_base: ArrangeableExperienceBase, clock: FakeClock, fake_model: FakeFoundationModel
) -> None:
    goal = define_project_goal(timed_base)
    old = _learn(timed_base, fake_model, goal)
    task = timed_base.get_task(old.provenance.task_ids[0])
    clock.advance(timedelta(days=20))
    timed_base.report_downstream_signal(task.id, DownstreamSignalKind.REVERT, reference="abc123")
    again = _learn_from(timed_base, fake_model, goal, task)
    _say_the_same(fake_model, [old, again])
    _set_up_expiry(timed_base)
    clock.advance(timedelta(days=20))

    timed_base.run_packager()

    assert _states(timed_base) == [PackageState.RETIRED, PackageState.LESSON_LEARNED]


@pytest.mark.parametrize(("threshold", "contradicted"), [(3, False), (2, True)])
def test_a_lesson_that_recurred_but_was_not_promoted_expires_once_it_stops_recurring(
    timed_base: ArrangeableExperienceBase,
    clock: FakeClock,
    fake_model: FakeFoundationModel,
    threshold: int,
    contradicted: bool,
) -> None:
    goal = define_project_goal(timed_base)
    lessons = [_learn(timed_base, fake_model, goal) for _ in range(2)]
    _say_the_same(fake_model, lessons)
    if contradicted:
        _contradict(fake_model, f"{lessons[0].provenance.task_ids[0]}#span-2")
    _set_up_promotion(timed_base, threshold=threshold)
    _set_up_expiry(timed_base)
    clock.advance(timedelta(days=31))

    timed_base.run_packager()

    assert [p.history[-1] for p in timed_base.packages()] == [
        StateChange(PackageState.RETIRED, "did not recur")
    ] * 2


@pytest.mark.parametrize("missing", ["window", "comparison model"])
def test_nothing_expires_while_a_setting_is_missing(
    timed_base: ArrangeableExperienceBase,
    clock: FakeClock,
    fake_model: FakeFoundationModel,
    missing: str,
) -> None:
    lesson = _learn(timed_base, fake_model, define_project_goal(timed_base))
    timed_base.set_recurrence_threshold(2)
    if missing != "window":
        timed_base.set_lesson_expiry_window(timedelta(days=30))
    if missing != "comparison model":
        timed_base.set_step_model(ExperienceFactoryStep.LESSON_COMPARISON, MODEL)
    clock.advance(timedelta(days=365))

    timed_base.run_packager()

    assert timed_base.packages() == [lesson]


def test_a_negative_expiry_window_is_refused(experience_base: ArrangeableExperienceBase) -> None:
    with pytest.raises(InvalidExpiryWindowError):
        experience_base.set_lesson_expiry_window(timedelta(days=-1))

    assert experience_base.lesson_expiry_window() is None


def test_the_settings_survive_reopening_the_experience_base(db_path: Path) -> None:
    with open_arrangeable_experience_base(db_path) as experience_base:
        experience_base.set_recurrence_threshold(3)
        experience_base.set_lesson_expiry_window(timedelta(days=30))

    with open_arrangeable_experience_base(db_path) as reopened:
        assert reopened.recurrence_threshold() == 3
        assert reopened.lesson_expiry_window() == timedelta(days=30)
