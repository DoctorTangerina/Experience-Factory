"""The core public API. Harness Adapters, the CLI and the tests all go through this object."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import timedelta
from pathlib import Path
from types import TracebackType
from typing import Self

from experience_factory.analysis_worker import StartAnalyst, detached_analyst_worker
from experience_factory.analyst import Analyst, AnalystRun
from experience_factory.claim_cross_check import ClaimTraceMismatch
from experience_factory.clock import Clock, utc_now
from experience_factory.data_packages import Characterization, DataPackageRecord, DataPackages
from experience_factory.evidence_packs import EvidencePack, EvidencePacks
from experience_factory.foundation_model import FoundationModel, FoundationModels
from experience_factory.gqm import (
    ApprovalState,
    Goal,
    GoalStatement,
    GqmElement,
    GqmPlan,
    Judge,
    Metric,
    MetricDefinition,
    MetricKind,
    Question,
)
from experience_factory.gqm_proposals import GqmProposal
from experience_factory.harness_adapters import (
    HarnessAdapters,
    HarnessCapabilities,
    HarnessCapability,
)
from experience_factory.lesson_admission import LessonAdmission
from experience_factory.lesson_contradictions import LessonContradiction
from experience_factory.lesson_promotion import LessonPromotion
from experience_factory.lessons import LessonLearnedProposal
from experience_factory.outcomes import DownstreamSignalKind, Outcome
from experience_factory.packager import Packager
from experience_factory.packages import ExperienceBasePackages, Package, PackageState
from experience_factory.relationship_packages import RelationshipPackages
from experience_factory.sqlite_store import SqliteStore
from experience_factory.step_models import ExperienceFactoryStep, StepModel, StepModels
from experience_factory.storage import Store
from experience_factory.tasks import Task, TaskBoundaries
from experience_factory.trace_retention import TraceRetention
from experience_factory.traces import Trace, Traces, TraceSegment


class ExperienceBase:
    """One open Experience Base: the GQM plan, Data Packages, Packages and, later, everything
    else."""

    def __init__(
        self,
        store: Store,
        *,
        clock: Clock = utc_now,
        start_analyst: StartAnalyst | None = None,
        foundation_models: Iterable[FoundationModel] = (),
    ) -> None:
        self._store = store
        self._clock = clock
        self._start_analyst = start_analyst
        self._plan = GqmPlan(store)
        self._data_packages = DataPackages(store, store)
        self._task_boundaries = TaskBoundaries(store, clock)
        self._harness_adapters = HarnessAdapters(store)
        self._traces = Traces(store, store)
        self._trace_retention = TraceRetention(store, store, store, self._traces)
        self._evidence_packs = EvidencePacks(store, store)
        self._packages = ExperienceBasePackages(store)
        self._step_models = StepModels(store)
        models = FoundationModels(foundation_models)
        self._lesson_promotion = LessonPromotion(
            store, self._packages, self._step_models, models, clock
        )
        self._packager = Packager(
            LessonAdmission(store, store, self._plan),
            RelationshipPackages(store, store, self._packages, self._data_packages),
            self._lesson_promotion,
        )
        self._analyst = Analyst(
            store,
            store,
            self._plan,
            self._traces,
            self._evidence_packs,
            self._data_packages,
            self._packages,
            self._step_models,
            models,
            clock,
        )

    def close(self) -> None:
        self._store.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.close()

    # GQM plan

    def define_organization_goal(
        self, *, purpose: str, issue: str, object: str, viewpoint: str
    ) -> Goal:
        """Define a standing Organization Goal from the GQM template."""
        return self._plan.define_organization_goal(
            GoalStatement(purpose=purpose, issue=issue, object=object, viewpoint=viewpoint)
        )

    def propose_project_goal(
        self, project: str, *, purpose: str, issue: str, object: str, viewpoint: str
    ) -> Goal:
        """Propose a Project Goal for `project` from the GQM template (the Experience Factory's
        operation). It waits for a human to approve or reject it, and is not selectable until
        approved."""
        return self._plan.propose_project_goal(
            project,
            GoalStatement(purpose=purpose, issue=issue, object=object, viewpoint=viewpoint),
        )

    def approve_goal(self, goal_id: str) -> None:
        """Approve the proposed Goal with id `goal_id`, putting it in force."""
        self._plan.change_approval_state(GqmElement.GOAL, goal_id, ApprovalState.APPROVED)

    def reject_goal(self, goal_id: str) -> None:
        """Reject the proposed Goal with id `goal_id`. A rejected Goal is never in force."""
        self._plan.change_approval_state(GqmElement.GOAL, goal_id, ApprovalState.REJECTED)

    def retire_goal(self, goal_id: str) -> None:
        """Retire the approved Goal with id `goal_id`, taking it out of force for good.

        Tasks stop selecting it. Data already recorded under it stays in the Data Packages.
        """
        self._plan.change_approval_state(GqmElement.GOAL, goal_id, ApprovalState.RETIRED)

    def redefine_goal(
        self, goal_id: str, *, purpose: str, issue: str, object: str, viewpoint: str
    ) -> Goal:
        """Change what the Goal with id `goal_id` states, creating its next version (a human's
        operation).

        The new version keeps the Goal's approval state and its Questions. A Task recorded before
        keeps the version it selected. A rejected or retired Goal cannot be redefined.
        """
        return self._plan.redefine_goal(
            goal_id,
            GoalStatement(purpose=purpose, issue=issue, object=object, viewpoint=viewpoint),
        )

    def selectable_project_goals(self, project: str) -> list[Goal]:
        """The Project Goals in force for `project`, in the order proposed: approved and not
        retired, each with its Questions and Metrics in force."""
        return self._plan.selectable_project_goals(project)

    def add_question(self, goal_id: str, *, text: str) -> Question:
        """Refine the Goal with id `goal_id` by a Question, in force at once (a human added it)."""
        return self._plan.add_question(goal_id, text=text)

    def propose_question(self, goal_id: str, *, text: str) -> Question:
        """Propose a Question refining the Goal with id `goal_id`. It is not in force until a human
        approves it. The Analyst's own proposals come from its analyses (`gqm_proposals`)."""
        return self._plan.add_question(goal_id, text=text, state=ApprovalState.PROPOSED)

    def approve_question(self, question_id: str) -> None:
        """Approve the proposed Question with id `question_id`, putting it in force."""
        self._plan.change_approval_state(GqmElement.QUESTION, question_id, ApprovalState.APPROVED)

    def reject_question(self, question_id: str) -> None:
        """Reject the proposed Question with id `question_id`. It is never in force."""
        self._plan.change_approval_state(GqmElement.QUESTION, question_id, ApprovalState.REJECTED)

    def redefine_question(self, question_id: str, *, text: str) -> Question:
        """Change the text of the Question with id `question_id`, creating its next version (a
        human's operation).

        The new version keeps the Question's approval state and its Metrics. A rejected Question
        cannot be redefined.
        """
        return self._plan.redefine_question(question_id, text)

    def add_metric(
        self,
        question_id: str,
        *,
        name: str,
        definition: str,
        kind: MetricKind,
        rubric: str | None = None,
        judge: Judge | None = None,
        computation: str | None = None,
    ) -> Metric:
        """Answer the Question with id `question_id` by a Metric of the given kind, in force at
        once (a human added it).

        A Judged Metric must carry the rubric it is assessed against and the judge that assesses it.
        An Objective Metric is extracted by the Analyst if it names its `computation`, the id of
        the deterministic code that measures it (`objective_metrics`).
        """
        return self._plan.add_metric(
            question_id,
            name=name,
            definition=MetricDefinition(
                text=definition, kind=kind, rubric=rubric, judge=judge, computation=computation
            ),
        )

    def propose_metric(
        self,
        question_id: str,
        *,
        name: str,
        definition: str,
        kind: MetricKind,
        rubric: str | None = None,
        judge: Judge | None = None,
        computation: str | None = None,
    ) -> Metric:
        """Propose a Metric answering the Question with id `question_id`. It is checked like an
        added Metric, and not in force until a human approves it. The Analyst's own proposals come
        from its analyses (`gqm_proposals`)."""
        return self._plan.add_metric(
            question_id,
            name=name,
            definition=MetricDefinition(
                text=definition, kind=kind, rubric=rubric, judge=judge, computation=computation
            ),
            state=ApprovalState.PROPOSED,
        )

    def approve_metric(self, metric_id: str) -> None:
        """Approve the proposed Metric with id `metric_id`, putting it in force."""
        self._plan.change_approval_state(GqmElement.METRIC, metric_id, ApprovalState.APPROVED)

    def reject_metric(self, metric_id: str) -> None:
        """Reject the proposed Metric with id `metric_id`. It is never in force."""
        self._plan.change_approval_state(GqmElement.METRIC, metric_id, ApprovalState.REJECTED)

    def approval_state(self, element: GqmElement, element_id: str) -> ApprovalState:
        """Where the GQM plan element `element` with id `element_id` stands: proposed, approved,
        rejected or retired (only Goals are retired). Only approved elements are in force."""
        return self._plan.approval_state(element, element_id)

    def metrics_in_force(self, question_id: str) -> list[Metric]:
        """The Metrics in force for the Question with id `question_id`, at their latest versions
        in the order added: the approved ones, and none unless the Question and its Goal are in
        force too. These are the Metrics the Analyst extracts."""
        return self._plan.metrics_in_force(question_id)

    def redefine_metric(
        self,
        metric_id: str,
        *,
        definition: str,
        kind: MetricKind,
        rubric: str | None = None,
        judge: Judge | None = None,
        computation: str | None = None,
    ) -> Metric:
        """Change the definition of the Metric with id `metric_id`, creating its next version (a
        human's operation).

        The new definition is stated in full and checked like a new Metric; the name, Question and
        approval state carry over. Values already recorded stay attached to the version that
        measured them, and the GQM plan holds only the new version from now on. A rejected Metric
        cannot be redefined.
        """
        return self._plan.redefine_metric(
            metric_id,
            MetricDefinition(
                text=definition, kind=kind, rubric=rubric, judge=judge, computation=computation
            ),
        )

    def list_organization_goals(self) -> list[Goal]:
        """The Organization Goals in force with their Questions and Metrics in force, each in the
        order added.

        Each Metric appears at its latest version only.
        """
        return self._plan.list_organization_goals()

    # Task boundaries (the Harness Adapter's operations)

    def start_session(
        self,
        project: str,
        *,
        work_item: str | None = None,
        continues_task: str | None = None,
        depends_on: Sequence[str] = (),
    ) -> Task:
        """Assign a harness session starting in `project` to its Task, and return that Task.

        The session continues `continues_task` if it declares one (a Task in `project`),
        otherwise the Task bound to `work_item`, otherwise it opens a new Task bound to
        `work_item` (to none if None). A continued Task that has ended is reopened: same id, work
        item and Predecessor Tasks, open again. A work item has at most one Task, ever.

        A session naming a work item may continue the Task bound to it, or a Task with no work item
        if the work item has no Task yet: the work item is then bound to that Task. Any other
        pairing is refused.

        `depends_on` names the Predecessor Tasks of a new Task, earlier Tasks in `project`. They are
        fixed when the Task first opens, so a session that joins or reopens a Task cannot declare
        any (ADR-0007).
        """
        return self._task_boundaries.start_session(
            project, work_item=work_item, continues_task=continues_task, depends_on=depends_on
        )

    def end_task(self, task_id: str) -> None:
        """End the open Task with id `task_id`. A later session that continues it, or names its
        work item, reopens it. Its Trace ages from its most recent end.

        Ending the Task queues it for the Analyst and starts the Analyst's worker for it, which
        runs in a detached process and does not hold up the caller (ADR-0004).
        """
        self._task_boundaries.end_task(task_id)
        if self._start_analyst is not None:
            self._start_analyst(task_id)

    def get_task(self, task_id: str) -> Task:
        """The Task with id `task_id`."""
        return self._task_boundaries.get_task(task_id)

    # The Analyst

    def queued_for_analysis(self) -> list[str]:
        """The ids of the Tasks queued for the Analyst, in the order they were last queued. Each
        end of a Task queues it, and analysing it takes it out of the queue."""
        return self._analyst.queued()

    def run_analyst(self, task_id: str | None = None) -> None:
        """Analyse the queued Task with id `task_id`, or every queued Task if None, one at a time
        in the order queued: record the Metric values of each Task's selected Goals in force in the
        Data Packages. Objective Metric values are computed from the Task's Trace; Judged Metric
        values are assessed against their rubric, from the Trace and Evidence Pack, by the judge
        each Metric's definition names, and record the model that actually produced them. Each
        Task's Evidence Pack claims are checked against its Trace, and the claim/Trace mismatches
        found are recorded (`claim_trace_mismatches`).

        The detached worker a Task's end starts runs this for that Task; the scheduled timer runs
        it for every queued Task, retrying work a worker did not finish (ADR-0004). A Task reopened
        since it was queued stays queued until it ends again. A Task analysed before keeps the
        Metric values already recorded for it.

        A Task leaves the queue only once its analysis completes, so a worker that dies mid-way
        leaves it for the next run. If a Task's analysis fails, the other queued Tasks are still
        analysed, the failed one stays queued, and AnalysisFailedError names it.

        Each Task's analysis, completed or failed, is recorded as an Analyst run with the tokens it
        used and their cost (`analyst_runs`).

        Last, each analysis assesses the Task's Outcome per selected Goal in force, with the model
        set for the Outcome step, and records the Outcome's next revision (`outcome`), then
        proposes Lessons Learned that serve those Goals, with the model set for the Lesson Learned
        proposal step (`proposed_lessons_learned`), and finds the Project's Lessons Learned that the
        Trace contradicts, with the model set for the Trace check step (`lesson_contradictions`).
        Unlike Metric extraction, these run even once retention has reduced the Trace, from what
        was kept.
        """
        self._analyst.run(task_id)

    def analyst_runs(self) -> list[AnalystRun]:
        """Every Analyst run, one analysis of one Task, in the order run: whether it completed and
        the tokens it used, with their cost, per model actually used."""
        return self._analyst.runs()

    def set_step_model(self, step: ExperienceFactoryStep, model: StepModel) -> None:
        """Make `model` the Organization's Step Model for the Experience Factory's LLM step `step`
        (a human's operation, ADR-0005). A later setting replaces the earlier one. A step with no
        model is not run: without a model for the Outcome step, the Analyst assesses no Outcomes."""
        self._step_models.set_model(step, model)

    def step_model(self, step: ExperienceFactoryStep) -> StepModel | None:
        """The Organization's Step Model for `step`, or None if none was set."""
        return self._step_models.model(step)

    def report_downstream_signal(
        self, task_id: str, kind: DownstreamSignalKind, *, reference: str
    ) -> None:
        """Report a downstream signal of `kind` about the Task with id `task_id`, such as a revert
        of its change, with a `reference` to what it is about (such as the reverting commit).

        The Task must have ended at least once, or TaskNeverEndedError is raised. Reporting queues
        the Task for the Analyst and starts the Analyst's worker for it, as ending a Task does; the
        re-analysis revises the Task's Outcome with the signal taken into account.
        """
        self._analyst.report_downstream_signal(task_id, kind, reference)
        if self._start_analyst is not None:
            self._start_analyst(task_id)

    def outcome(self, task_id: str) -> Outcome | None:
        """The latest revision of the Outcome of the Task with id `task_id`, or None if it has
        none: it has not been analysed, selected no Goal in force, or no model is set for the
        Outcome step.

        It holds one assessment per selected Goal in force, rating the Task positive, mixed or
        negative for that Goal, with the model that produced it, and names the downstream signals
        it took into account.
        """
        revisions = self._analyst.outcome_revisions(task_id)
        return revisions[-1] if revisions else None

    def outcome_revisions(self, task_id: str) -> list[Outcome]:
        """Every revision of the Outcome of the Task with id `task_id`, oldest first. Each
        completed analysis of the Task records the next revision; none is ever removed."""
        return self._analyst.outcome_revisions(task_id)

    def proposed_lessons_learned(self, task_id: str) -> list[LessonLearnedProposal]:
        """The Lessons Learned the Analyst proposed for the Task with id `task_id`, in the order
        proposed. Each completed analysis of the Task adds its own proposals; none is ever removed.

        Each proposal names a tentative package type (product, process, tool or management), the
        Task's selected Goals in force it serves (at least one, at the versions the Task selected),
        the Trace spans and Evidence Pack claims it rests on (at least one), and the Task's
        Characterization ("no Goal, no Lesson", ADR-0003). Nothing is proposed without a model set
        for the Lesson Learned proposal step. Proposals are not in the Experience Base: they wait
        for the Packager to admit them (ADR-0001).
        """
        return self._analyst.lesson_learned_proposals(task_id)

    def gqm_proposals(self, task_id: str) -> list[GqmProposal]:
        """The Questions and Metrics the Analyst proposed to the GQM plan from the Task with id
        `task_id`, in the order proposed. Each completed analysis of the Task adds its own
        proposals; none is ever removed.

        Each proposal is one Metric for a Question in force of the Task's selected Goals in force,
        or a new Question for one of those Goals with at least one Metric, as proposed. It carries
        the pattern the Analyst found, the Trace spans and Evidence Pack claims it rests on (at
        least one) and the model that proposed it. Its elements are in the GQM plan as proposed
        and not in force until a human approves them (`approval_state`, `approve_metric`,
        `approve_question`). Nothing is proposed without a model set for the GQM proposal step,
        whose model is also the judge of a proposed Judged Metric (ADR-0013).
        """
        return self._analyst.gqm_proposals(task_id)

    def lesson_contradictions(self, task_id: str) -> list[LessonContradiction]:
        """The Lessons Learned of its Project that the Analyst found the Trace of the Task with id
        `task_id` to contradict, in the order found. Each completed analysis of the Task adds its
        own; none is ever removed. The Packager promotes no lesson they name.

        Only the lessons already in the Experience Base when the Task is analysed are checked, and
        none without a model set for the Trace check step.
        """
        return self._analyst.lesson_contradictions(task_id)

    def claim_trace_mismatches(self, task_id: str) -> list[ClaimTraceMismatch]:
        """The claim/Trace mismatches the Analyst recorded for the Task with id `task_id`, in the
        order of its Evidence Pack's claims: one per claim and cited evidence item that does not
        match the Trace, with the reasons it does not. None if none were found, or if the Task has
        not been cross-checked.

        The Trace records a command run as a tool call whose arguments hold the `command` and whose
        result holds its `exit_code`. Each cited command is compared with its last run: a PASS or
        FAIL claim is contradicted by its command exiting, respectively, with a code other than or
        equal to the evidence item's expected exit code. A claim citing an evidence item the
        Evidence Pack does not have is a mismatch whatever its status.
        """
        return self._analyst.claim_trace_mismatches(task_id)

    # Harness Adapter capabilities

    def declare_harness_adapter(
        self, adapter: str, *, capabilities: Iterable[HarnessCapability]
    ) -> None:
        """Record which optional capabilities the Harness Adapter named `adapter` supports (the
        Harness Adapter's operation). Every capability left out is unsupported.

        A later declaration replaces the earlier one, so an adapter can gain or drop capabilities.
        """
        self._harness_adapters.declare(adapter, capabilities)

    def harness_adapter_capabilities(self, adapter: str) -> HarnessCapabilities:
        """The optional capabilities the Harness Adapter named `adapter` last declared (what the
        Advisor reads to adapt delivery). An adapter that never declared supports none."""
        return self._harness_adapters.capabilities(adapter)

    # Traces (the Harness Adapter hands them over)

    def hand_over_trace_segment(self, task_id: str, segment: TraceSegment) -> None:
        """Store `segment` as the next segment of the Trace of the Task with id `task_id` (the
        Harness Adapter's operation, typically once per harness session).

        The segment must already be in the core's harness-neutral Trace schema (ADR-0005), and the
        Task must be open: hand over a session's segment before ending its Task (an ended Task
        takes segments again once a session reopens it). Secrets are scrubbed from the segment
        before it is stored, so the stored Trace never contains them.
        """
        self._traces.hand_over(task_id, segment)

    def trace(self, task_id: str) -> Trace:
        """The stored, scrubbed Trace of the Task with id `task_id`: its segments in the order
        they were handed over, or, once retention has reduced it, the spans it kept.

        Each span carries the reference Lessons Learned and Packages cite it by as evidence.
        """
        return self._traces.trace(task_id)

    # Trace retention

    def set_trace_retention_window(self, project: str, window: timedelta) -> None:
        """Keep the Traces of `project` whole for `window` after their Task ends (a human's
        operation). A later setting replaces the earlier one. The default window is deferred, so a
        Project that never set one keeps its Traces whole."""
        self._trace_retention.set_window(project, window)

    def trace_retention_window(self, project: str) -> timedelta | None:
        """The Trace retention window `project` set, or None if it never set one."""
        return self._trace_retention.window(project)

    def apply_trace_retention(self) -> None:
        """Reduce every Trace whose Task ended longer ago than its Project's retention window to
        the spans cited by live Lessons Learned or Packages (not Retired or Superseded), or by
        Lesson Learned proposals awaiting the Packager's admission, removing the rest of the Trace.
        The Task's extracted Metrics and Evidence Pack are kept.

        The scheduled timer runs this periodically (ADR-0004). A reduced Trace loses a retained
        span once nothing live and no proposal awaiting admission cites it any more.
        """
        self._trace_retention.apply(self._clock())

    # Evidence Packs (the Harness Adapter collects them at Task end)

    def submit_evidence_pack(self, task_id: str, pack: EvidencePack) -> None:
        """Store `pack` as the Evidence Pack of the Task with id `task_id` (the Harness Adapter's
        operation, at Task end). The Task may be open or already ended; submitting does not reopen
        it.

        A Task keeps one Evidence Pack, so submitting again replaces the earlier pack.
        """
        self._evidence_packs.submit(task_id, pack)

    def evidence_pack(self, task_id: str) -> EvidencePack | None:
        """The Evidence Pack stored for the Task with id `task_id`, or None if none was
        submitted."""
        return self._evidence_packs.evidence_pack(task_id)

    # Data Packages

    def record_task_start(
        self,
        task_id: str,
        *,
        characterization: Characterization,
        goal_ids: Iterable[str],
        holdout: bool,
    ) -> None:
        """Record the start of the Task with id `task_id`, which a session opened: its
        Characterization, selected Goals and Holdout assignment (the Advisor's operation, ADR-0008).

        All three are fixed at Task start, so a start is recorded once, and only while the Task is
        open for the first time: not once it has ended, even if reopened. Each Goal must be a
        Project Goal of the Task's Project, and is recorded at the version in force now.
        """
        self._data_packages.record_task_start(
            task_id, characterization=characterization, goal_ids=goal_ids, holdout=holdout
        )

    def record_metric_value(
        self,
        task_id: str,
        *,
        metric_id: str,
        metric_version: int,
        value: float,
        judged_by_model: str | None = None,
    ) -> None:
        """Record the value a Metric version measured for a Task whose start is recorded.

        The Metric must be approved; any of its versions may be recorded, since the Task may have
        run before a redefinition. A Judged Metric's value must name `judged_by_model`, the model
        that actually produced it.
        """
        self._data_packages.record_metric_value(
            task_id,
            metric_id=metric_id,
            metric_version=metric_version,
            value=value,
            judged_by_model=judged_by_model,
        )

    def data_package_records(self) -> list[DataPackageRecord]:
        """Every recorded Metric value with its measurement context, in the order recorded."""
        return self._data_packages.records()

    def export_data_packages(self, path: Path | str) -> None:
        """Write every Data Package record to a Parquet file at `path`, one row per value.

        Each row names the Metric version and kind and carries the Task's Characterization and
        schema version, its selected Goals and its Holdout assignment.
        """
        from experience_factory.data_package_export import write_parquet

        write_parquet(self._data_packages.records(), Path(path))

    # Packages

    def package(self, package_id: str) -> Package:
        """The Package with id `package_id`, in any state, with its state history."""
        return self._packages.package(package_id)

    def packages(self, *, state: PackageState | None = None) -> list[Package]:
        """The Packages in the Experience Base in the order written, only those in `state` if
        given. Retired and Superseded Packages are never deleted, so they are always listed."""
        return self._packages.packages(state)

    # The Packager

    def run_packager(self) -> None:
        """Run the Packager once across all Tasks: the periodic run a scheduled timer triggers
        (ADR-0004). It admits the Lessons Learned the Analyst proposed, computes the Relationship
        Packages from the Data Packages recorded so far, promotes the Lessons Learned that recur
        across Tasks to Candidate Packages, and expires those that stopped recurring. Validation and
        the other retirements are not built yet.

        A proposal whose Goals are all out of force by now is declined: it is never admitted.
        Promotion needs the recurrence threshold and the Step Models of the lesson comparison and
        Trace check steps; expiry needs the expiry window and the lesson comparison's Step Model.

        Raises LessonPromotionFailedError, once everything else is done, if promoting or expiring
        the Lessons Learned of any Project failed. The next run tries again.
        """
        self._packager.run()

    def set_recurrence_threshold(self, tasks: int) -> None:
        """Promote a Lesson Learned once it was learned from `tasks` Tasks, at least two (a human's
        operation). A later setting replaces the earlier one. The default is deferred, so nothing is
        promoted until it is set."""
        self._lesson_promotion.set_recurrence_threshold(tasks)

    def recurrence_threshold(self) -> int | None:
        """How many Tasks a lesson must recur in to be promoted, or None if it was never set."""
        return self._lesson_promotion.recurrence_threshold()

    def set_lesson_expiry_window(self, window: timedelta) -> None:
        """Expire a Lesson Learned once no other Task has repeated it for `window` (a human's
        operation). A later setting replaces the earlier one. The default is deferred, so nothing
        expires until it is set."""
        self._lesson_promotion.set_expiry_window(window)

    def lesson_expiry_window(self) -> timedelta | None:
        """The expiry window for Lessons Learned, or None if it was never set."""
        return self._lesson_promotion.expiry_window()

    def admit_predecessor_lessons(self, task_id: str) -> None:
        """Admit the Lessons Learned proposed for the Predecessor Tasks of the starting Task with
        id `task_id`, and nothing else (what the Advisor requests before it pushes).

        It does not wait for the Analyst: a Predecessor Task not analysed yet has nothing to admit,
        and its Lessons Learned are admitted by a later run.
        """
        self._packager.admit_predecessor_lessons(task_id)


def open_experience_base(
    path: Path | str,
    *,
    clock: Clock = utc_now,
    start_analyst: StartAnalyst | None = None,
    foundation_models: Iterable[FoundationModel] | None = None,
) -> ExperienceBase:
    """Open (creating if needed) the Experience Base stored in the SQLite database at `path`.

    `clock` is where the core reads the current time, such as when a Task ends; tests pass a fake.
    `start_analyst` starts the Analyst for a Task that has just ended; by default it starts a
    detached worker process on this database. `foundation_models` are the adapters the Experience
    Factory's LLM steps call, one per provider; by default the Anthropic adapter, which reads its
    credentials from the environment only when first called (ADR-0005).
    """
    path = Path(path)
    if start_analyst is None:
        start_analyst = detached_analyst_worker(path)
    if foundation_models is None:
        from experience_factory.anthropic_adapter import AnthropicFoundationModel

        foundation_models = [AnthropicFoundationModel()]
    return ExperienceBase(
        SqliteStore(path),
        clock=clock,
        start_analyst=start_analyst,
        foundation_models=foundation_models,
    )
