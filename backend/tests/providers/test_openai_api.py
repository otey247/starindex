from __future__ import annotations

import httpx
import pytest

from starindex.providers.base import ProviderError
from starindex.providers.registry import build_provider

from .conftest import SCHEMA, Recorder, cfg, request, sse


def test_model_picker_prioritizes_luna_when_the_project_has_access():
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json={"data": [
        {"id": "gpt-5.4-mini"}, {"id": "gpt-6-luna"}, {"id": "text-embedding-3-small"}, {"id": "gpt-6.3-astra"},
    ]}))
    provider = build_provider(cfg("openai"), "test-key", transport=transport)
    try:
        models = provider.list_models()
        assert [model.id for model in models] == [
            "gpt-6-luna", "gpt-6.3-astra", "gpt-5.4-mini", "text-embedding-3-small",
        ]
        assert models[0].reasoning_efforts == ["none", "low", "medium", "high", "xhigh", "max"]
        assert models[1].reasoning_efforts == ["low", "medium", "high", "xhigh", "max"]
        assert not models[-1].reasoning_efforts
    finally:
        provider.close()


def test_luna_streams_structured_output_through_the_paid_api():
    recorder = Recorder(lambda req: httpx.Response(200, content=sse(
        {"type": "response.output_text.delta", "delta": '{"answer":'},
        {"type": "response.output_text.delta", "delta": '"42"}'},
        {"type": "response.completed", "response": {"usage": {"input_tokens": 40, "output_tokens": 9}}},
    )))
    provider = build_provider(cfg("openai"), "test-key", transport=recorder.transport)
    try:
        data, result = provider.generate_json(request("gpt-6-luna", schema=SCHEMA, max_output_tokens=700))
    finally:
        provider.close()

    assert recorder.paths() == ["/v1/responses"]
    assert recorder.requests[0].url.host == "api.openai.com"
    assert recorder.requests[0].headers["authorization"] == "Bearer test-key"
    assert recorder.json() == {
        "model": "gpt-6-luna",
        "input": [{"role": "user", "content": "Hello"}],
        "instructions": "Be brief.",
        "stream": True,
        "store": False,
        "reasoning": {"effort": "none"},
        "max_output_tokens": 700,
        "text": {"format": {"type": "json_schema", "name": "result", "schema": SCHEMA, "strict": False}},
    }
    assert data == {"answer": "42"}
    assert result.usage.input_tokens == 40 and result.usage.output_tokens == 9


def test_older_paid_model_keeps_chat_completions():
    recorder = Recorder(lambda req: httpx.Response(200, content=sse(
        {"choices": [{"delta": {"content": "Hi"}, "finish_reason": "stop"}]}, done=True,
    )))
    provider = build_provider(cfg("openai"), "test-key", transport=recorder.transport)
    try:
        assert provider.generate(request("gpt-5.4-mini")).text == "Hi"
    finally:
        provider.close()
    assert recorder.paths() == ["/v1/chat/completions"]


def test_luna_sends_uploaded_images_alongside_the_question():
    recorder = Recorder(lambda req: httpx.Response(200, content=sse(
        {"type": "response.output_text.delta", "delta": "A diagram."},
        {"type": "response.completed", "response": {}},
    )))
    provider = build_provider(cfg("openai"), "test-key", transport=recorder.transport)
    image = "data:image/png;base64,AA=="
    try:
        assert provider.generate(request("gpt-6-luna").model_copy(update={"images": [image]})).text == "A diagram."
    finally:
        provider.close()
    assert recorder.json()["input"] == [{"role": "user", "content": [
        {"type": "input_text", "text": "Hello"},
        {"type": "input_image", "image_url": image, "detail": "auto"},
    ]}]


@pytest.mark.parametrize(("model", "effort"), [
    ("gpt-6-luna", "low"), ("gpt-6.3-astra", "max"),
    ("gpt-5.6-terra", "xhigh"), ("gpt-5.4-mini-2026-03-17", "high"),
])
def test_selected_openai_reasoning_effort_uses_responses(model, effort):
    recorder = Recorder(lambda req: httpx.Response(200, content=sse(
        {"type": "response.output_text.delta", "delta": "Hi"},
        {"type": "response.completed", "response": {}},
    )))
    provider = build_provider(cfg("openai"), "test-key", transport=recorder.transport)
    try:
        assert provider.generate(request(model).model_copy(update={"reasoning_effort": effort})).text == "Hi"
    finally:
        provider.close()
    assert recorder.paths() == ["/v1/responses"]
    assert recorder.json()["reasoning"] == {"effort": effort}
    assert "temperature" not in recorder.json()


def test_unsupported_reasoning_effort_fails_before_sending():
    recorder = Recorder(lambda req: httpx.Response(500))
    provider = build_provider(cfg("openai"), "test-key", transport=recorder.transport)
    try:
        with pytest.raises(ProviderError, match="does not support") as raised:
            provider.generate(request("gpt-6.3-astra").model_copy(update={"reasoning_effort": "none"}))
    finally:
        provider.close()
    assert raised.value.kind == "unsupported"
    assert recorder.paths() == []


@pytest.mark.parametrize(("event", "kind"), [
    ({"type": "response.incomplete", "response": {"incomplete_details": {"reason": "max_output_tokens"}}}, "stream_incomplete"),
    ({"type": "response.refusal.delta", "delta": "Declined"}, "refused"),
    ({"type": "response.failed", "response": {"error": {"code": "server_error", "message": "Failed"}}}, "unavailable"),
    ("[DONE]", "stream_incomplete"),
])
def test_responses_errors_do_not_complete_the_report(event, kind):
    transport = httpx.MockTransport(lambda req: httpx.Response(
        200, headers={"x-request-id": "req-luna"}, content=sse(event),
    ))
    provider = build_provider(cfg("openai"), "test-key", transport=transport)
    try:
        with pytest.raises(ProviderError) as raised:
            provider.generate(request("gpt-6-luna"))
    finally:
        provider.close()
    assert raised.value.kind == kind
    assert raised.value.request_id == "req-luna"
