"""The Anthropic foundation-model adapter, on the official `anthropic` SDK (ADR-0005).

Each call is one Messages API request: the instructions as the system prompt, the input as the user
turn, the output schema as a JSON Schema output format, and the effort set explicitly. The model the
response names is the model that actually produced the answer.

Its one optional capability is a client-side refusal fallback: when configured, a request the model
declines is made again with the fallback model, and the answer names that model, so a value it
produced is flagged as coming from a model other than its judge. Batch execution is not built yet.

The SDK is imported, and the client created, only when the first call is made: opening the core, as
every Harness Adapter hook does, needs neither the SDK's import time nor credentials.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Literal, cast

from experience_factory.foundation_model import (
    FoundationModelCapability,
    IncompleteModelOutputError,
    InvalidModelOutputError,
    ModelRefusalError,
    ModelRequest,
    ModelResponse,
    TokenUsage,
    is_same_model,
)
from experience_factory.gqm import Judge

if TYPE_CHECKING:
    import anthropic
    from anthropic.types import Message

    from experience_factory.traces import JsonValue

PROVIDER = "anthropic"

DEFAULT_JUDGE = Judge(provider=PROVIDER, model="claude-haiku-5-5", effort="medium")
"""The judge the Claude Code integration ships for Judged Metrics (ADR-0005): Haiku 5.5, for
high-volume judging, with its effort set explicitly rather than left to the API's default."""

type _Effort = Literal["low", "medium", "high", "xhigh", "max"]

# US dollars per million tokens (input, output), from Anthropic's published first-party prices.
# Claude Haiku 5.5 charges more for prompts over 100K tokens.
_PRICES: dict[str, tuple[float, float]] = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
}
_LONG_PROMPT_PRICES: dict[str, tuple[int, tuple[float, float]]] = {
    "claude-haiku-5-5": (100_000, (0.50, 2.50)),
}

# Enough room for the model's thinking and a judged value, while staying a non-streaming request.
_MAX_TOKENS = 16_000


class AnthropicFoundationModel:
    """Calls Anthropic models through the official SDK.

    `client` defaults to one that resolves credentials from the environment. `refusal_fallback`,
    if given, is the model that answers a request the requested model declines.
    """

    provider = PROVIDER

    def __init__(
        self, client: anthropic.Anthropic | None = None, *, refusal_fallback: str | None = None
    ) -> None:
        self._client = client
        self._refusal_fallback = refusal_fallback

    @property
    def capabilities(self) -> frozenset[FoundationModelCapability]:
        if self._refusal_fallback is None:
            return frozenset()
        return frozenset({FoundationModelCapability.REFUSAL_FALLBACK})

    def complete(self, request: ModelRequest) -> ModelResponse:
        message = self._create(request, request.model)
        usage = _usage(message)
        if message.stop_reason == "refusal" and self._refusal_fallback is not None:
            message = self._create(request, self._refusal_fallback)
            fallback_usage = _usage(message)
            usage = TokenUsage(
                input_tokens=usage.input_tokens + fallback_usage.input_tokens,
                output_tokens=usage.output_tokens + fallback_usage.output_tokens,
            )
        if message.stop_reason == "refusal":
            raise ModelRefusalError(f"{message.model} declined the request")
        if message.stop_reason == "max_tokens":
            raise IncompleteModelOutputError(f"{message.model} stopped at its output token limit")
        return ModelResponse(output=_output(message), model=message.model, usage=usage)

    def cost_usd(self, model: str, usage: TokenUsage) -> float | None:
        priced = next((known for known in _PRICES if is_same_model(known, model)), None)
        if priced is None:
            return None
        input_price, output_price = _PRICES[priced]
        if priced in _LONG_PROMPT_PRICES:
            threshold, long_prices = _LONG_PROMPT_PRICES[priced]
            if usage.input_tokens > threshold:
                input_price, output_price = long_prices
        return (usage.input_tokens * input_price + usage.output_tokens * output_price) / 1_000_000

    def _create(self, request: ModelRequest, model: str) -> Message:
        return self._get_client().messages.create(
            model=model,
            max_tokens=_MAX_TOKENS,
            system=request.instructions,
            messages=[{"role": "user", "content": request.input}],
            output_config={
                "effort": cast("_Effort", request.effort),
                "format": {"type": "json_schema", "schema": dict(request.output_schema)},
            },
        )

    def _get_client(self) -> anthropic.Anthropic:
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic()
        return self._client


def _usage(message: Message) -> TokenUsage:
    return TokenUsage(
        input_tokens=message.usage.input_tokens, output_tokens=message.usage.output_tokens
    )


def _output(message: Message) -> dict[str, JsonValue]:
    text = next((block.text for block in message.content if block.type == "text"), None)
    if text is None:
        raise InvalidModelOutputError(f"{message.model} answered with no text")
    try:
        output: object = json.loads(text)
    except json.JSONDecodeError as error:
        raise InvalidModelOutputError(f"{message.model} answered with invalid JSON") from error
    if not isinstance(output, dict):
        raise InvalidModelOutputError(f"{message.model} answered with JSON that is not an object")
    return cast("dict[str, JsonValue]", output)
