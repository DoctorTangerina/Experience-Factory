"""Test harness: every core test drives the core public API, opened on a fresh database.

The Experience Base is the one the core opens, plus the test-only way to arrange Packages in it
(see `tests/support.py`). Its only foundation model is the deterministic fake (`fake_model`).

Ending a Task on an Experience Base from `open_experience_base` starts a detached Analyst worker
process. Only tests marked `detached_worker` let it start; in every other test the queued Task
waits for `run_analyst`, so no stray processes outlive the test's temporary database.
"""

from collections.abc import Iterator
from pathlib import Path

import pytest

from experience_factory import Goal, core
from experience_factory.analysis_worker import StartAnalyst
from tests.support import (
    ArrangeableExperienceBase,
    FakeFoundationModel,
    FakeHarnessAdapter,
    define_goal,
    open_arrangeable_experience_base,
)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    return tmp_path / "experience.db"


@pytest.fixture
def fake_model() -> FakeFoundationModel:
    return FakeFoundationModel()


@pytest.fixture
def experience_base(
    db_path: Path, fake_model: FakeFoundationModel
) -> Iterator[ArrangeableExperienceBase]:
    with open_arrangeable_experience_base(db_path, foundation_models=[fake_model]) as opened:
        yield opened


@pytest.fixture
def adapter(experience_base: ArrangeableExperienceBase) -> FakeHarnessAdapter:
    return FakeHarnessAdapter(experience_base)


@pytest.fixture
def goal(experience_base: ArrangeableExperienceBase) -> Goal:
    return define_goal(experience_base)


@pytest.fixture(autouse=True)
def _no_detached_analyst_worker(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    if request.node.get_closest_marker("detached_worker") is None:
        monkeypatch.setattr(core, "detached_analyst_worker", _no_worker)


def _no_worker(db_path: Path) -> StartAnalyst:
    """Stands in for the detached worker: the ended Task stays queued for `run_analyst`."""

    def start(task_id: str) -> None:
        pass

    return start
