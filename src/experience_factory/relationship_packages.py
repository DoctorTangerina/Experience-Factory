"""Relationship Packages: baselines computed from Data Packages, never written by an LLM (#4,
BS-006, ADR-0003).

Each one is the baseline of one Metric over the Tasks of one Project that share a task type and a
language, which its Applicability Scope names.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from statistics import fmean, quantiles
from typing import TYPE_CHECKING

from experience_factory.packages import (
    ApplicabilityScope,
    Baseline,
    ExperienceBasePackages,
    Package,
    PackageState,
    PackageType,
    Provenance,
)
from experience_factory.tasks import require_task

if TYPE_CHECKING:
    from experience_factory.data_packages import Characterization, DataPackageRecord, DataPackages
    from experience_factory.gqm import Metric
    from experience_factory.storage import PackageStore, TaskStore


_UNKNOWN = "unknown"


@dataclass(frozen=True)
class _Stratum:
    """The Tasks one baseline covers, and the Metric it measures."""

    metric_id: str
    project: str
    task_type: str
    language: str

    @property
    def scope(self) -> ApplicabilityScope:
        return ApplicabilityScope(
            project=self.project,
            attributes={
                "task_type": frozenset({self.task_type}),
                "languages": frozenset({self.language}),
            },
        )

    def is_covered_by(self, package: Package) -> bool:
        """Whether `package` is a baseline of the same Metric, at any version, for these Tasks."""
        return (
            package.baseline is not None
            and package.baseline.metric.id == self.metric_id
            and package.scope == self.scope
        )


class RelationshipPackages:
    """Computes the Relationship Packages in the Experience Base from the Data Packages."""

    def __init__(
        self,
        store: PackageStore,
        tasks: TaskStore,
        packages: ExperienceBasePackages,
        data_packages: DataPackages,
    ) -> None:
        self._store = store
        self._tasks = tasks
        self._packages = packages
        self._data_packages = data_packages

    def compute(self) -> None:
        """Compute every Relationship Package from the Data Packages recorded so far. One whose
        numbers changed is superseded by a new one; the others stay as they are."""
        strata: defaultdict[_Stratum, list[DataPackageRecord]] = defaultdict(list)
        for record in self._data_packages.records():
            if record.judged_by_other_model:
                # Another model is another measuring instrument, so its values are not comparable.
                continue
            for stratum in self._strata(record):
                strata[stratum].append(record)
        current = [
            package
            for package in self._packages.packages(None)
            if package.state is not PackageState.SUPERSEDED
        ]
        for stratum, records in strata.items():
            self._write(
                stratum,
                _of_latest_version(records),
                [package for package in current if stratum.is_covered_by(package)],
            )

    def _strata(self, record: DataPackageRecord) -> Iterator[_Stratum]:
        """The strata the record's Task counts toward: one per language of its Project, and none if
        its task type or languages are not known."""
        project = require_task(self._tasks, record.task_id).project
        for task_type in _known_values(record.characterization, "task_type"):
            for language in _known_values(record.characterization, "languages"):
                yield _Stratum(record.metric.id, project, task_type, language)

    def _write(
        self,
        stratum: _Stratum,
        records: Sequence[DataPackageRecord],
        current: Sequence[Package],
    ) -> None:
        """Leave the baseline of `records`, all of one Metric version, as the only one for
        `stratum`, superseding the other Packages in `current`, the ones that cover it so far."""
        baseline = _baseline(records[0].metric, [record.value for record in records])
        package = next((p for p in current if p.baseline == baseline), None)
        if package is None:
            package = self._add(stratum, records, baseline)
        for earlier in current:
            if earlier.id != package.id:
                self._packages.change_state(
                    earlier.id,
                    PackageState.SUPERSEDED,
                    reason="recomputed from newer Data Packages",
                    superseded_by=package.id,
                )

    def _add(
        self, stratum: _Stratum, records: Sequence[DataPackageRecord], baseline: Baseline
    ) -> Package:
        metric = baseline.metric
        tasks = "1 Task" if len(records) == 1 else f"{len(records)} Tasks"
        summary = (
            f"Over {tasks}: median {baseline.median:.6g}, quartiles {baseline.lower_quartile:.6g}"
            f" and {baseline.upper_quartile:.6g}, mean {baseline.mean:.6g}."
        )
        return self._packages.add(
            type=PackageType.RELATIONSHIP,
            state=PackageState.VALIDATED,
            title=(
                f'Baseline of "{metric.name}" for {stratum.task_type} Tasks in {stratum.language}'
            ),
            summary=summary,
            content=summary,
            scope=stratum.scope,
            goal_ids=[self._store.goal_of_question(metric.question_id)],
            evidence=[],
            provenance=Provenance(
                project=stratum.project, task_ids=tuple(record.task_id for record in records)
            ),
            reason=f"computed from {tasks}",
            baseline=baseline,
        )


def _of_latest_version(records: Sequence[DataPackageRecord]) -> list[DataPackageRecord]:
    """The records of the latest Metric version that has any. A redefined Metric is a new Metric, so
    versions are never combined."""
    latest = max(record.metric.version for record in records)
    return [record for record in records if record.metric.version == latest]


def _known_values(characterization: Characterization, attribute: str) -> list[str]:
    """The values `characterization` holds for `attribute`, whether single or a set, without
    `unknown`, which is also what an attribute it does not hold reads as
    (docs/characterization-schema.md)."""
    value = characterization.attributes.get(attribute, _UNKNOWN)
    values = frozenset({value}) if isinstance(value, str) else value
    return sorted(values - {_UNKNOWN})


def _baseline(metric: Metric, values: Sequence[float]) -> Baseline:
    lower_quartile, median, upper_quartile = quantiles(values, n=4, method="inclusive")
    return Baseline(
        metric=metric,
        sample_size=len(values),
        median=median,
        lower_quartile=lower_quartile,
        upper_quartile=upper_quartile,
        mean=fmean(values),
    )
