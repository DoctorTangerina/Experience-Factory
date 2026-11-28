"""Starting the Analyst in a detached worker process when a Task ends (ADR-0004).

The core has no daemon. Ending a Task queues it in the database, then starts a worker process that
outlives the Harness Adapter's hook: `experience-factory analyst run --task <id>`. If the worker
cannot start, or dies, the Task stays queued and the scheduled run analyses it.
"""

from __future__ import annotations

import contextlib
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

type StartAnalyst = Callable[[str], None]
"""Starts the Analyst for the Task with the given id, without waiting for it."""


def detached_analyst_worker(db_path: Path) -> StartAnalyst:
    """Start the Analyst for a Task in a detached process on the Experience Base at `db_path`."""

    def start(task_id: str) -> None:
        command = [sys.executable, "-m", "experience_factory.cli", "--db", str(db_path)]
        # If the worker cannot start, the Task is still queued: the scheduled run analyses it.
        with contextlib.suppress(OSError):
            subprocess.Popen(
                [*command, "analyst", "run", "--task", task_id],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
            )

    return start
