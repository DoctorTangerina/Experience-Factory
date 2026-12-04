"""The Step Model the Organization sets for an LLM step of the Experience Factory (ADR-0005)."""

import pytest

from experience_factory import IncompleteStepModelError, StepModel


@pytest.mark.parametrize("blank", ["provider", "model", "effort"])
def test_a_step_model_with_a_blank_part_is_refused(blank: str) -> None:
    parts = {"provider": "anthropic", "model": "claude-haiku-5-5", "effort": "low", blank: " "}

    with pytest.raises(IncompleteStepModelError):
        StepModel(**parts)
