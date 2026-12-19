"""OpenAI's paid API with Responses generation for current reasoning models."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

from .base import ErrorKind, GenerationRequest, ModelInfo, ReasoningEffort, StreamEvent, Usage
from .http import iter_sse, join_url
from .openai_compat import DEFAULT_BASE_URLS, OpenAICompatProvider, _safe_name


# The Models API lists access, while the model reference documents supported efforts.
# https://developers.openai.com/api/docs/models
_STANDARD: tuple[ReasoningEffort, ...] = ("low", "medium", "high")
_EXTENDED: tuple[ReasoningEffort, ...] = (*_STANDARD, "xhigh")
_MAX: tuple[ReasoningEffort, ...] = (*_EXTENDED, "max")
_ALL: tuple[ReasoningEffort, ...] = ("none", *_MAX)
_PRO: tuple[ReasoningEffort, ...] = ("medium", "high", "xhigh")
_EFFORTS: dict[str, tuple[ReasoningEffort, ...]] = {
    "gpt-6-luna": _ALL, "gpt-6-sol": _ALL, "gpt-6-astra": _MAX,
    "gpt-6.1-terra": _ALL, "gpt-6.1-sol": _MAX,
    "gpt-6.2-sol": _MAX, "gpt-6.2-astra": _MAX, "gpt-6.3-astra": _MAX,
    "gpt-5.6": _ALL, "gpt-5.6-luna": _ALL, "gpt-5.6-terra": _ALL, "gpt-5.6-sol": _ALL,
    "gpt-5.5": ("none", *_EXTENDED), "gpt-5.5-pro": _PRO,
    "gpt-5.4": ("none", *_EXTENDED), "gpt-5.4-mini": ("none", *_EXTENDED),
    "gpt-5.4-nano": ("none", *_EXTENDED), "gpt-5.4-pro": _PRO,
    "gpt-5.3-codex": _EXTENDED,
    "gpt-5.2": ("none", *_EXTENDED), "gpt-5.2-pro": _PRO,
    "gpt-5.1": ("none", *_STANDARD),
    "gpt-5": ("minimal", *_STANDARD), "gpt-5-mini": ("minimal", *_STANDARD),
    "gpt-5-nano": ("minimal", *_STANDARD),
}
_SNAPSHOT = re.compile(r"-\d{4}-\d{2}-\d{2}$")
_RESPONSES_ONLY = {"gpt-5.5-pro", "gpt-5.4-pro", "gpt-5.3-codex", "gpt-5.2-pro"}
_FEATURED = {model: i for i, model in enumerate(("gpt-6-luna", "gpt-6.3-astra", "gpt-6.2-sol", "gpt-6.1-terra"))}


def _family(model: str) -> str:
    return _SNAPSHOT.sub("", model.lower()).removesuffix("-healthcare")


class OpenAIAPIProvider(OpenAICompatProvider):
    def _resolve_base_url(self) -> str:
        return DEFAULT_BASE_URLS["openai"]

    def _capability_notes(self, local: bool) -> list[str]:
        return [
            "Current reasoning models use the Responses API with response storage disabled.",
            *super()._capability_notes(local),
        ]

    def list_models(self) -> list[ModelInfo]:
        models = super().list_models()
        for model in models:
            model.reasoning_efforts = list(_EFFORTS.get(_family(model.id), ()))
        models.sort(key=lambda model: _FEATURED.get(model.id, len(_FEATURED)))
        return models

    def _refine_error(self, status: int, message: str, code: str | None, body: Any) -> tuple[ErrorKind, bool] | None:
        if code == "credit_balance_exhausted":
            return "usage_limit", False
        return super()._refine_error(status, message, code, body)

    def stream(self, request: GenerationRequest) -> Iterator[StreamEvent]:
        family = _family(request.model)
        effort = request.reasoning_effort
        allowed = _EFFORTS.get(family, ())
        if effort is not None and effort not in allowed:
            options = f" Choose {', '.join(allowed)}." if allowed else ""
            raise self._error("unsupported", f"{request.model} does not support the selected reasoning effort.{options}")
        current = family.startswith(("gpt-6-", "gpt-6.", "gpt-5.6"))
        if not (current or effort is not None or family in _RESPONSES_ONLY):
            yield from super().stream(request)
            return
        if effort is None and current:
            # Preserve the short-answer defaults for callers without an explicit preference.
            effort = "none" if family == "gpt-6-luna" else "low"

        messages: list[dict[str, Any]] = [message.model_dump() for message in request.messages]
        if request.images:
            messages[-1]["content"] = [
                {"type": "input_text", "text": messages[-1]["content"]},
                *({"type": "input_image", "image_url": url, "detail": "auto"} for url in request.images),
            ]
        body: dict[str, Any] = {
            "model": request.model,
            "input": messages,
            "stream": True,
            "store": False,
        }
        if effort is not None:
            body["reasoning"] = {"effort": effort}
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
