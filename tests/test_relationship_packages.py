"""#26, BS-006: a Packager run computes Relationship Packages from Data Packages.

A Relationship Package is the baseline of one Metric over one Project's Tasks of one task type in
one language. Its scope says which Tasks, and its baseline holds the numbers."""

from collections.abc import Iterable, Mapping

import pytest

from experience_factory import (
    AttributeValue,
    Baseline,
    Characterization,
    ExperienceBase,
    Goal,
    Judge,
    Metric,
    MetricKind,
    Package,
    PackageState,
    PackageType,
    Provenance,
    StateChange,
    Task,
)
from tests.support import PROJECT, ArrangeableExperienceBase, define_project_goal, open_started_task

JUDGE = Judge(provider="anthropic", model="claude-haiku-5-5", effort="low")


@pytest.fixture
def goal(experience_base: ExperienceBase) -> Goal:
    return define_project_goal(experience_base, issue="wasted tool calls")


@pytest.fixture
def tool_calls(experience_base: ExperienceBase, goal: Goal) -> Metric:
    return add_tool_calls_metric(experience_base, goal)


@pytest.fixture
def plan_quality(experience_base: ExperienceBase, goal: Goal) -> Metric:
    question = experience_base.add_question(goal.id, text="How good are the plans?")
    return experience_base.add_metric(
        question.id,
        name="plan quality",
        definition="How well the plan fits the Task.",
        kind=MetricKind.JUDGED,
        rubric="1 (poor) to 5 (excellent).",
        judge=JUDGE,
    )


def add_tool_calls_metric(experience_base: ExperienceBase, goal: Goal) -> Metric:
    question = experience_base.add_question(goal.id, text="How many tool calls does a Task make?")
    return experience_base.add_metric(
        question.id,
        name="tool calls per Task",
        definition="Number of tool calls in the Task's Trace.",
        kind=MetricKind.OBJECTIVE,
    )


def record_task(
    experience_base: ExperienceBase,
    metric: Metric,
    value: float,
    *,
    project: str = PROJECT,
    task_type: str = "bugfix",
    languages: frozenset[str] = frozenset({"python"}),
    attributes: Mapping[str, AttributeValue] | None = None,
    holdout: bool = False,
    judged_by_model: str | None = None,
) -> Task:
    """Record a Task in `project` with `value` for `metric` in its Data Package.

    Its Characterization holds `attributes` if given, else `task_type` and `languages`.
    """
    task = open_started_task(
        experience_base,
        goal_ids=[],
        characterization=Characterization(
            schema_version="1",
            attributes=attributes or {"task_type": task_type, "languages": languages},
        ),
        holdout=holdout,
        project=project,
    )
    experience_base.record_metric_value(
        task.id,
        metric_id=metric.id,
        metric_version=metric.version,
        value=value,
        judged_by_model=judged_by_model,
    )
    return task


def record_tasks(experience_base: ExperienceBase, metric: Metric, values: Iterable[float]) -> None:
    for value in values:
        record_task(experience_base, metric, value)


def relationship_packages(
    experience_base: ExperienceBase,
    *,
    project: str = PROJECT,
    task_type: str = "bugfix",
    language: str = "python",
) -> list[Package]:
    """The Validated Relationship Packages scoped to Tasks of `task_type` in `language`."""
    attributes = {"task_type": frozenset({task_type}), "languages": frozenset({language})}
    return [
        package
        for package in experience_base.packages(state=PackageState.VALIDATED)
        if package.type is PackageType.RELATIONSHIP
        and package.scope.project == project
        and package.scope.attributes == attributes
    ]


def test_a_baseline_reports_the_median_of_the_matching_tasks(
    experience_base: ExperienceBase, tool_calls: Metric
) -> None:
    record_tasks(experience_base, tool_calls, [10, 20, 30])
    record_task(experience_base, tool_calls, 500, task_type="feature")
    record_task(experience_base, tool_calls, 900, languages=frozenset({"go"}))

    experience_base.run_packager()

    [package] = relationship_packages(experience_base)
    assert package.baseline is not None
    assert package.baseline.metric == tool_calls
    assert package.baseline.median == 20


