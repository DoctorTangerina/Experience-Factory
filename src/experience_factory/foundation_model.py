"""The foundation-model boundary: the core's own provider-neutral interface to LLMs (ADR-0005).

Every LLM step of the Experience Factory is one bounded, structured call through this boundary:
given instructions, input and an output schema, it returns an object validated against that schema,
plus the model that actually produced it and the tokens it used. There is one adapter per provider
(`anthropic_adapter` is the first); tests put a deterministic fake here instead.

Provider-specific features, such as refusal fallbacks, are optional capabilities an adapter
declares. A refusal fallback means a value can come from a model other than the one requested, so
callers compare the model used with the one they asked for (`is_same_model`).
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Protocol, cast

if TYPE_CHECKING:
    from experience_factory.traces import JsonValue


class FoundationModelError(Exception):
    """A call through the foundation-model boundary did not produce a usable answer."""


class UnknownProviderError(FoundationModelError, LookupError):
    """A call names a provider that no foundation-model adapter is configured for."""


class InvalidModelOutputError(FoundationModelError, ValueError):
    """The model's answer does not match the output schema the call asked for."""


class ModelRefusalError(FoundationModelError):
    """The model declined the request, and no refusal fallback answered it instead."""


class IncompleteModelOutputError(FoundationModelError):
    """The model stopped before finishing its answer, such as at its output token limit."""


class FoundationModelCapability(StrEnum):
    """Optional, provider-specific features a foundation-model adapter may support."""

    REFUSAL_FALLBACK = "refusal_fallback"
    """Answers a declined request with another model, which the response then names."""


@dataclass(frozen=True)
class ModelRequest:
    """One structured call: which model, at which effort, given what instructions and input, and the
    JSON Schema its answer must match. Effort is always explicit, never a provider default."""

    model: str
    effort: str
    instructions: str
    input: str
    output_schema: Mapping[str, JsonValue]


class ChosenModel(Protocol):
    """The model a call goes to: a Judged Metric's judge, or an Experience Factory step's model."""

    @property
    def provider(self) -> str: ...

    @property
    def model(self) -> str: ...

    @property
    def effort(self) -> str: ...


@dataclass(frozen=True)
class ModelPrompt:
    """What one structured call asks, whichever model it goes to: instructions, the JSON document
    they are about, and the JSON Schema the answer must match."""

    instructions: str
    document: Mapping[str, JsonValue]
    output_schema: Mapping[str, JsonValue]


@dataclass(frozen=True)
class TokenUsage:
    """The tokens one call used."""

    input_tokens: int
    output_tokens: int


@dataclass(frozen=True)
class ModelResponse:
    """A call's answer, the model that actually produced it, and the tokens it used."""

    output: dict[str, JsonValue]
    model: str
    usage: TokenUsage


class FoundationModel(Protocol):
    """The adapter for one provider. `complete` returns the provider's answer as it came; the
    boundary validates it against the request's output schema."""

    @property
    def provider(self) -> str:
        """The provider's name, as Judges and model settings name it (such as "anthropic")."""
        ...

    @property
    def capabilities(self) -> frozenset[FoundationModelCapability]:
        """The optional capabilities this adapter supports."""
        ...

    def complete(self, request: ModelRequest) -> ModelResponse: ...

    def cost_usd(self, model: str, usage: TokenUsage) -> float | None:
        """What `usage` on `model` costs in US dollars, or None if the adapter cannot price it."""
        ...


@dataclass(frozen=True)
class Spend:
    """What one call used: the provider and model that served it, its tokens, and their cost in
    US dollars (None if the adapter cannot price them)."""

    provider: str
    model: str
    usage: TokenUsage
    cost_usd: float | None


@dataclass(frozen=True)
class Completion:
    """A validated answer from the boundary, with what producing it used."""

    output: dict[str, JsonValue]
    spend: Spend

    @property
    def model(self) -> str:
        """The model that actually produced the answer."""
        return self.spend.model


class FoundationModels:
    """The boundary: routes each call to its provider's adapter and validates the answer."""

    def __init__(self, adapters: Iterable[FoundationModel]) -> None:
        self._adapters = {adapter.provider: adapter for adapter in adapters}

    def complete(
        self, chosen: ChosenModel, prompt: ModelPrompt, *, on_spend: Callable[[Spend], None]
    ) -> Completion:
        """Put `prompt` to the `chosen` model, through its provider's adapter, and return its answer
        once it matches the prompt's output schema. `on_spend` learns what the call used as soon as
        it returns, so an answer that fails validation is still accounted for."""
        provider = chosen.provider
        adapter = self._adapters.get(provider)
        if adapter is None:
            raise UnknownProviderError(f"no foundation-model adapter for provider {provider!r}")
        response = adapter.complete(
            ModelRequest(
                model=chosen.model,
                effort=chosen.effort,
                instructions=prompt.instructions,
                input=json.dumps(prompt.document, ensure_ascii=False),
                output_schema=prompt.output_schema,
            )
        )
        spend = Spend(
            provider=provider,
            model=response.model,
            usage=response.usage,
            cost_usd=adapter.cost_usd(response.model, response.usage),
        )
        on_spend(spend)
        _validate(response.output, prompt.output_schema)
        return Completion(output=response.output, spend=spend)


def _validate(output: dict[str, JsonValue], schema: Mapping[str, JsonValue]) -> None:
    # Imported here so that opening the core, as every hook does, does not pay for it.
    from jsonschema import Draft202012Validator, ValidationError, validate

    try:
        validate(output, cast("Mapping[str, Any]", schema), cls=Draft202012Validator)
    except ValidationError as error:
        raise InvalidModelOutputError(
            f"the model's answer does not match its schema: {error.message}"
        ) from error


def is_same_model(requested: str, used: str) -> bool:
    """Whether `used` is the model `requested` names: the same id, or a dated snapshot of it (such
    as "claude-haiku-5-5-20261001" or "claude-haiku-5-5@20261001" for "claude-haiku-5-5")."""
    return re.fullmatch(re.escape(requested) + r"(?:[-@]\d{8})?", used) is not None
