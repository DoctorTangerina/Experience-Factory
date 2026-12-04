"""SQLite implementation of the storage interface, in WAL mode (ADR-0004)."""

from __future__ import annotations

import contextlib
import gzip
import json
import os
import sqlite3
import uuid
from collections.abc import Generator, Mapping, Sequence
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path

from experience_factory.analyst import AnalystRun, ModelUsage, QueuedAnalysis
from experience_factory.claim_cross_check import ClaimTraceMismatch, MismatchReason
from experience_factory.data_packages import (
    AttributeValue,
    Characterization,
    DataPackageRecord,
    DuplicateValueError,
    TaskStartNotRecordedError,
)
from experience_factory.evidence_packs import EvidencePack, decode_pack, encode_pack
from experience_factory.gqm import (
    ApprovalState,
    Goal,
    GoalStatement,
    GqmElement,
    Judge,
    Metric,
    MetricDefinition,
    MetricKind,
    Question,
    UnknownElementError,
)
from experience_factory.gqm_proposals import GqmProposal
from experience_factory.harness_adapters import HarnessCapability
from experience_factory.lesson_contradictions import LessonContradiction
from experience_factory.lessons import LessonLearnedProposal
from experience_factory.outcomes import (
    AssessmentSource,
    DownstreamSignal,
    DownstreamSignalKind,
    GoalAssessment,
    Outcome,
    OutcomeRating,
)
from experience_factory.packages import (
    ApplicabilityScope,
    Baseline,
    Package,
    PackageState,
    PackageType,
    Provenance,
    StateChange,
)
from experience_factory.step_models import ExperienceFactoryStep, StepModel
from experience_factory.tasks import Task
from experience_factory.trace_retention import TaskEnd
from experience_factory.traces import (
    RetainedSpans,
    TraceEvent,
    TraceSegment,
    decode_event,
    decode_segment,
    encode_event,
    encode_segment,
)

_MICROSECOND = timedelta(microseconds=1)

_TABLES = {
    GqmElement.GOAL: "goals",
    GqmElement.QUESTION: "questions",
    GqmElement.METRIC: "metrics",
}


class _GoalLevel(StrEnum):
    """Whether a stored Goal is an Organization Goal or a Project Goal."""

    ORGANIZATION = "organization"
    PROJECT = "project"


_APPROVED = ApprovalState.APPROVED.value

_GOAL_COLUMNS = "id, version, purpose, issue, object, viewpoint"
_METRIC_COLUMNS = (
    "id, version, question_id, name, definition, kind, rubric,"
    " judge_provider, judge_model, judge_effort, computation"
)

_TASK_COLUMNS = "id, project, work_item, state"