def test_a_baseline_reports_its_sample_size_quartiles_and_mean(
    experience_base: ExperienceBase, tool_calls: Metric
) -> None:
    record_tasks(experience_base, tool_calls, [1, 2, 3, 10])

    experience_base.run_packager()

    [package] = relationship_packages(experience_base)
    assert package.baseline == Baseline(
        metric=tool_calls,
        sample_size=4,
        median=2.5,
        lower_quartile=1.75,
        upper_quartile=4.75,
        mean=4,
    )


def test_a_single_task_is_enough_for_a_baseline(
    experience_base: ExperienceBase, tool_calls: Metric
) -> None:
    record_task(experience_base, tool_calls, 12)

    experience_base.run_packager()

    [package] = relationship_packages(experience_base)
    assert package.baseline == Baseline(
        metric=tool_calls,
        sample_size=1,
        median=12,
        lower_quartile=12,
        upper_quartile=12,
        mean=12,
    )


def test_a_relationship_package_built_on_a_judged_metric_is_flagged(
    experience_base: ExperienceBase, tool_calls: Metric, plan_quality: Metric
) -> None:
    record_task(experience_base, tool_calls, 12)
    record_task(experience_base, plan_quality, 4, judged_by_model=JUDGE.model)

    experience_base.run_packager()

    flags = {
        package.baseline.metric.name: package.relies_on_judged_metric
        for package in relationship_packages(experience_base)
        if package.baseline is not None
    }
    assert flags == {"tool calls per Task": False, "plan quality": True}


def test_judged_values_from_a_model_other_than_the_judge_are_left_out(
    experience_base: ExperienceBase, plan_quality: Metric
) -> None:
    record_task(experience_base, plan_quality, 4, judged_by_model=JUDGE.model)
    record_task(experience_base, plan_quality, 1, judged_by_model="another-model")

    experience_base.run_packager()

    [package] = relationship_packages(experience_base)
    assert package.baseline is not None
    assert (package.baseline.sample_size, package.baseline.mean) == (1, 4)


def test_a_task_in_a_project_with_several_languages_counts_once_for_each(
    experience_base: ExperienceBase, tool_calls: Metric
) -> None:
    record_task(experience_base, tool_calls, 10, languages=frozenset({"python", "typescript"}))
    record_task(experience_base, tool_calls, 30)

    experience_base.run_packager()

    [python] = relationship_packages(experience_base, language="python")
    [typescript] = relationship_packages(experience_base, language="typescript")
    assert python.baseline is not None
    assert typescript.baseline is not None
    assert (python.baseline.sample_size, python.baseline.median) == (2, 20)
    assert (typescript.baseline.sample_size, typescript.baseline.median) == (1, 10)


@pytest.mark.parametrize(
    "attributes",
    [
        pytest.param({"task_type": "unknown", "languages": frozenset({"python"})}, id="task type"),
        pytest.param({"task_type": "bugfix", "languages": "unknown"}, id="languages"),
        pytest.param({"task_type": "bugfix", "languages": frozenset({"unknown"})}, id="in a set"),
        pytest.param({"task_type": "bugfix", "languages": frozenset[str]()}, id="no languages"),
        pytest.param({"languages": frozenset({"python"})}, id="task type not recorded"),
        pytest.param({"task_type": "bugfix"}, id="languages not recorded"),
    ],
)
def test_a_task_whose_task_type_or_languages_are_not_known_counts_toward_no_baseline(
    experience_base: ExperienceBase, tool_calls: Metric, attributes: dict[str, AttributeValue]
) -> None:
    record_task(experience_base, tool_calls, 10, attributes=attributes)

    experience_base.run_packager()

    assert experience_base.packages() == []


def test_values_from_different_projects_are_never_combined(
    experience_base: ExperienceBase, tool_calls: Metric
) -> None:
    record_task(experience_base, tool_calls, 10)
    record_task(experience_base, tool_calls, 90, project="another-project")

    experience_base.run_packager()

    [own] = relationship_packages(experience_base)
    [other] = relationship_packages(experience_base, project="another-project")
    assert own.baseline is not None
    assert other.baseline is not None
    assert (own.baseline.sample_size, own.baseline.median) == (1, 10)
    assert (other.baseline.sample_size, other.baseline.median) == (1, 90)


