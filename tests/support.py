"""Test support shared across the suite: an Experience Base that tests can arrange Packages in, the
Goal those Packages link to, a fake Harness Adapter and a fake foundation model.

Only the Packager writes the Experience Base (ADR-0001), so the core public API cannot put a Package
into it. Tests that need Packages in some state before a Packager run arrange them through
`ArrangeableExperienceBase`, which exists only here.
"""

from collections.abc import Callable, Iterable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

from experience_factory import (
    ApplicabilityScope,
    Characterization,
    Clock,
    EvidencePack,
    ExperienceBase,
    FoundationModel,
    FoundationModelCapability,
    Goal,
    HarnessCapability,
    JsonValue,
    ModelRefusalError,
    ModelRequest,
    ModelResponse,
    Package,
    PackageState,
    PackageType,
    Provenance,
    Task,
    TokenUsage,
    TraceSegment,
)
from experience_factory.analysis_worker import StartAnalyst
from experience_factory.clock import utc_now
from experience_factory.packages import ExperienceBasePackages
from experience_factory.sqlite_store import SqliteStore

PROJECT = "experience-factory"
CHARACTERIZATION = Characterization(schema_version="1", attributes={"task_type": "bugfix"})


class ArrangeableExperienceBase(ExperienceBase):
    """The Experience Base the core opens, plus a way to put Packages straight into it in any state,
    with the same checks a Package written by the Packager gets."""

    def __init__(
        self,
        store: SqliteStore,
        *,
        clock: Clock = utc_now,
        start_analyst: StartAnalyst | None = None,
        foundation_models: Iterable[FoundationModel] = (),
    ) -> None:
        super().__init__(
            store, clock=clock, start_analyst=start_analyst, foundation_models=foundation_models
        )
        self._arranged_packages = ExperienceBasePackages(store)

    def arrange_package(
        self,
        state: PackageState = PackageState.LESSON_LEARNED,
        *,
        goal_ids: Iterable[str],
        type: PackageType = PackageType.PROCESS,
        title: str = "Run the failing test alone first",
        summary: str = "Rerun only the failing test before rerunning the suite.",
        content: str = "When a test fails, rerun it alone to see whether it is flaky.",
        scope: ApplicabilityScope | None = None,
        evidence: Iterable[str] = ("task-1#span-3",),
        provenance: Provenance | None = None,
        reason: str = "arranged by the test",
        superseded_by: str | None = None,
    ) -> Package:
        """Put a Package into the Experience Base in `state`, entered for `reason`, and return it.

        Each linked Goal must exist. A Superseded Package must name the existing Package that
        replaced it as `superseded_by`, and no other Package may name one.
        """
        return self._arranged_packages.add(
            type=type,
            state=state,
            title=title,
            summary=summary,
            content=content,
            scope=scope or ApplicabilityScope(project=PROJECT, attributes={}),
            goal_ids=goal_ids,
            evidence=evidence,
            provenance=provenance or Provenance(project=PROJECT, task_ids=("task-1",)),
            reason=reason,
            superseded_by=superseded_by,
        )

    def arrange_state_change(
        self,
        package_id: str,
        state: PackageState,
        *,
        reason: str = "arranged by the test",
        superseded_by: str | None = None,
    ) -> Package:
        """Move the Package with id `package_id` into `state`, entered for `reason`, and return it,
        with the same checks as a Package arranged in that state."""
        return self._arranged_packages.change_state(
            package_id, state, reason=reason, superseded_by=superseded_by
        )


def open_arrangeable_experience_base(
    path: Path | str,
    *,
    clock: Clock = utc_now,
    start_analyst: StartAnalyst | None = None,
    foundation_models: Iterable[FoundationModel] = (),
) -> ArrangeableExperienceBase:
    """Open (creating if needed) the Experience Base at `path`, as `open_experience_base` does,
    except that ending a Task starts no Analyst worker unless `start_analyst` is given: the queued
    Task waits for `run_analyst`, as it would for the scheduled run. Its foundation models are
    `foundation_models` only, so no test reaches a real provider."""
    return ArrangeableExperienceBase(
        SqliteStore(Path(path)),
        clock=clock,
        start_analyst=start_analyst,
        foundation_models=foundation_models,
    )


def define_goal(experience_base: ExperienceBase) -> Goal:
    """Define an Organization Goal for Packages to link to."""
    return experience_base.define_organization_goal(
        purpose="reduce",
        issue="wasted tool calls",
        object="agent Tasks",
        viewpoint="the Organization",
    )


def define_project_goal(
    experience_base: ExperienceBase, project: str = PROJECT, *, issue: str = "flaky test reruns"
) -> Goal:
    """Propose a Project Goal for `project` and approve it, so a Task's start may select it."""
    goal = experience_base.propose_project_goal(
        project, purpose="reduce", issue=issue, object="agent Tasks", viewpoint="the Project"
    )
    experience_base.approve_goal(goal.id)
    return goal