# Every version of a GQM plan element is one row, sharing the element's approval state and its place
# in the order elements were added (seq). Questions belong to a Goal and Metrics to a Question
# across all of its versions; goal_version and question_version only record which version of the
# parent was current when the row was stored.
_SCHEMA = """
CREATE TABLE IF NOT EXISTS goals (
    id        TEXT    NOT NULL,
    version   INTEGER NOT NULL,
    level     TEXT    NOT NULL CHECK (level IN ('organization', 'project')),
    project   TEXT    CHECK ((level = 'project') = (project IS NOT NULL)),
    state     TEXT    NOT NULL CHECK (state IN ('proposed', 'approved', 'rejected', 'retired')),
    purpose   TEXT    NOT NULL,
    issue     TEXT    NOT NULL,
    object    TEXT    NOT NULL,
    viewpoint TEXT    NOT NULL,
    seq       INTEGER NOT NULL,
    PRIMARY KEY (id, version)
);

CREATE TABLE IF NOT EXISTS questions (
    id           TEXT    NOT NULL,
    version      INTEGER NOT NULL,
    goal_id      TEXT    NOT NULL,
    goal_version INTEGER NOT NULL,
    text         TEXT    NOT NULL,
    state        TEXT    NOT NULL CHECK (state IN ('proposed', 'approved', 'rejected')),
    seq          INTEGER NOT NULL,
    PRIMARY KEY (id, version),
    FOREIGN KEY (goal_id, goal_version) REFERENCES goals (id, version)
);

CREATE TABLE IF NOT EXISTS metrics (
    id               TEXT    NOT NULL,
    version          INTEGER NOT NULL,
    question_id      TEXT    NOT NULL,
    question_version INTEGER NOT NULL,
    name             TEXT    NOT NULL,
    definition       TEXT    NOT NULL,
    kind             TEXT    NOT NULL CHECK (kind IN ('objective', 'judged')),
    rubric           TEXT,
    judge_provider   TEXT,
    judge_model      TEXT,
    judge_effort     TEXT,
    computation      TEXT,
    state            TEXT    NOT NULL CHECK (state IN ('proposed', 'approved', 'rejected')),
    seq              INTEGER NOT NULL,
    PRIMARY KEY (id, version),
    FOREIGN KEY (question_id, question_version) REFERENCES questions (id, version)
);

-- Each Task's start record, as the Advisor records it against the Task its Harness Adapter opened
-- (ADR-0008): its Characterization, selected Goals and Holdout assignment. The Task's Project is
-- the one in task_boundaries.
CREATE TABLE IF NOT EXISTS task_starts (
    task_id               TEXT    NOT NULL PRIMARY KEY REFERENCES task_boundaries (id),
    schema_version        TEXT    NOT NULL,
    characterization_json TEXT    NOT NULL,
    holdout               INTEGER NOT NULL CHECK (holdout IN (0, 1))
);

CREATE TABLE IF NOT EXISTS task_goals (
    task_id      TEXT    NOT NULL REFERENCES task_starts (task_id),
    goal_id      TEXT    NOT NULL,
    goal_version INTEGER NOT NULL,
    position     INTEGER NOT NULL,
    PRIMARY KEY (task_id, goal_id),
    FOREIGN KEY (goal_id, goal_version) REFERENCES goals (id, version)
);

CREATE TABLE IF NOT EXISTS metric_values (
    task_id        TEXT    NOT NULL REFERENCES task_starts (task_id),
    metric_id      TEXT    NOT NULL,
    metric_version INTEGER NOT NULL,
    value          REAL    NOT NULL,
    judged_by_model TEXT,
    seq            INTEGER NOT NULL,
    PRIMARY KEY (task_id, metric_id, metric_version),
    FOREIGN KEY (metric_id, metric_version) REFERENCES metrics (id, version)
);

-- Tasks as Harness Adapters open them: the one Task identity, which every Task-keyed table
-- references (ADR-0008).
CREATE TABLE IF NOT EXISTS task_boundaries (
    id        TEXT    NOT NULL PRIMARY KEY,
    project   TEXT    NOT NULL,
    work_item TEXT,
    state     TEXT    NOT NULL CHECK (state IN ('open', 'ended')),
    seq       INTEGER NOT NULL
);

-- A work item is bound to at most one Task per Project, ever, even with concurrent sessions: a
-- later session on it reopens that Task.
CREATE UNIQUE INDEX IF NOT EXISTS one_task_per_work_item
    ON task_boundaries (project, work_item) WHERE work_item IS NOT NULL;

CREATE TABLE IF NOT EXISTS task_predecessors (
    task_id        TEXT    NOT NULL REFERENCES task_boundaries (id),
    predecessor_id TEXT    NOT NULL REFERENCES task_boundaries (id),
    position       INTEGER NOT NULL,
    PRIMARY KEY (task_id, predecessor_id)
);

-- Each Harness Adapter's latest capability declaration: one row per optional capability it
-- supports. An adapter with no rows supports none.
CREATE TABLE IF NOT EXISTS harness_capabilities (
    adapter    TEXT NOT NULL,
    capability TEXT NOT NULL,
    PRIMARY KEY (adapter, capability)
);

-- Each Trace segment is a gzip-compressed file in the trace directory next to the database
-- (ADR-0004); file names the file relative to that directory.
CREATE TABLE IF NOT EXISTS trace_segments (
    id       TEXT    NOT NULL PRIMARY KEY,
    task_id  TEXT    NOT NULL REFERENCES task_boundaries (id),
    file     TEXT    NOT NULL UNIQUE,
    seq      INTEGER NOT NULL
);

-- When each Task last ended: Trace retention ages an ended Task's Trace from this time. A reopened
-- Task keeps its row until it ends again, so only Tasks whose state is 'ended' count.
CREATE TABLE IF NOT EXISTS task_ends (
    task_id  TEXT NOT NULL PRIMARY KEY REFERENCES task_boundaries (id),
    ended_at TEXT NOT NULL
);

-- Each Project's Trace retention window, in microseconds. A Project with no row keeps its Traces.
CREATE TABLE IF NOT EXISTS trace_retention_windows (
    project   TEXT    NOT NULL PRIMARY KEY,
    window_us INTEGER NOT NULL CHECK (window_us >= 0)
);

-- The Traces retention has reduced, and the spans it kept of each, copied into the database out
-- of the segment files it deleted (ADR-0004). through is the highest span number the Trace had
-- when last reduced: segments handed over after its Task is reopened are numbered after it.
CREATE TABLE IF NOT EXISTS reduced_traces (
    task_id TEXT    NOT NULL PRIMARY KEY REFERENCES task_boundaries (id),
    through INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS retained_trace_spans (
    task_id    TEXT    NOT NULL REFERENCES reduced_traces (task_id),
    number     INTEGER NOT NULL,
    event_json TEXT    NOT NULL,
    PRIMARY KEY (task_id, number)
);

-- The Tasks queued for the Analyst: a Task is queued, atomically, each time it ends, and leaves
-- the queue once analysed. seq orders the queue and tells each end apart, so an analysis of an
-- earlier end does not dequeue a later one.
CREATE TABLE IF NOT EXISTS analysis_queue (
    task_id TEXT    NOT NULL PRIMARY KEY REFERENCES task_boundaries (id),
    seq     INTEGER NOT NULL
);

-- Every Analyst run, one analysis of one Task, completed or failed, with the tokens it used and
-- what they cost per model actually used (ADR-0005). seq orders the runs.
CREATE TABLE IF NOT EXISTS analyst_runs (
    id        TEXT    NOT NULL PRIMARY KEY,
    task_id   TEXT    NOT NULL REFERENCES task_boundaries (id),
    completed INTEGER NOT NULL CHECK (completed IN (0, 1)),
    ended_at  TEXT    NOT NULL,
    seq       INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS analyst_run_usage (
    run_id        TEXT    NOT NULL REFERENCES analyst_runs (id),
    position      INTEGER NOT NULL,
    provider      TEXT    NOT NULL,
    model         TEXT    NOT NULL,
    input_tokens  INTEGER NOT NULL,
    output_tokens INTEGER NOT NULL,
    cost_usd      REAL,
    PRIMARY KEY (run_id, position)
);

-- The Tasks whose Evidence Pack claims the Analyst checked against the Trace, and the claim/Trace
-- mismatches each check found, one row per claim and evidence item; reasons is a JSON list.
CREATE TABLE IF NOT EXISTS claim_cross_checks (
    task_id TEXT NOT NULL PRIMARY KEY REFERENCES task_boundaries (id)
);

CREATE TABLE IF NOT EXISTS claim_trace_mismatches (
    task_id          TEXT    NOT NULL REFERENCES claim_cross_checks (task_id),
    position         INTEGER NOT NULL,
    claim_id         TEXT    NOT NULL,
    evidence_id      TEXT    NOT NULL,
    command          TEXT,
    reasons          TEXT    NOT NULL,
    span             TEXT,
    traced_exit_code INTEGER,
    PRIMARY KEY (task_id, position)
);

-- The Organization's model for each Experience Factory step that has one (ADR-0005).
CREATE TABLE IF NOT EXISTS step_models (
    step     TEXT NOT NULL PRIMARY KEY,
    provider TEXT NOT NULL,
    model    TEXT NOT NULL,
    effort   TEXT NOT NULL
);

-- Downstream signals about Tasks that have ended, such as a revert, in the order reported.
CREATE TABLE IF NOT EXISTS downstream_signals (
    task_id     TEXT    NOT NULL REFERENCES task_boundaries (id),
    kind        TEXT    NOT NULL CHECK (kind IN ('revert')),
    reference   TEXT    NOT NULL,
    reported_at TEXT    NOT NULL,
    seq         INTEGER NOT NULL
);

-- Every revision of each Task's Outcome, numbered from 1, with one assessment per Goal. Signals
-- are only ever added, so signals_considered (how many of the Task's first signals the revision
-- took into account) names them; evidence is a JSON list.
CREATE TABLE IF NOT EXISTS outcome_revisions (
    task_id            TEXT    NOT NULL REFERENCES task_boundaries (id),
    revision           INTEGER NOT NULL CHECK (revision >= 1),
    assessed_at        TEXT    NOT NULL,
    signals_considered INTEGER NOT NULL CHECK (signals_considered >= 0),
    PRIMARY KEY (task_id, revision)
);

CREATE TABLE IF NOT EXISTS outcome_assessments (
    task_id      TEXT    NOT NULL,
    revision     INTEGER NOT NULL,
    position     INTEGER NOT NULL,
    goal_id      TEXT    NOT NULL,
    goal_version INTEGER NOT NULL,
    rating       TEXT    NOT NULL CHECK (rating IN ('positive', 'mixed', 'negative')),
    reasoning    TEXT    NOT NULL,
    evidence     TEXT    NOT NULL,
    source       TEXT    NOT NULL CHECK (source IN ('inferred')),
    model        TEXT    NOT NULL,
    PRIMARY KEY (task_id, revision, position),
    FOREIGN KEY (task_id, revision) REFERENCES outcome_revisions (task_id, revision),
    FOREIGN KEY (goal_id, goal_version) REFERENCES goals (id, version)
);

-- The Lessons Learned the Analyst proposed, in the order proposed, each with the Goals it serves
-- at the versions the Task selected. Its Characterization is the Task's, in task_starts. Rows are
-- never deleted; evidence is a JSON list.
CREATE TABLE IF NOT EXISTS lesson_proposals (
    id           TEXT    NOT NULL PRIMARY KEY,
    task_id      TEXT    NOT NULL REFERENCES task_starts (task_id),
    statement    TEXT    NOT NULL,
    package_type TEXT    NOT NULL
        CHECK (package_type IN ('product', 'process', 'tool', 'management')),
    evidence     TEXT    NOT NULL,
    model        TEXT    NOT NULL,
    proposed_at  TEXT    NOT NULL,
    seq          INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS lesson_proposal_goals (
    proposal_id  TEXT    NOT NULL REFERENCES lesson_proposals (id),
    position     INTEGER NOT NULL,
    goal_id      TEXT    NOT NULL,
    goal_version INTEGER NOT NULL,
    PRIMARY KEY (proposal_id, position),
    FOREIGN KEY (goal_id, goal_version) REFERENCES goals (id, version)
);

-- What the Packager did with each Lesson Learned proposal: the Package it was admitted as, or
-- NULL if it was declined. A proposal with no row awaits admission.
CREATE TABLE IF NOT EXISTS lesson_admissions (
    proposal_id TEXT NOT NULL PRIMARY KEY REFERENCES lesson_proposals (id),
    package_id  TEXT REFERENCES packages (id) DEFERRABLE INITIALLY DEFERRED
);

-- The Lessons Learned the Analyst found a Task's Trace to contradict, in the order found. Rows are
-- never deleted, so they outlive the spans they cite; evidence is a JSON list.
CREATE TABLE IF NOT EXISTS lesson_contradictions (
    task_id   TEXT    NOT NULL REFERENCES task_boundaries (id),
    lesson_id TEXT    NOT NULL REFERENCES packages (id),
    reasoning TEXT    NOT NULL,
    evidence  TEXT    NOT NULL,
    model     TEXT    NOT NULL,
    seq       INTEGER NOT NULL
);

-- The Organization's settings for promoting and expiring Lessons Learned that have been set.
CREATE TABLE IF NOT EXISTS lesson_settings (
    name  TEXT    NOT NULL PRIMARY KEY,
    value INTEGER NOT NULL
);

-- The Questions and Metrics the Analyst proposed to the GQM plan, in the order proposed (ADR-0013).
-- A proposal is a new Question (question_id) with its Metrics, or one Metric for a Question in
-- force (question_id NULL); its elements are in questions and metrics at version 1, where their
-- approval state lives. Rows are never deleted; evidence is a JSON list.
CREATE TABLE IF NOT EXISTS gqm_proposals (
    id          TEXT    NOT NULL PRIMARY KEY,
    task_id     TEXT    NOT NULL REFERENCES task_starts (task_id),
    question_id TEXT,
    rationale   TEXT    NOT NULL,
    evidence    TEXT    NOT NULL,
    model       TEXT    NOT NULL,
    proposed_at TEXT    NOT NULL,
    seq         INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS gqm_proposal_metrics (
    proposal_id TEXT    NOT NULL REFERENCES gqm_proposals (id),
    position    INTEGER NOT NULL,
    metric_id   TEXT    NOT NULL,
    PRIMARY KEY (proposal_id, position)
);

-- Each Task's Evidence Pack, as submitted by its Harness Adapter: at most one per Task.
CREATE TABLE IF NOT EXISTS evidence_packs (
    task_id   TEXT NOT NULL PRIMARY KEY REFERENCES task_boundaries (id),
    pack_json TEXT NOT NULL
);

-- The Experience Base's Packages. Rows are never deleted: a Retired or Superseded Package stays
-- with its state history. The current state is the last entry of package_history.
CREATE TABLE IF NOT EXISTS packages (
    id              TEXT    NOT NULL PRIMARY KEY,
    type            TEXT    NOT NULL CHECK (type IN
                        ('product', 'process', 'relationship', 'tool', 'management', 'data')),
    title           TEXT    NOT NULL,
    summary         TEXT    NOT NULL,
    content         TEXT    NOT NULL,
    scope_project   TEXT,
    scope_json      TEXT    NOT NULL,
    evidence_json   TEXT    NOT NULL,
    origin_project  TEXT    NOT NULL,
    origin_tasks_json TEXT  NOT NULL,
    superseded_by   TEXT    REFERENCES packages (id),
    seq             INTEGER NOT NULL
);

-- Goals belong to a Package across all of the Goal's versions, so only the Goal id is kept.
CREATE TABLE IF NOT EXISTS package_goals (
    package_id TEXT    NOT NULL REFERENCES packages (id),
    goal_id    TEXT    NOT NULL,
    position   INTEGER NOT NULL,
    PRIMARY KEY (package_id, goal_id)
);

CREATE TABLE IF NOT EXISTS package_history (
    package_id TEXT    NOT NULL REFERENCES packages (id),
    position   INTEGER NOT NULL,
    state      TEXT    NOT NULL CHECK (state IN
                   ('lesson_learned', 'candidate', 'validated', 'retired', 'superseded')),
    reason     TEXT    NOT NULL,
    PRIMARY KEY (package_id, position)
);

-- The numbers of a Relationship Package: at most one baseline per Package.
CREATE TABLE IF NOT EXISTS package_baselines (
    package_id     TEXT    NOT NULL PRIMARY KEY REFERENCES packages (id),
    metric_id      TEXT    NOT NULL,
    metric_version INTEGER NOT NULL,
    sample_size    INTEGER NOT NULL,
    median         REAL    NOT NULL,
    lower_quartile REAL    NOT NULL,
    upper_quartile REAL    NOT NULL,
    mean           REAL    NOT NULL,
    FOREIGN KEY (metric_id, metric_version) REFERENCES metrics (id, version)
);
"""


class SqliteStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._trace_dir = path.parent / f"{path.stem}-traces"
        # Pragmas must run outside a transaction, so set them before turning transactions on.
        self._conn = sqlite3.connect(path, autocommit=True)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA foreign_keys=ON")
        self._conn.autocommit = False
        self._conn.row_factory = sqlite3.Row
        with self._conn:
            self._conn.executescript(_SCHEMA)

    def close(self) -> None:
        self._conn.close()

    @contextlib.contextmanager
    def _write_from_latest(self) -> Generator[None]:
        """A write transaction that starts from what other processes have committed by now. Without
        it, a write fails if another process wrote since this connection last read, as happens
        during a model call (docs/pending-decisions.md, Long-lived processes)."""
        self._conn.rollback()
        with self._conn:
            yield

    def _next_seq(self, table: str) -> int:
        row = self._conn.execute(f"SELECT COALESCE(MAX(seq), 0) + 1 FROM {table}").fetchone()
        return int(row[0])

    def _exists(self, query: str, *params: object) -> bool:
        return self._conn.execute(query, params).fetchone() is not None

    def _latest_version(self, element: GqmElement, element_id: str) -> int:
        row = self._conn.execute(
            f"SELECT MAX(version) FROM {_TABLES[element]} WHERE id = ?", (element_id,)
        ).fetchone()
        if row[0] is None:
            raise UnknownElementError(f"no {element} with id {element_id!r}")
        return int(row[0])

    def add_organization_goal(self, statement: GoalStatement) -> Goal:
        return self._add_goal(_GoalLevel.ORGANIZATION, None, statement, ApprovalState.APPROVED)

    def add_project_goal(self, project: str, statement: GoalStatement) -> Goal:
        return self._add_goal(_GoalLevel.PROJECT, project, statement, ApprovalState.PROPOSED)

    def _add_goal(
        self,
        level: _GoalLevel,
        project: str | None,
        statement: GoalStatement,
        state: ApprovalState,
    ) -> Goal:
        goal = Goal(id=uuid.uuid4().hex, version=1, statement=statement)
        with self._conn:
            self._conn.execute(
                "INSERT INTO goals"
                " (id, version, level, project, state, purpose, issue, object, viewpoint, seq)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    goal.id,
                    goal.version,
                    level.value,
                    project,
                    state.value,
                    statement.purpose,
                    statement.issue,
                    statement.object,
                    statement.viewpoint,
                    self._next_seq("goals"),
                ),
            )
        return goal

    def goal_of_question(self, question_id: str) -> str:
        row = self._conn.execute(
            "SELECT goal_id FROM questions WHERE id = ? LIMIT 1", (question_id,)
        ).fetchone()
        return row["goal_id"]

    def add_goal_version(self, goal_id: str, statement: GoalStatement) -> Goal:
        with self._conn:
            goal = Goal(
                id=goal_id,
                version=self._latest_version(GqmElement.GOAL, goal_id) + 1,
                statement=statement,
            )
            self._conn.execute(
                "INSERT INTO goals"
                " (id, version, level, project, state, purpose, issue, object, viewpoint, seq)"
                " SELECT id, ?, level, project, state, ?, ?, ?, ?, seq FROM goals"
                " WHERE id = ? AND version = ?",
                (
                    goal.version,
                    statement.purpose,
                    statement.issue,
                    statement.object,
                    statement.viewpoint,
                    goal_id,
                    goal.version - 1,
                ),
            )
        return goal

    def add_question(self, goal_id: str, *, text: str, state: ApprovalState) -> Question:
        question = Question(id=uuid.uuid4().hex, version=1, goal_id=goal_id, text=text)
        with self._conn:
            self._insert_question(question, state)
        return question

    def _insert_question(self, question: Question, state: ApprovalState) -> None:
        """Store a new Question under its Goal's latest version. Call inside a transaction."""
        self._conn.execute(
            "INSERT INTO questions (id, version, goal_id, goal_version, text, state, seq)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                question.id,
                question.version,
                question.goal_id,
                self._latest_version(GqmElement.GOAL, question.goal_id),
                question.text,
                state.value,
                self._next_seq("questions"),
            ),
        )

    def add_question_version(self, question_id: str, text: str) -> Question:
        with self._conn:
            version = self._latest_version(GqmElement.QUESTION, question_id) + 1
            row = self._conn.execute(
                "SELECT goal_id FROM questions WHERE id = ? AND version = ?",
                (question_id, version - 1),
            ).fetchone()
            question = Question(id=question_id, version=version, goal_id=row["goal_id"], text=text)
            self._conn.execute(
                "INSERT INTO questions (id, version, goal_id, goal_version, text, state, seq)"
                " SELECT id, ?, goal_id, ?, ?, state, seq FROM questions"
                " WHERE id = ? AND version = ?",
                (
                    version,
                    self._latest_version(GqmElement.GOAL, question.goal_id),
                    text,
                    question_id,
                    version - 1,
                ),
            )
        return question

    def add_metric(
        self, question_id: str, *, name: str, definition: MetricDefinition, state: ApprovalState
    ) -> Metric:
        metric = Metric(
            id=uuid.uuid4().hex,
            version=1,
            question_id=question_id,
            name=name,
            definition=definition,
        )
        with self._conn:
            self._insert_metric(metric, state, self._next_seq("metrics"))
        return metric

    def get_metric(self, metric_id: str, version: int | None = None) -> Metric:
        if version is None:
            version = self._latest_version(GqmElement.METRIC, metric_id)
        return self._metric(metric_id, version)

    def add_metric_version(self, metric_id: str, definition: MetricDefinition) -> Metric:
        with self._conn:
            current = self.get_metric(metric_id)
            metric = Metric(
                id=metric_id,
                version=current.version + 1,
                question_id=current.question_id,
                name=current.name,
                definition=definition,
            )
            # The new version keeps the Metric's approval state (the same on every version) and
            # takes the first version's place in the order Metrics were added.
            first_seq = self._conn.execute(
                "SELECT MIN(seq) FROM metrics WHERE id = ?", (metric_id,)
            ).fetchone()[0]
            self._insert_metric(
                metric, self.approval_state(GqmElement.METRIC, metric_id), int(first_seq)
            )
        return metric

    def _insert_metric(self, metric: Metric, state: ApprovalState, seq: int) -> None:
        """Store one Metric version under its Question's latest version. Call inside a
        transaction."""
        question_version = self._latest_version(GqmElement.QUESTION, metric.question_id)
        definition = metric.definition
        self._conn.execute(
            f"INSERT INTO metrics ({_METRIC_COLUMNS}, question_version, state, seq)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                metric.id,
                metric.version,
                metric.question_id,
                metric.name,
                definition.text,
                definition.kind.value,
                definition.rubric,
                *definition.judge_parts(),
                definition.computation,
                question_version,
                state.value,
                seq,
            ),
        )

    def approval_state(self, element: GqmElement, element_id: str) -> ApprovalState:
        row = self._conn.execute(
            f"SELECT state FROM {_TABLES[element]} WHERE id = ? ORDER BY version DESC LIMIT 1",
            (element_id,),
        ).fetchone()
        if row is None:
            raise UnknownElementError(f"no {element} with id {element_id!r}")
        return ApprovalState(row["state"])

    def replace_approval_state(
        self, element: GqmElement, element_id: str, expected: ApprovalState, new: ApprovalState
    ) -> bool:
        # Every version of an element shares its approval state.
        with self._conn:
            changed = self._conn.execute(
                f"UPDATE {_TABLES[element]} SET state = ? WHERE id = ? AND state = ?",
                (new.value, element_id, expected.value),
            ).rowcount
        return changed > 0

    def list_organization_goals(self) -> list[Goal]:
        return self._goals_in_force("level = ?", _GoalLevel.ORGANIZATION.value)

    def list_project_goals_in_force(self, project: str) -> list[Goal]:
        return self._goals_in_force("level = ? AND project = ?", _GoalLevel.PROJECT.value, project)

    def list_question_texts(self, goal_id: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT text FROM questions q WHERE goal_id = ?"
            " AND version = (SELECT MAX(version) FROM questions WHERE id = q.id) ORDER BY seq",
            (goal_id,),
        ).fetchall()
        return [row["text"] for row in rows]

    def list_metric_names(self, question_id: str) -> list[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT name FROM metrics WHERE question_id = ? ORDER BY seq", (question_id,)
        ).fetchall()
        return [row["name"] for row in rows]

    def list_metrics_in_force(self, question_id: str) -> list[Metric]:
        question_version = self._latest_version(GqmElement.QUESTION, question_id)
        if not self._exists(
            "SELECT 1 FROM questions q JOIN goals g ON g.id = q.goal_id"
            " WHERE q.id = ? AND q.version = ? AND q.state = ? AND g.state = ? LIMIT 1",
            question_id,
            question_version,
            _APPROVED,
            _APPROVED,
        ):
            return []
        return list(self._metrics_of(question_id))

    def _goals_in_force(self, where: str, *params: object) -> list[Goal]:
        goal_rows = self._conn.execute(
            f"SELECT {_GOAL_COLUMNS} FROM goals g"
            f" WHERE {where} AND state = ?"
            " AND version = (SELECT MAX(version) FROM goals WHERE id = g.id)"
            " ORDER BY seq",
            (*params, _APPROVED),
        ).fetchall()
        return [_goal_from(row, questions=self._questions_of(row["id"])) for row in goal_rows]

    def _questions_of(self, goal_id: str) -> tuple[Question, ...]:
        rows = self._conn.execute(
            "SELECT id, version, text FROM questions q"
            " WHERE goal_id = ? AND state = ?"
            " AND version = (SELECT MAX(version) FROM questions WHERE id = q.id)"
            " ORDER BY seq",
            (goal_id, _APPROVED),
        ).fetchall()
        return tuple(
            Question(
                id=row["id"],
                version=row["version"],
                goal_id=goal_id,
                text=row["text"],
                metrics=self._metrics_of(row["id"]),
            )
            for row in rows
        )

    def _metrics_of(self, question_id: str) -> tuple[Metric, ...]:
        rows = self._conn.execute(
            f"SELECT {_METRIC_COLUMNS} FROM metrics m"
            " WHERE question_id = ? AND state = ?"
            " AND version = (SELECT MAX(version) FROM metrics WHERE id = m.id)"
            " ORDER BY seq",
            (question_id, _APPROVED),
        ).fetchall()
        return tuple(_metric_from(row) for row in rows)

    # Data Packages

    def get_goal(self, goal_id: str) -> Goal:
        version = self._latest_version(GqmElement.GOAL, goal_id)
        return self._goal(goal_id, version)

    def _goal(self, goal_id: str, version: int) -> Goal:
        row = self._conn.execute(
            f"SELECT {_GOAL_COLUMNS} FROM goals WHERE id = ? AND version = ?",
            (goal_id, version),
        ).fetchone()
        return _goal_from(row)

    def _question(self, question_id: str, version: int) -> Question:
        row = self._conn.execute(
            "SELECT id, version, goal_id, text FROM questions WHERE id = ? AND version = ?",
            (question_id, version),
        ).fetchone()
        return Question(
            id=row["id"], version=row["version"], goal_id=row["goal_id"], text=row["text"]
        )

    def _metric(self, metric_id: str, version: int) -> Metric:
        row = self._conn.execute(
            f"SELECT {_METRIC_COLUMNS} FROM metrics WHERE id = ? AND version = ?",
            (metric_id, version),
        ).fetchone()
        if row is None:
            raise UnknownElementError(f"no Metric with id {metric_id!r} at version {version}")
        return _metric_from(row)

    def goal_project(self, goal_id: str) -> str | None:
        row = self._conn.execute(
            "SELECT project FROM goals WHERE id = ? LIMIT 1", (goal_id,)
        ).fetchone()
        return None if row is None else row["project"]

    def add_task_start(
        self,
        task_id: str,
        *,
        characterization: Characterization,
        goals: Sequence[Goal],
        holdout: bool,
    ) -> bool:
        with self._conn:
            recorded = self._conn.execute(
                "INSERT INTO task_starts (task_id, schema_version, characterization_json, holdout)"
                " SELECT id, ?, ?, ? FROM task_boundaries WHERE id = ?"
                " AND NOT EXISTS (SELECT 1 FROM task_ends WHERE task_id = ?)"
                " ON CONFLICT (task_id) DO NOTHING",
                (
                    characterization.schema_version,
                    _attributes_to_json(characterization.attributes),
                    int(holdout),
                    task_id,
                    task_id,
                ),
            ).rowcount
            if recorded:
                self._conn.executemany(
                    "INSERT INTO task_goals (task_id, goal_id, goal_version, position)"
                    " VALUES (?, ?, ?, ?)",
                    [(task_id, goal.id, goal.version, i) for i, goal in enumerate(goals)],
                )
        return recorded > 0

    def has_task_start(self, task_id: str) -> bool:
        return self._exists("SELECT 1 FROM task_starts WHERE task_id = ?", task_id)

    def add_metric_value(
        self,
        task_id: str,
        *,
        metric_id: str,
        metric_version: int,
        value: float,
        judged_by_model: str | None,
    ) -> None:
        with self._conn:
            if not self.has_task_start(task_id):
                raise TaskStartNotRecordedError(f"Task {task_id!r} has no recorded start")
            if self._exists(
                "SELECT 1 FROM metric_values"
                " WHERE task_id = ? AND metric_id = ? AND metric_version = ?",
                task_id,
                metric_id,
                metric_version,
            ):
                raise DuplicateValueError(
                    f"Task {task_id!r} already has a value for Metric {metric_id!r}"
                    f" version {metric_version}"
                )
            self._conn.execute(
                "INSERT INTO metric_values"
                " (task_id, metric_id, metric_version, value, judged_by_model, seq)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    task_id,
                    metric_id,
                    metric_version,
                    value,
                    judged_by_model,
                    self._next_seq("metric_values"),
                ),
            )

    def has_metric_value(self, task_id: str, metric_id: str, metric_version: int) -> bool:
        return self._exists(
            "SELECT 1 FROM metric_values"
            " WHERE task_id = ? AND metric_id = ? AND metric_version = ?",
            task_id,
            metric_id,
            metric_version,
        )

    def list_data_package_records(self, task_id: str | None) -> list[DataPackageRecord]:
        rows = self._conn.execute(
            "SELECT v.task_id, v.metric_id, v.metric_version, v.value, v.judged_by_model,"
            " t.schema_version, t.characterization_json, t.holdout"
            " FROM metric_values v JOIN task_starts t ON t.task_id = v.task_id"
            " WHERE ? IS NULL OR v.task_id = ? ORDER BY v.seq",
            (task_id, task_id),
        ).fetchall()
        return [
            DataPackageRecord(
                task_id=row["task_id"],
                metric=self._metric(row["metric_id"], row["metric_version"]),
                value=row["value"],
                judged_by_model=row["judged_by_model"],
                characterization=_characterization_from(row),
                goals=self._goals_of_task(row["task_id"]),
                holdout=bool(row["holdout"]),
            )
            for row in rows
        ]

    # Task boundaries

    def open_task(
        self, project: str, *, work_item: str | None, predecessor_ids: Sequence[str]
    ) -> tuple[Task, bool]:
        task = Task(
            id=uuid.uuid4().hex,
            project=project,
            work_item=work_item,
            is_open=True,
            predecessor_ids=tuple(predecessor_ids),
        )
        try:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO task_boundaries (id, project, work_item, state, seq)"
                    " VALUES (?, ?, ?, 'open', ?)",
                    (task.id, project, work_item, self._next_seq("task_boundaries")),
                )
                self._conn.executemany(
                    "INSERT INTO task_predecessors (task_id, predecessor_id, position)"
                    " VALUES (?, ?, ?)",
                    [(task.id, pid, i) for i, pid in enumerate(task.predecessor_ids)],
                )
        except sqlite3.IntegrityError:
            # A concurrent session gave the work item its Task first: join it.
            if work_item is None or not (task := self.find_task_bound_to(project, work_item)):
                raise
            reopened = self.reopen_task(task.id)
            assert reopened is not None
            return reopened, False
        return task, True

    def reopen_task(self, task_id: str, *, bind_work_item: str | None = None) -> Task | None:
        try:
            with self._conn:
                self._conn.execute(
                    "UPDATE task_boundaries SET state = 'open',"
                    " work_item = coalesce(?, work_item) WHERE id = ?",
                    (bind_work_item, task_id),
                )
        except sqlite3.IntegrityError:
            # The work item already has a Task.
            return None
        return self.find_task(task_id)

    def end_task(self, task_id: str, *, ended_at: datetime) -> bool:
        with self._conn:
            changed = self._conn.execute(
                "UPDATE task_boundaries SET state = 'ended' WHERE id = ? AND state = 'open'",
                (task_id,),
            ).rowcount
            if changed:
                self._conn.execute(
                    "INSERT INTO task_ends (task_id, ended_at) VALUES (?, ?)"
                    " ON CONFLICT (task_id) DO UPDATE SET ended_at = excluded.ended_at",
                    (task_id, ended_at.isoformat()),
                )
                self._conn.execute(
                    "INSERT INTO analysis_queue (task_id, seq) VALUES (?, ?)"
                    " ON CONFLICT (task_id) DO UPDATE SET seq = excluded.seq",
                    (task_id, self._next_seq("analysis_queue")),
                )
        return changed > 0

    # The analysis queue

    def queued_for_analysis(self) -> list[QueuedAnalysis]:
        rows = self._conn.execute("SELECT task_id, seq FROM analysis_queue ORDER BY seq").fetchall()
        return [QueuedAnalysis(task_id=row["task_id"], ticket=row["seq"]) for row in rows]

    def remove_from_analysis_queue(self, queued: QueuedAnalysis) -> None:
        with self._conn:
            self._conn.execute(
                "DELETE FROM analysis_queue WHERE task_id = ? AND seq = ?",
                (queued.task_id, queued.ticket),
            )

    def selected_goals(self, task_id: str) -> list[Goal]:
        return list(self._goals_of_task(task_id))

    def add_analyst_run(self, run: AnalystRun) -> None:
        run_id = str(uuid.uuid4())
        with self._conn:
            self._conn.execute(
                "INSERT INTO analyst_runs (id, task_id, completed, ended_at, seq)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    run_id,
                    run.task_id,
                    int(run.completed),
                    run.ended_at.isoformat(),
                    self._next_seq("analyst_runs"),
                ),
            )
            self._conn.executemany(
                "INSERT INTO analyst_run_usage (run_id, position, provider, model, input_tokens,"
                " output_tokens, cost_usd) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        position,
                        usage.provider,
                        usage.model,
                        usage.input_tokens,
                        usage.output_tokens,
                        usage.cost_usd,
                    )
                    for position, usage in enumerate(run.usage)
                ],
            )

    def analyst_runs(self) -> list[AnalystRun]:
        runs = self._conn.execute(
            "SELECT id, task_id, completed, ended_at FROM analyst_runs ORDER BY seq"
        ).fetchall()
        return [
            AnalystRun(
                task_id=run["task_id"],
                completed=bool(run["completed"]),
                ended_at=datetime.fromisoformat(run["ended_at"]),
                usage=tuple(
                    ModelUsage(
                        provider=usage["provider"],
                        model=usage["model"],
                        input_tokens=usage["input_tokens"],
                        output_tokens=usage["output_tokens"],
                        cost_usd=usage["cost_usd"],
                    )
                    for usage in self._conn.execute(
                        "SELECT provider, model, input_tokens, output_tokens, cost_usd"
                        " FROM analyst_run_usage WHERE run_id = ? ORDER BY position",
                        (run["id"],),
                    )
                ),
            )
            for run in runs
        ]

    # Experience Factory step models

    def put_step_model(self, step: ExperienceFactoryStep, model: StepModel) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO step_models (step, provider, model, effort) VALUES (?, ?, ?, ?)"
                " ON CONFLICT (step) DO UPDATE SET provider = excluded.provider,"
                " model = excluded.model, effort = excluded.effort",
                (step.value, model.provider, model.model, model.effort),
            )

    def step_model(self, step: ExperienceFactoryStep) -> StepModel | None:
        row = self._conn.execute(
            "SELECT provider, model, effort FROM step_models WHERE step = ?", (step.value,)
        ).fetchone()
        if row is None:
            return None
        return StepModel(provider=row["provider"], model=row["model"], effort=row["effort"])

    # Downstream signals and Outcomes

    def add_downstream_signal(self, task_id: str, signal: DownstreamSignal) -> bool:
        with self._conn:
            added = self._conn.execute(
                "INSERT INTO downstream_signals (task_id, kind, reference, reported_at, seq)"
                " SELECT task_id, ?, ?, ?, ? FROM task_ends WHERE task_id = ?",
                (
                    signal.kind.value,
                    signal.reference,
                    signal.reported_at.isoformat(),
                    self._next_seq("downstream_signals"),
                    task_id,
                ),
            ).rowcount
            if added:
                self._conn.execute(
                    "INSERT INTO analysis_queue (task_id, seq) VALUES (?, ?)"
                    " ON CONFLICT (task_id) DO UPDATE SET seq = excluded.seq",
                    (task_id, self._next_seq("analysis_queue")),
                )
        return added > 0

    def downstream_signals(self, task_id: str) -> list[DownstreamSignal]:
        rows = self._conn.execute(
            "SELECT kind, reference, reported_at FROM downstream_signals WHERE task_id = ?"
            " ORDER BY seq",
            (task_id,),
        ).fetchall()
        return [
            DownstreamSignal(
                kind=DownstreamSignalKind(row["kind"]),
                reference=row["reference"],
                reported_at=datetime.fromisoformat(row["reported_at"]),
            )
            for row in rows
        ]

    def add_analysis_findings(
        self,
        task_id: str,
        *,
        recorded_at: datetime,
        assessments: Sequence[GoalAssessment] | None,
        signals_considered: int,
        lessons: Sequence[LessonLearnedProposal],
        gqm_proposals: Sequence[GqmProposal],
        contradictions: Sequence[LessonContradiction],
    ) -> None:
        with self._conn:
            if assessments is not None:
                self._insert_outcome_revision(task_id, recorded_at, assessments, signals_considered)
            for lesson in lessons:
                self._insert_lesson_proposal(lesson)
            for proposal in gqm_proposals:
                self._insert_gqm_proposal(proposal)
            for contradiction in contradictions:
                self._insert_lesson_contradiction(contradiction)

    def _insert_lesson_contradiction(self, contradiction: LessonContradiction) -> None:
        self._conn.execute(
            "INSERT INTO lesson_contradictions"
            " (task_id, lesson_id, reasoning, evidence, model, seq)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                contradiction.task_id,
                contradiction.lesson_id,
                contradiction.reasoning,
                json.dumps(list(contradiction.evidence)),
                contradiction.model,
                self._next_seq("lesson_contradictions"),
            ),
        )

    def lesson_contradictions(self, task_id: str) -> list[LessonContradiction]:
        rows = self._conn.execute(
            "SELECT task_id, lesson_id, reasoning, evidence, model FROM lesson_contradictions"
            " WHERE task_id = ? ORDER BY seq",
            (task_id,),
        )
        return [
            LessonContradiction(
                task_id=row["task_id"],
                lesson_id=row["lesson_id"],
                reasoning=row["reasoning"],
                evidence=tuple(json.loads(row["evidence"])),
                model=row["model"],
            )
            for row in rows
        ]

    def contradicted_lesson_ids(self) -> set[str]:
        rows = self._conn.execute("SELECT DISTINCT lesson_id FROM lesson_contradictions")
        return {row["lesson_id"] for row in rows}

    def _insert_gqm_proposal(self, proposal: GqmProposal) -> None:
        proposal_id = str(uuid.uuid4())
        if proposal.question is not None:
            self._insert_question(proposal.question, ApprovalState.PROPOSED)
        for metric in proposal.metrics:
            self._insert_metric(metric, ApprovalState.PROPOSED, self._next_seq("metrics"))
        self._conn.execute(
            "INSERT INTO gqm_proposals (id, task_id, question_id, rationale, evidence, model,"
            " proposed_at, seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                proposal_id,
                proposal.task_id,
                None if proposal.question is None else proposal.question.id,
                proposal.rationale,
                json.dumps(list(proposal.evidence), ensure_ascii=False),
                proposal.model,
                proposal.proposed_at.isoformat(),
                self._next_seq("gqm_proposals"),
            ),
        )
        self._conn.executemany(
            "INSERT INTO gqm_proposal_metrics (proposal_id, position, metric_id) VALUES (?, ?, ?)",
            [
                (proposal_id, position, metric.id)
                for position, metric in enumerate(proposal.metrics)
            ],
        )

    def gqm_proposals(self, task_id: str) -> list[GqmProposal]:
        rows = self._conn.execute(
            "SELECT id, task_id, question_id, rationale, evidence, model, proposed_at"
            " FROM gqm_proposals WHERE task_id = ? ORDER BY seq",
            (task_id,),
        ).fetchall()
        return [
            GqmProposal(
                task_id=row["task_id"],
                question=None
                if row["question_id"] is None
                else self._question(row["question_id"], 1),
                metrics=tuple(
                    self._metric(metric["metric_id"], 1)
                    for metric in self._conn.execute(
                        "SELECT metric_id FROM gqm_proposal_metrics"
                        " WHERE proposal_id = ? ORDER BY position",
                        (row["id"],),
                    )
                ),
                rationale=row["rationale"],
                evidence=tuple(json.loads(row["evidence"])),
                model=row["model"],
                proposed_at=datetime.fromisoformat(row["proposed_at"]),
            )
            for row in rows
        ]

    def _insert_lesson_proposal(self, lesson: LessonLearnedProposal) -> None:
        self._conn.execute(
            "INSERT INTO lesson_proposals (id, task_id, statement, package_type, evidence, model,"
            " proposed_at, seq) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                lesson.id,
                lesson.task_id,
                lesson.statement,
                lesson.package_type.value,
                json.dumps(list(lesson.evidence), ensure_ascii=False),
                lesson.model,
                lesson.proposed_at.isoformat(),
                self._next_seq("lesson_proposals"),
            ),
        )
        self._conn.executemany(
            "INSERT INTO lesson_proposal_goals (proposal_id, position, goal_id, goal_version)"
            " VALUES (?, ?, ?, ?)",
            [
                (lesson.id, position, goal.id, goal.version)
                for position, goal in enumerate(lesson.goals)
            ],
        )

    def lesson_learned_proposals(self, task_id: str) -> list[LessonLearnedProposal]:
        return self._lesson_proposals("p.task_id = ?", task_id)

    def lesson_proposals_awaiting_admission(self) -> list[LessonLearnedProposal]:
        return self._lesson_proposals("p.id NOT IN (SELECT proposal_id FROM lesson_admissions)")

    def admit_lesson_proposal(self, proposal_id: str, lesson: Package) -> None:
        with self._conn:
            if self._settle_lesson_proposal(proposal_id, lesson.id):
                self._insert_package(lesson)

    def decline_lesson_proposal(self, proposal_id: str) -> None:
        with self._conn:
            self._settle_lesson_proposal(proposal_id, None)

    def _settle_lesson_proposal(self, proposal_id: str, package_id: str | None) -> bool:
        """Record what the proposal was admitted as (None if declined), and say whether it still
        awaited admission. Call inside a transaction."""
        settled = self._conn.execute(
            "INSERT INTO lesson_admissions (proposal_id, package_id) VALUES (?, ?)"
            " ON CONFLICT (proposal_id) DO NOTHING",
            (proposal_id, package_id),
        ).rowcount
        return settled > 0

    def _lesson_proposals(self, where: str, *params: object) -> list[LessonLearnedProposal]:
        rows = self._conn.execute(
            "SELECT p.id, p.task_id, p.statement, p.package_type, p.evidence, p.model,"
            " p.proposed_at, t.schema_version, t.characterization_json"
            " FROM lesson_proposals p JOIN task_starts t ON t.task_id = p.task_id"
            f" WHERE {where} ORDER BY p.seq",
            params,
        ).fetchall()
        return [
            LessonLearnedProposal(
                id=row["id"],
                task_id=row["task_id"],
                statement=row["statement"],
                package_type=PackageType(row["package_type"]),
                goals=tuple(
                    self._goal(goal["goal_id"], goal["goal_version"])
                    for goal in self._conn.execute(
                        "SELECT goal_id, goal_version FROM lesson_proposal_goals"
                        " WHERE proposal_id = ? ORDER BY position",
                        (row["id"],),
                    )
                ),
                evidence=tuple(json.loads(row["evidence"])),
                characterization=_characterization_from(row),
                model=row["model"],
                proposed_at=datetime.fromisoformat(row["proposed_at"]),
            )
            for row in rows
        ]

    def put_recurrence_threshold(self, tasks: int) -> None:
        self._put_lesson_setting("recurrence_threshold", tasks)

    def recurrence_threshold(self) -> int | None:
        return self._lesson_setting("recurrence_threshold")

    def put_lesson_expiry_window(self, window: timedelta) -> None:
        self._put_lesson_setting("expiry_window_us", window // _MICROSECOND)

    def lesson_expiry_window(self) -> timedelta | None:
        window = self._lesson_setting("expiry_window_us")
        return None if window is None else window * _MICROSECOND

    def lessons_proposed_at(self) -> dict[str, datetime]:
        rows = self._conn.execute(
            "SELECT a.package_id, p.proposed_at FROM lesson_admissions a"
            " JOIN lesson_proposals p ON p.id = a.proposal_id WHERE a.package_id IS NOT NULL"
        )
        return {row["package_id"]: datetime.fromisoformat(row["proposed_at"]) for row in rows}

    def _put_lesson_setting(self, name: str, value: int) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO lesson_settings (name, value) VALUES (?, ?)"
                " ON CONFLICT (name) DO UPDATE SET value = excluded.value",
                (name, value),
            )

    def _lesson_setting(self, name: str) -> int | None:
        row = self._conn.execute(
            "SELECT value FROM lesson_settings WHERE name = ?", (name,)
        ).fetchone()
        return None if row is None else int(row["value"])

    def task_characterization(self, task_id: str) -> Characterization | None:
        row = self._conn.execute(
            "SELECT schema_version, characterization_json FROM task_starts WHERE task_id = ?",
            (task_id,),
        ).fetchone()
        if row is None:
            return None
        return _characterization_from(row)

    def _insert_outcome_revision(
        self,
        task_id: str,
        assessed_at: datetime,
        assessments: Sequence[GoalAssessment],
        signals_considered: int,
    ) -> None:
        revision = self._conn.execute(
            "SELECT coalesce(max(revision), 0) + 1 FROM outcome_revisions WHERE task_id = ?",
            (task_id,),
        ).fetchone()[0]
        self._conn.execute(
            "INSERT INTO outcome_revisions (task_id, revision, assessed_at,"
            " signals_considered) VALUES (?, ?, ?, ?)",
            (task_id, revision, assessed_at.isoformat(), signals_considered),
        )
        self._conn.executemany(
            "INSERT INTO outcome_assessments (task_id, revision, position, goal_id,"
            " goal_version, rating, reasoning, evidence, source, model)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    task_id,
                    revision,
                    position,
                    assessment.goal_id,
                    assessment.goal_version,
                    assessment.rating.value,
                    assessment.reasoning,
                    json.dumps(list(assessment.evidence), ensure_ascii=False),
                    assessment.source.value,
                    assessment.model,
                )
                for position, assessment in enumerate(assessments)
            ],
        )

    def outcome_revisions(self, task_id: str) -> list[Outcome]:
        signals = self.downstream_signals(task_id)
        revisions = self._conn.execute(
            "SELECT revision, assessed_at, signals_considered FROM outcome_revisions"
            " WHERE task_id = ? ORDER BY revision",
            (task_id,),
        ).fetchall()
        return [
            Outcome(
                task_id=task_id,
                revision=revision["revision"],
                assessed_at=datetime.fromisoformat(revision["assessed_at"]),
                assessments=tuple(
                    GoalAssessment(
                        goal_id=row["goal_id"],
                        goal_version=row["goal_version"],
                        rating=OutcomeRating(row["rating"]),
                        reasoning=row["reasoning"],
                        evidence=tuple(json.loads(row["evidence"])),
                        source=AssessmentSource(row["source"]),
                        model=row["model"],
                    )
                    for row in self._conn.execute(
                        "SELECT goal_id, goal_version, rating, reasoning, evidence, source, model"
                        " FROM outcome_assessments WHERE task_id = ? AND revision = ?"
                        " ORDER BY position",
                        (task_id, revision["revision"]),
                    )
                ),
                downstream_signals=tuple(signals[: revision["signals_considered"]]),
            )
            for revision in revisions
        ]

    # The claim/Trace cross-check

    def add_claim_cross_check(self, task_id: str, mismatches: Sequence[ClaimTraceMismatch]) -> None:
        with self._conn:
            self._conn.execute("INSERT INTO claim_cross_checks (task_id) VALUES (?)", (task_id,))
            self._conn.executemany(
                "INSERT INTO claim_trace_mismatches (task_id, position, claim_id, evidence_id,"
                " command, reasons, span, traced_exit_code) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        task_id,
                        position,
                        mismatch.claim_id,
                        mismatch.evidence_id,
                        mismatch.command,
                        json.dumps([reason.value for reason in mismatch.reasons]),
                        mismatch.span,
                        mismatch.traced_exit_code,
                    )
                    for position, mismatch in enumerate(mismatches)
                ],
            )

    def has_claim_cross_check(self, task_id: str) -> bool:
        return self._exists("SELECT 1 FROM claim_cross_checks WHERE task_id = ?", task_id)

    def claim_trace_mismatches(self, task_id: str) -> list[ClaimTraceMismatch]:
        rows = self._conn.execute(
            "SELECT claim_id, evidence_id, command, reasons, span, traced_exit_code"
            " FROM claim_trace_mismatches WHERE task_id = ? ORDER BY position",
            (task_id,),
        ).fetchall()
        return [
            ClaimTraceMismatch(
                claim_id=row["claim_id"],
                evidence_id=row["evidence_id"],
                command=row["command"],
                reasons=tuple(MismatchReason(reason) for reason in json.loads(row["reasons"])),
                span=row["span"],
                traced_exit_code=row["traced_exit_code"],
            )
            for row in rows
        ]

    def find_task(self, task_id: str) -> Task | None:
        row = self._conn.execute(
            f"SELECT {_TASK_COLUMNS} FROM task_boundaries WHERE id = ?", (task_id,)
        ).fetchone()
        return None if row is None else self._task_from(row)

    def find_task_bound_to(self, project: str, work_item: str) -> Task | None:
        row = self._conn.execute(
            f"SELECT {_TASK_COLUMNS} FROM task_boundaries WHERE project = ? AND work_item = ?",
            (project, work_item),
        ).fetchone()
        return None if row is None else self._task_from(row)

    def _task_from(self, row: sqlite3.Row) -> Task:
        predecessors = self._conn.execute(
            "SELECT predecessor_id FROM task_predecessors WHERE task_id = ? ORDER BY position",
            (row["id"],),
        ).fetchall()
        return Task(
            id=row["id"],
            project=row["project"],
            work_item=row["work_item"],
            is_open=row["state"] == "open",
            predecessor_ids=tuple(p["predecessor_id"] for p in predecessors),
        )

    def replace_harness_capabilities(
        self, adapter: str, capabilities: frozenset[HarnessCapability]
    ) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM harness_capabilities WHERE adapter = ?", (adapter,))
            self._conn.executemany(
                "INSERT INTO harness_capabilities (adapter, capability) VALUES (?, ?)",
                [(adapter, capability.value) for capability in sorted(capabilities)],
            )

    def harness_capabilities(self, adapter: str) -> frozenset[HarnessCapability]:
        rows = self._conn.execute(
            "SELECT capability FROM harness_capabilities WHERE adapter = ?", (adapter,)
        ).fetchall()
        return frozenset(HarnessCapability(row["capability"]) for row in rows)

    # Traces

    def add_trace_segment(self, task_id: str, segment: TraceSegment) -> bool:
        segment_id = uuid.uuid4().hex
        file = f"{task_id}/{segment_id}.json.gz"
        path = self._trace_dir / file
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write to a temporary name and rename, so the database never references a partial file.
        partial = path.with_name(path.name + ".partial")
        partial.write_bytes(gzip.compress(encode_segment(segment)))
        os.replace(partial, path)
        try:
            with self._conn:
                stored = self._conn.execute(
                    "INSERT INTO trace_segments (id, task_id, file, seq)"
                    " SELECT ?, id, ?, ? FROM task_boundaries WHERE id = ? AND state = 'open'",
                    (segment_id, file, self._next_seq("trace_segments"), task_id),
                ).rowcount
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        if not stored:
            path.unlink()
        return stored > 0

    def trace_segments(self, task_id: str) -> list[TraceSegment]:
        rows = self._conn.execute(
            "SELECT file FROM trace_segments WHERE task_id = ? ORDER BY seq", (task_id,)
        ).fetchall()
        return [
            decode_segment(gzip.decompress((self._trace_dir / row["file"]).read_bytes()))
            for row in rows
        ]

    def retained_trace_spans(self, task_id: str) -> RetainedSpans | None:
        reduced = self._conn.execute(
            "SELECT through FROM reduced_traces WHERE task_id = ?", (task_id,)
        ).fetchone()
        if reduced is None:
            return None
        rows = self._conn.execute(
            "SELECT number, event_json FROM retained_trace_spans WHERE task_id = ?", (task_id,)
        ).fetchall()
        return RetainedSpans(
            events={row["number"]: decode_event(json.loads(row["event_json"])) for row in rows},
            through=reduced["through"],
        )

    # Trace retention

    def put_trace_retention_window(self, project: str, window: timedelta) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO trace_retention_windows (project, window_us) VALUES (?, ?)"
                " ON CONFLICT (project) DO UPDATE SET window_us = excluded.window_us",
                (project, window // _MICROSECOND),
            )

    def trace_retention_windows(self) -> dict[str, timedelta]:
        rows = self._conn.execute("SELECT project, window_us FROM trace_retention_windows")
        return {row["project"]: row["window_us"] * _MICROSECOND for row in rows}

    def ended_tasks(self) -> list[TaskEnd]:
        rows = self._conn.execute(
            "SELECT t.id, t.project, e.ended_at FROM task_boundaries t"
            " JOIN task_ends e ON e.task_id = t.id WHERE t.state = 'ended' ORDER BY t.seq"
        ).fetchall()
        return [
            TaskEnd(
                task_id=row["id"],
                project=row["project"],
                ended_at=datetime.fromisoformat(row["ended_at"]),
            )
            for row in rows
        ]

    def reduce_trace(self, task_id: str, kept: Mapping[int, TraceEvent], *, through: int) -> None:
        files = [
            row["file"]
            for row in self._conn.execute(
                "SELECT file FROM trace_segments WHERE task_id = ?", (task_id,)
            )
        ]
        with self._conn:
            self._conn.execute(
                "INSERT INTO reduced_traces (task_id, through) VALUES (?, ?)"
                " ON CONFLICT (task_id) DO UPDATE SET through = excluded.through",
                (task_id, through),
            )
            retained = self._conn.execute(
                "SELECT number FROM retained_trace_spans WHERE task_id = ?", (task_id,)
            ).fetchall()
            self._conn.executemany(
                "DELETE FROM retained_trace_spans WHERE task_id = ? AND number = ?",
                [(task_id, row["number"]) for row in retained if row["number"] not in kept],
            )
            self._conn.executemany(
                "INSERT INTO retained_trace_spans (task_id, number, event_json) VALUES (?, ?, ?)"
                " ON CONFLICT DO NOTHING",
                [
                    (task_id, number, json.dumps(encode_event(event), ensure_ascii=False))
                    for number, event in kept.items()
                ],
            )
            self._conn.execute("DELETE FROM trace_segments WHERE task_id = ?", (task_id,))
        # Delete the files only once the database no longer references them.
        for file in files:
            (self._trace_dir / file).unlink(missing_ok=True)
        with contextlib.suppress(OSError):
            (self._trace_dir / task_id).rmdir()

    # Evidence Packs

    def put_evidence_pack(self, task_id: str, pack: EvidencePack) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO evidence_packs (task_id, pack_json) VALUES (?, ?)"
                " ON CONFLICT (task_id) DO UPDATE SET pack_json = excluded.pack_json",
                (task_id, encode_pack(pack)),
            )

    def evidence_pack(self, task_id: str) -> EvidencePack | None:
        row = self._conn.execute(
            "SELECT pack_json FROM evidence_packs WHERE task_id = ?", (task_id,)
        ).fetchone()
        return None if row is None else decode_pack(row["pack_json"])

    # Packages

    def add_package(self, package: Package) -> None:
        with self._write_from_latest():
            self._insert_package(package)

    def _insert_package(self, package: Package) -> None:
        """Store `package`. Call inside a transaction."""
        self._conn.execute(
            "INSERT INTO packages (id, type, title, summary, content, scope_project,"
            " scope_json, evidence_json, origin_project, origin_tasks_json, superseded_by, seq)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                package.id,
                package.type.value,
                package.title,
                package.summary,
                package.content,
                package.scope.project,
                json.dumps(
                    {name: sorted(values) for name, values in package.scope.attributes.items()}
                ),
                json.dumps(list(package.evidence)),
                package.provenance.project,
                json.dumps(list(package.provenance.task_ids)),
                package.superseded_by,
                self._next_seq("packages"),
            ),
        )
        self._conn.executemany(
            "INSERT INTO package_goals (package_id, goal_id, position) VALUES (?, ?, ?)",
            [(package.id, goal_id, i) for i, goal_id in enumerate(package.goal_ids)],
        )
        self._conn.executemany(
            "INSERT INTO package_history (package_id, position, state, reason) VALUES (?, ?, ?, ?)",
            [
                (package.id, i, change.state.value, change.reason)
                for i, change in enumerate(package.history)
            ],
        )
        if (baseline := package.baseline) is not None:
            self._conn.execute(
                "INSERT INTO package_baselines (package_id, metric_id, metric_version,"
                " sample_size, median, lower_quartile, upper_quartile, mean)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    package.id,
                    baseline.metric.id,
                    baseline.metric.version,
                    baseline.sample_size,
                    baseline.median,
                    baseline.lower_quartile,
                    baseline.upper_quartile,
                    baseline.mean,
                ),
            )

    def add_package_state(
        self, package_id: str, change: StateChange, superseded_by: str | None
    ) -> None:
        with self._write_from_latest():
            self._conn.execute(
                "INSERT INTO package_history (package_id, position, state, reason)"
                " SELECT ?, coalesce(max(position), -1) + 1, ?, ? FROM package_history"
                " WHERE package_id = ?",
                (package_id, change.state.value, change.reason, package_id),
            )
            self._conn.execute(
                "UPDATE packages SET superseded_by = ? WHERE id = ?", (superseded_by, package_id)
            )

    def find_package(self, package_id: str) -> Package | None:
        row = self._conn.execute("SELECT * FROM packages WHERE id = ?", (package_id,)).fetchone()
        return None if row is None else self._package_from(row)

    def list_packages(self, state: PackageState | None) -> list[Package]:
        rows = self._conn.execute("SELECT * FROM packages ORDER BY seq").fetchall()
        packages = [self._package_from(row) for row in rows]
        return [p for p in packages if state is None or p.state is state]

    def _package_from(self, row: sqlite3.Row) -> Package:
        goals = self._conn.execute(
            "SELECT goal_id FROM package_goals WHERE package_id = ? ORDER BY position",
            (row["id"],),
        ).fetchall()
        history = self._conn.execute(
            "SELECT state, reason FROM package_history WHERE package_id = ? ORDER BY position",
            (row["id"],),
        ).fetchall()
        scope: dict[str, list[str]] = json.loads(row["scope_json"])
        return Package(
            id=row["id"],
            type=PackageType(row["type"]),
            title=row["title"],
            summary=row["summary"],
            content=row["content"],
            scope=ApplicabilityScope(
                project=row["scope_project"],
                attributes={name: frozenset(values) for name, values in scope.items()},
            ),
            goal_ids=tuple(g["goal_id"] for g in goals),
            evidence=tuple(json.loads(row["evidence_json"])),
            provenance=Provenance(
                project=row["origin_project"],
                task_ids=tuple(json.loads(row["origin_tasks_json"])),
            ),
            history=tuple(StateChange(PackageState(h["state"]), h["reason"]) for h in history),
            superseded_by=row["superseded_by"],
            baseline=self._baseline_of(row["id"]),
        )

    def _baseline_of(self, package_id: str) -> Baseline | None:
        row = self._conn.execute(
            "SELECT * FROM package_baselines WHERE package_id = ?", (package_id,)
        ).fetchone()
        if row is None:
            return None
        return Baseline(
            metric=self._metric(row["metric_id"], row["metric_version"]),
            sample_size=row["sample_size"],
            median=row["median"],
            lower_quartile=row["lower_quartile"],
            upper_quartile=row["upper_quartile"],
            mean=row["mean"],
        )

    def _goals_of_task(self, task_id: str) -> tuple[Goal, ...]:
        rows = self._conn.execute(
            "SELECT goal_id, goal_version FROM task_goals WHERE task_id = ? ORDER BY position",
            (task_id,),
        ).fetchall()
        return tuple(self._goal(row["goal_id"], row["goal_version"]) for row in rows)


