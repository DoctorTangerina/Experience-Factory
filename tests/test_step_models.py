"""The Step Model the Organization sets for an LLM step of the Experience Factory (ADR-0005)."""

from pathlib import Path

import pytest

from experience_factory import (
    ExperienceBase,
    ExperienceFactoryStep,
    IncompleteStepModelError,
    StepModel,
    open_experience_base,
)

HAIKU = StepModel(provider="anthropic", model="claude-haiku-5-5", effort="low")
SONNET = StepModel(provider="anthropic", model="claude-sonnet-5-5", effort="medium")


@pytest.mark.parametrize("blank", ["provider", "model", "effort"])
def test_a_step_model_with_a_blank_part_is_refused(blank: str) -> None:
    parts = {"provider": "anthropic", "model": "claude-haiku-5-5", "effort": "low", blank: " "}

    with pytest.raises(IncompleteStepModelError):
        StepModel(**parts)


@pytest.mark.parametrize("step", list(ExperienceFactoryStep))
def test_a_step_has_no_model_until_one_is_set(
    experience_base: ExperienceBase, step: ExperienceFactoryStep
) -> None:
    assert experience_base.step_model(step) is None


def test_each_step_has_the_model_set_for_it(experience_base: ExperienceBase) -> None:
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, HAIKU)
    experience_base.set_step_model(ExperienceFactoryStep.LESSON_PROPOSAL, SONNET)

    assert experience_base.step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT) == HAIKU
    assert experience_base.step_model(ExperienceFactoryStep.LESSON_PROPOSAL) == SONNET
    assert experience_base.step_model(ExperienceFactoryStep.GQM_PROPOSAL) is None


def test_setting_a_steps_model_again_replaces_the_earlier_one(
    experience_base: ExperienceBase,
) -> None:
    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, HAIKU)

    experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, SONNET)

    assert experience_base.step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT) == SONNET


def test_a_steps_model_survives_reopening_the_experience_base(db_path: Path) -> None:
    with open_experience_base(db_path) as experience_base:
        experience_base.set_step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT, HAIKU)

    with open_experience_base(db_path) as reopened:
        assert reopened.step_model(ExperienceFactoryStep.OUTCOME_ASSESSMENT) == HAIKU
