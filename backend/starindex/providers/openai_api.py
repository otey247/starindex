"""OpenAI's paid API, with Responses generation for GPT-6 models."""

from __future__ import annotations

import json
from collections.abc import Iterator
from typing import Any

from .base import ErrorKind, GenerationRequest, ModelInfo, StreamEvent, Usage
from .http import iter_sse, join_url
from .openai_compat import DEFAULT_BASE_URLS, OpenAICompatProvider, _safe_name


class OpenAIAPIProvider(OpenAICompatProvider):
    def _resolve_base_url(self) -> str:
        return DEFAULT_BASE_URLS["openai"]

    def _capability_notes(self, local: bool) -> list[str]:
        return [
            "GPT-6 models use the Responses API with response storage disabled.",
            *super()._capability_notes(local),
        ]

    def list_models(self) -> list[ModelInfo]:
        models = super().list_models()
        models.sort(key=lambda model: model.id != "gpt-6-luna")
        return models

    def _refine_error(self, status: int, message: str, code: str | None, body: Any) -> tuple[ErrorKind, bool] | None:
        if code == "credit_balance_exhausted":
            return "usage_limit", False
        return super()._refine_error(status, message, code, body)

    def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
        model = request.model.lower()
        if not model.startswith(("gpt-6-", "gpt-6.")):
            yield from super().stream(request)
            return

        body: dict[str, Any] = {
            "model": request.model,
            "input": [message.model_dump() for message in request.messages],
            "stream": True,
            "store": False,
            # Keep the task's short output budget available for the answer or research JSON.
            "reasoning": {"effort": "none" if model.startswith("gpt-6-luna") else "low"},
        }
        if request.system:
            body["instructions"] = request.system
        if request.max_output_tokens is not None:
            body["max_output_tokens"] = request.max_output_tokens
        if request.json_schema is not None:
            body["text"] = {"format": {
                "type": "json_schema",
                "name": _safe_name(request.json_schema_name),
                "schema": request.json_schema,
                "strict": False,
            }}

        with self._open_stream(
            join_url(self.base_url, "responses"), json_body=body, timeout_s=request.timeout_s,
            headers={"Accept": "text/event-stream"},
        ) as response:
            request_id = response.headers.get("x-request-id")
            for message in iter_sse(response.iter_lines()):
                try:
                    event = json.loads(message.data)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                event_type = event.get("type") or message.event
                if event_type == "response.output_text.delta":
                    delta = event.get("delta")
                    if isinstance(delta, str) and delta:
                        yield StreamEvent(type="delta", text=delta)
                elif event_type in ("response.refusal.delta", "response.refusal.done"):
                    raise self._error("refused", "OpenAI declined to generate this response.", request_id=request_id)
                elif event_type == "response.completed":
                    usage = (event.get("response") or {}).get("usage")
                    yield StreamEvent(
                        type="completed", finish_reason="stop", usage=Usage(
                            input_tokens=usage.get("input_tokens"), output_tokens=usage.get("output_tokens"),
                        ) if isinstance(usage, dict) else None,
                    )
                    return
                elif event_type == "response.incomplete":
                    details = (event.get("response") or {}).get("incomplete_details") or {}
                    reason = str(details.get("reason") or "unknown")
                    if reason == "content_filter":
                        raise self._error("refused", "OpenAI's content filter blocked this response.",
                                          code=reason, request_id=request_id)
                    raise self._error("stream_incomplete", f"OpenAI ended the response early ({reason}).",
                                      code=reason, request_id=request_id)
                elif event_type in ("response.failed", "error"):
                    error = (event.get("response") or {}).get("error") or event.get("error") or event
                    failure = self._stream_error({"error": error})
                    failure.request_id = request_id
                    raise failure
        raise self._error("stream_incomplete", "OpenAI ended the stream without response.completed.",
                          request_id=request_id, retryable=True)
