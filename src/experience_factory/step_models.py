"""Step Models: which model runs each LLM step of the Experience Factory (ADR-0005).

They are Organization-level settings a human makes, not chosen per harness. A step with no Step
Model is not run.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from experience_factory.gqm import is_blank

if TYPE_CHECKING:
    from experience_factory.storage import StepModelStore


class IncompleteStepModelError(ValueError):
    """A Step Model was given a blank provider, model or effort."""


class ExperienceFactoryStep(StrEnum):
    """An LLM step of the Experience Factory whose model the Organization configures (ADR-0005).
    Judged Metrics are not among them: each names its judge in its own definition."""

    OUTCOME_ASSESSMENT = "outcome_assessment"
    """The Analyst's assessment of a Task's Outcome per Goal."""

    LESSON_PROPOSAL = "lesson_proposal"
    """The Analyst's proposal of Lessons Learned for the Packager to admit."""

    GQM_PROPOSAL = "gqm_proposal"
    """The Analyst's proposal of Questions and Metrics for a human to approve. Its model is also the
    judge of the Judged Metrics it proposes (ADR-0013)."""

    LESSON_COMPARISON = "lesson_comparison"
    """The Packager's comparison of a Project's Lessons Learned, to find those that say the same."""

    LESSON_TRACE_CHECK = "lesson_trace_check"
    """The Analyst's check of a Task's Trace for what contradicts its Project's Lessons Learned."""


@dataclass(frozen=True)
class StepModel:
    """The model the Organization set for an Experience Factory step, and the effort it runs at."""

    provider: str
    model: str
    effort: str

    def __post_init__(self) -> None:
        for part in ("provider", "model", "effort"):
            if is_blank(getattr(self, part)):
                raise IncompleteStepModelError(f"a Step Model needs a non-blank {part}")


class StepModels:
    """Holds the Organization's Step Model for each Experience Factory step."""

    def __init__(self, store: StepModelStore) -> None:
        self._store = store

    def set_model(self, step: ExperienceFactoryStep, model: StepModel) -> None:
        self._store.put_step_model(step, model)

    def model(self, step: ExperienceFactoryStep) -> StepModel | None:
        return self._store.step_model(step)
