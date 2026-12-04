"""The Packager: the Experience Factory role that maintains the Experience Base (#4, AS-001).

It is the only writer of the Experience Base (ADR-0001). A run is triggered periodically by a
scheduled timer (ADR-0004). For now it admits the Lessons Learned the Analyst proposed and computes
Relationship Packages; promotion, validation, scoping and retirement come in later tickets. The
Advisor also requests an on-demand run when a Task with Predecessor Tasks starts.
"""

from __future__ import annotations

from experience_factory.lesson_admission import LessonAdmission
from experience_factory.relationship_packages import RelationshipPackages


class Packager:
    """Runs the Packager over the Experience Base."""

    def __init__(
        self, lesson_admission: LessonAdmission, relationship_packages: RelationshipPackages
    ) -> None:
        self._lesson_admission = lesson_admission
        self._relationship_packages = relationship_packages

    def run(self) -> None:
        """One periodic Packager run across all Tasks."""
        self._lesson_admission.admit_all()
        self._relationship_packages.compute()

    def admit_predecessor_lessons(self, task_id: str) -> None:
        """An on-demand run for the starting Task with id `task_id`: it only admits the Lessons
        Learned proposed for that Task's Predecessor Tasks."""
        self._lesson_admission.admit_predecessors_of(task_id)
