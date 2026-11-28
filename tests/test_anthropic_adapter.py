"""The Anthropic foundation-model adapter (ADR-0005), driven at its outer seam: the Messages API
requests it sends and the responses it gets, served by a mock HTTP transport, so no test reaches
Anthropic. The one observable an Anthropic call has is the request on the wire."""

import json
from typing import Any

import anthropic
import httpx2
import pytest

from experience_factory import (
    FoundationModelCapability,
    IncompleteModelOutputError,
    InvalidModelOutputError,
    ModelRefusalError,
    ModelRequest,
    TokenUsage,
)
from experience_factory.anthropic_adapter import DEFAULT_JUDGE, AnthropicFoundationModel

SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {"value": {"type": "number"}},
    "required": ["value"],
    "additionalProperties": False,
}


def _request(model: str = "claude-haiku-5-5", effort: str = "medium") -> ModelRequest:
    return ModelRequest(
        model=model,
        effort=effort,
        instructions="Score the plan from 1 to 5.",
        input='{"trace": []}',
        output_schema=SCHEMA,
    )


def _message(
    *,
    model: str,
    text: str | None = '{"value": 4}',
    stop_reason: str = "end_turn",
    input_tokens: int = 1_200,
    output_tokens: int = 80,
) -> dict[str, Any]:
    content: list[dict[str, Any]] = [{"type": "thinking", "thinking": "", "signature": "sig"}]
    if text is not None:
        content.append({"type": "text", "text": text})
    return {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": content,
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }


class FakeMessagesApi:
    """Serves the Messages API: answers each request with the next of `responses` and keeps the
    request bodies it received."""

    def __init__(self, *responses: dict[str, Any]) -> None:
        self._responses = list(responses)
        self.requests: list[dict[str, Any]] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(json.loads(request.content))
        return httpx2.Response(200, json=self._responses.pop(0))

    def adapter(self, *, refusal_fallback: str | None = None) -> AnthropicFoundationModel:
        client = anthropic.Anthropic(
            api_key="test-key",
            base_url="http://anthropic.test",
            max_retries=0,
            http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(self.handle)),
        )
        return AnthropicFoundationModel(client, refusal_fallback=refusal_fallback)


def test_the_claude_code_default_judge_is_haiku_5_5_with_an_explicit_effort() -> None:
    assert DEFAULT_JUDGE.provider == "anthropic"
    assert DEFAULT_JUDGE.model == "claude-haiku-5-5"
    assert DEFAULT_JUDGE.effort


def test_a_call_with_the_default_judge_asks_haiku_5_5_at_its_effort_for_the_schema() -> None:
    api = FakeMessagesApi(_message(model="claude-haiku-5-5"))

    api.adapter().complete(_request(DEFAULT_JUDGE.model, DEFAULT_JUDGE.effort))

    [sent] = api.requests
    assert sent["model"] == "claude-haiku-5-5"
    assert sent["output_config"] == {
        "effort": DEFAULT_JUDGE.effort,
        "format": {"type": "json_schema", "schema": SCHEMA},
    }
    assert sent["system"] == "Score the plan from 1 to 5."
    assert sent["messages"] == [{"role": "user", "content": '{"trace": []}'}]


def test_a_response_gives_the_answer_the_model_that_produced_it_and_its_token_usage() -> None:
    api = FakeMessagesApi(_message(model="claude-haiku-5-5-20261001"))

    response = api.adapter().complete(_request())

    assert response.output == {"value": 4}
    assert response.model == "claude-haiku-5-5-20261001"
    assert response.usage == TokenUsage(input_tokens=1_200, output_tokens=80)


def test_a_refusal_without_a_fallback_is_an_error() -> None:
    api = FakeMessagesApi(_message(model="claude-haiku-5-5", text=None, stop_reason="refusal"))
    adapter = api.adapter()

    with pytest.raises(ModelRefusalError):
        adapter.complete(_request())
    assert adapter.capabilities == frozenset()


def test_a_refusal_with_a_fallback_is_answered_by_the_fallback_model() -> None:
    api = FakeMessagesApi(
        _message(model="claude-haiku-5-5", text=None, stop_reason="refusal", output_tokens=0),
        _message(model="claude-sonnet-5-5", input_tokens=1_000, output_tokens=60),
    )
    adapter = api.adapter(refusal_fallback="claude-sonnet-5-5")

    response = adapter.complete(_request())

    assert [sent["model"] for sent in api.requests] == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert response.model == "claude-sonnet-5-5"
    assert response.usage == TokenUsage(input_tokens=2_200, output_tokens=60)
    assert adapter.capabilities == frozenset({FoundationModelCapability.REFUSAL_FALLBACK})


def test_an_answer_cut_off_at_the_token_limit_is_an_error() -> None:
    api = FakeMessagesApi(
        _message(model="claude-haiku-5-5", text='{"val', stop_reason="max_tokens")
    )

    with pytest.raises(IncompleteModelOutputError):
        api.adapter().complete(_request())


def test_an_answer_that_is_not_a_json_object_is_invalid() -> None:
    api = FakeMessagesApi(_message(model="claude-haiku-5-5", text="[4]"))

    with pytest.raises(InvalidModelOutputError):
        api.adapter().complete(_request())


@pytest.mark.parametrize(
    ("model", "usage", "cost"),
    [
        ("claude-haiku-5-5", TokenUsage(50_000, 1_000_000), 0.505),
        ("claude-haiku-5-5-20261001", TokenUsage(10_000, 1_000), 0.0015),
        ("claude-haiku-5-5", TokenUsage(200_000, 1_000), 0.1025),
        ("claude-opus-5-5", TokenUsage(10_000, 1_000), 0.06),
    ],
)
def test_usage_is_priced_at_anthropics_published_rates(
    model: str, usage: TokenUsage, cost: float
) -> None:
    assert AnthropicFoundationModel().cost_usd(model, usage) == pytest.approx(cost)


def test_usage_on_a_model_without_a_known_price_is_unpriced() -> None:
    assert AnthropicFoundationModel().cost_usd("claude-future-9", TokenUsage(10, 10)) is None


def test_creating_the_adapter_needs_no_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)

    adapter = AnthropicFoundationModel()

    assert adapter.provider == "anthropic"
