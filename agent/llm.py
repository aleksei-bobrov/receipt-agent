"""The model wrapper: the only code that talks to the model's API.

It sends a conversation (text, an image and the tools the model may call)
to any OpenAI-compatible API, OpenRouter by default, and returns what came
back: the reply text, the tool calls, the tokens used, the cost and the time
taken. Switching provider means changing MODEL_BASE_URL and MODEL_API_KEY
in .env, not the code.
"""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from openai import OpenAI

from config import Settings

REQUEST_TIMEOUT_SECONDS = 60


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] | None  # None when the model sent arguments that aren't valid JSON
    raw_arguments: str


@dataclass(frozen=True)
class ModelReply:
    text: str | None
    tool_calls: list[ToolCall]
    input_tokens: int
    output_tokens: int
    cost: Decimal | None  # in US dollars, when the API reports it (OpenRouter always does)
    seconds: float
    message: dict[str, Any]  # the reply as a chat message, to add to the conversation


def image_part(jpeg: bytes) -> dict[str, Any]:
    """A message part that carries a JPEG image."""
    encoded = base64.b64encode(jpeg).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{encoded}"}}


def call_model(
    settings: Settings,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    model: str | None = None,
) -> ModelReply:
    """Send the conversation to the model and return its reply.

    API errors (a wrong key, an unknown model, no connection) are raised as
    the openai library's exceptions, for the caller to handle.
    """
    client = OpenAI(
        base_url=settings.model_base_url,
        api_key=settings.model_api_key,
        timeout=REQUEST_TIMEOUT_SECONDS,
    )
    request: dict[str, Any] = {"model": model or settings.model_name, "messages": messages}
    if tools:
        request["tools"] = tools

    started = time.monotonic()
    response = client.chat.completions.create(**request)
    seconds = time.monotonic() - started

    if not response.choices:
        raise RuntimeError("the model sent back no answer")
    message = response.choices[0].message
    tool_calls = [
        ToolCall(
            id=call.id,
            name=call.function.name,
            arguments=_parse_arguments(call.function.arguments),
            raw_arguments=call.function.arguments or "",
        )
        for call in (message.tool_calls or [])
        if getattr(call, "function", None) is not None
    ]
    usage = response.usage
    return ModelReply(
        text=message.content,
        tool_calls=tool_calls,
        input_tokens=usage.prompt_tokens if usage else 0,
        output_tokens=usage.completion_tokens if usage else 0,
        cost=_cost(usage),
        seconds=seconds,
        message=message.model_dump(exclude_none=True),
    )


def _parse_arguments(raw: str | None) -> dict[str, Any] | None:
    """Tool arguments arrive as JSON text. Return them as a dict, or None if they're broken."""
    try:
        value = json.loads(raw or "{}")
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) else None


def _cost(usage: Any) -> Decimal | None:
    """The request's cost in US dollars. OpenRouter adds it to every response's usage."""
    if usage is None:
        return None
    value = getattr(usage, "cost", None)
    if value is None and getattr(usage, "model_extra", None):
        value = usage.model_extra.get("cost")
    return Decimal(str(value)) if value is not None else None
