"""The Packager: the Experience Factory role that maintains the Experience Base (#4, AS-001).

It is the only writer of the Experience Base (ADR-0001). A run is triggered periodically by a
scheduled timer (ADR-0004). For now a run only computes Relationship Packages; admission, promotion,
validation, scoping and retirement come in later tickets.
"""

from __future__ import annotations

from experience_factory.relationship_packages import RelationshipPackages


class Packager:
    """Runs the Packager over the Experience Base."""

    def __init__(self, relationship_packages: RelationshipPackages) -> None:
        self._relationship_packages = relationship_packages

    def run(self) -> None:
        """One periodic Packager run across all Tasks."""
        self._relationship_packages.compute()