def open_started_task(
    experience_base: ExperienceBase,
    *,
    goal_ids: Iterable[str],
    characterization: Characterization = CHARACTERIZATION,
    holdout: bool = False,
    project: str = PROJECT,
) -> Task:
    """Open a Task as its Harness Adapter does, and record its start as the Advisor does."""
    task = experience_base.start_session(project)
    experience_base.record_task_start(
        task.id, characterization=characterization, goal_ids=goal_ids, holdout=holdout
    )
    return task


class FakeHarnessAdapter:
    """Drives the core the way a Harness Adapter does, using only the core public API: reports
    Task boundaries in its Project, hands over Traces, submits Evidence Packs and declares the
    capabilities of the adapter called `name`."""

    def __init__(
        self, experience_base: ExperienceBase, *, project: str = PROJECT, name: str = "fake-harness"
    ) -> None:
        self._experience_base = experience_base
        self._project = project
        self.name = name

    def start_session(
        self,
        *,
        work_item: str | None = None,
        continues: Task | None = None,
        depends_on: Sequence[Task] = (),
    ) -> Task:
        return self._experience_base.start_session(
            self._project,
            work_item=work_item,
            continues_task=None if continues is None else continues.id,
            depends_on=[task.id for task in depends_on],
        )

    def end_task(self, task: Task) -> None:
        self._experience_base.end_task(task.id)

    def hand_over(self, task: Task, segment: TraceSegment) -> None:
        """Hand over a segment already converted into the harness-neutral schema."""
        self._experience_base.hand_over_trace_segment(task.id, segment)

    def submit(self, task: Task, pack: EvidencePack) -> None:
        self._experience_base.submit_evidence_pack(task.id, pack)

    def declare(self, capabilities: Iterable[HarnessCapability]) -> None:
        self._experience_base.declare_harness_adapter(self.name, capabilities=capabilities)


FAKE_PROVIDER = "fake"


class FakeFoundationModel:
    """A deterministic foundation model at the boundary (ADR-0005), for provider `FAKE_PROVIDER`.

    Every request gets `answer`, or `outcome_answer` if its output schema asks for a rating (an
    Outcome assessment), or `lesson_answer` if it asks for lessons (a Lesson Learned proposal), or
    `gqm_answer` if it asks for Questions (a GQM proposal), or `comparison_answer` if it asks which
    Lessons Learned say the same, or `contradiction_answer` if it asks what contradicts a lesson,
    from the model the request names unless `served_by` names another (as a provider's refusal
    fallback would), using `input_tokens` and `output_tokens`. It prices usage at
    $1 per million input tokens and $2 per million output tokens, except for a model named
    "fake-unpriced", which it cannot price. It refuses a request whose input holds the text
    `refuses`, and calls `while_answering` during every request.
    """

    provider = FAKE_PROVIDER
    capabilities: frozenset[FoundationModelCapability] = frozenset()

    def __init__(self) -> None:
        self.answer: dict[str, JsonValue] = {"reasoning": "A sound plan.", "value": 3}
        self.outcome_answer: dict[str, JsonValue] = {
            "reasoning": "The flaky test passes and nothing regressed.",
            "rating": "positive",
            "evidence": [],
        }
        self.lesson_answer: dict[str, JsonValue] = {"lessons": []}
        self.gqm_answer: dict[str, JsonValue] = {"metrics": [], "questions": []}
        self.comparison_answer: dict[str, JsonValue] = {"groups": [], "repeats": []}
        self.contradiction_answer: dict[str, JsonValue] = {"reasoning": "", "contradicted_by": []}
        self.refuses: str | None = None
        self.while_answering: Callable[[], object] = lambda: None
        self.served_by: str | None = None
        self.input_tokens = 500
        self.output_tokens = 50

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.while_answering()
        if self.refuses is not None and self.refuses in request.input:
            raise ModelRefusalError("refused, as the test asked")
        properties = request.output_schema.get("properties")
        asks_for = properties if isinstance(properties, dict) else {}
        if "rating" in asks_for:
            output = self.outcome_answer
        elif "lessons" in asks_for:
            output = self.lesson_answer
        elif "questions" in asks_for:
            output = self.gqm_answer
        elif "groups" in asks_for:
            output = self.comparison_answer
        elif "contradicted_by" in asks_for:
            output = self.contradiction_answer
        else:
            output = self.answer
        return ModelResponse(
            output=dict(output),
            model=self.served_by or request.model,
            usage=TokenUsage(input_tokens=self.input_tokens, output_tokens=self.output_tokens),
        )

    def cost_usd(self, model: str, usage: TokenUsage) -> float | None:
        if model == "fake-unpriced":
            return None
        return (usage.input_tokens * 1 + usage.output_tokens * 2) / 1_000_000


class FakeClock:
    """The time the core reads, moved forward by the test."""

    def __init__(self) -> None:
        self.now = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, by: timedelta) -> None:
        self.now += by