def _attributes_to_json(attributes: Mapping[str, AttributeValue]) -> str:
    # A set is stored as a sorted list, a single value as a string, so the shape survives.
    return json.dumps(
        {
            name: value if isinstance(value, str) else sorted(value)
            for name, value in attributes.items()
        }
    )


def _attributes_from_json(text: str) -> dict[str, AttributeValue]:
    raw: dict[str, str | list[str]] = json.loads(text)
    return {
        name: value if isinstance(value, str) else frozenset(value) for name, value in raw.items()
    }


def _characterization_from(row: sqlite3.Row) -> Characterization:
    return Characterization(
        schema_version=row["schema_version"],
        attributes=_attributes_from_json(row["characterization_json"]),
    )


def _goal_from(row: sqlite3.Row, questions: tuple[Question, ...] = ()) -> Goal:
    return Goal(
        id=row["id"],
        version=row["version"],
        statement=GoalStatement(
            purpose=row["purpose"],
            issue=row["issue"],
            object=row["object"],
            viewpoint=row["viewpoint"],
        ),
        questions=questions,
    )


def _metric_from(row: sqlite3.Row) -> Metric:
    judge = (
        None
        if row["judge_provider"] is None
        else Judge(
            provider=row["judge_provider"], model=row["judge_model"], effort=row["judge_effort"]
        )
    )
    return Metric(
        id=row["id"],
        version=row["version"],
        question_id=row["question_id"],
        name=row["name"],
        definition=MetricDefinition(
            text=row["definition"],
            kind=MetricKind(row["kind"]),
            rubric=row["rubric"],
            judge=judge,
            computation=row["computation"],
        ),
    )