def test_holdout_tasks_count_toward_the_baseline(
    experience_base: ExperienceBase, tool_calls: Metric
) -> None:
    record_task(experience_base, tool_calls, 10)
    record_task(experience_base, tool_calls, 30, holdout=True)

    experience_base.run_packager()

    [package] = relationship_packages(experience_base)
    assert package.baseline is not None
    assert (package.baseline.sample_size, package.baseline.median) == (2, 20)


def test_a_computed_relationship_package_is_validated_and_traceable(
    experience_base: ExperienceBase, goal: Goal, tool_calls: Metric
) -> None:
    tasks = [record_task(experience_base, tool_calls, value) for value in (10, 20, 30)]

    experience_base.run_packager()

    [package] = experience_base.packages()
    assert package.type is PackageType.RELATIONSHIP
    assert package.history == (StateChange(PackageState.VALIDATED, "computed from 3 Tasks"),)
    assert package.goal_ids == (goal.id,)
    assert package.provenance == Provenance(
        project=PROJECT, task_ids=tuple(task.id for task in tasks)
    )


def test_a_run_that_computes_the_same_numbers_changes_nothing(
    experience_base: ExperienceBase, tool_calls: Metric
) -> None:
    record_tasks(experience_base, tool_calls, [10, 20, 40])
    experience_base.run_packager()
    computed = experience_base.packages()

    experience_base.run_packager()

    assert experience_base.packages() == computed


def test_a_run_that_computes_different_numbers_replaces_the_relationship_package(
    experience_base: ExperienceBase, tool_calls: Metric
) -> None:
    record_tasks(experience_base, tool_calls, [10, 20])
    experience_base.run_packager()
    [earlier] = relationship_packages(experience_base)
    record_task(experience_base, tool_calls, 30)

    experience_base.run_packager()

    [replacement] = relationship_packages(experience_base)
    assert replacement.baseline is not None
    assert (replacement.baseline.sample_size, replacement.baseline.median) == (3, 20)
    superseded = experience_base.package(earlier.id)
    assert superseded.state is PackageState.SUPERSEDED
    assert superseded.superseded_by == replacement.id
    assert superseded.baseline == earlier.baseline


def test_a_run_finishes_a_replacement_an_interrupted_run_left_half_done(
    experience_base: ArrangeableExperienceBase, tool_calls: Metric
) -> None:
    record_task(experience_base, tool_calls, 10)
    experience_base.run_packager()
    [earlier] = relationship_packages(experience_base)
    record_task(experience_base, tool_calls, 30)
    experience_base.run_packager()
    [replacement] = relationship_packages(experience_base)
    experience_base.arrange_state_change(earlier.id, PackageState.VALIDATED)

    experience_base.run_packager()

    assert relationship_packages(experience_base) == [replacement]
    assert experience_base.package(earlier.id).superseded_by == replacement.id


def redefine(experience_base: ExperienceBase, metric: Metric) -> Metric:
    return experience_base.redefine_metric(
        metric.id,
        definition="Number of tool calls in the Task's Trace, without retries.",
        kind=MetricKind.OBJECTIVE,
    )


def test_a_redefined_metrics_baseline_replaces_the_earlier_versions(
    experience_base: ExperienceBase, tool_calls: Metric
) -> None:
    record_tasks(experience_base, tool_calls, [10, 20])
    experience_base.run_packager()
    [earlier] = relationship_packages(experience_base)
    redefined = redefine(experience_base, tool_calls)
    record_task(experience_base, redefined, 4)
    record_task(experience_base, tool_calls, 50)

    experience_base.run_packager()

    [replacement] = relationship_packages(experience_base)
    assert replacement.baseline is not None
    assert replacement.baseline.metric == redefined
    assert (replacement.baseline.sample_size, replacement.baseline.median) == (1, 4)
    assert experience_base.package(earlier.id).superseded_by == replacement.id


def test_a_redefined_metric_with_no_values_yet_keeps_the_earlier_versions_baseline(
    experience_base: ExperienceBase, tool_calls: Metric
) -> None:
    record_tasks(experience_base, tool_calls, [10, 20])
    experience_base.run_packager()
    computed = experience_base.packages()
    redefine(experience_base, tool_calls)

    experience_base.run_packager()

    assert experience_base.packages() == computed
