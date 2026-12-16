"""Stand-ins for the model, shared by the tests. Nothing here talks to OpenRouter."""

import io
import json
from decimal import Decimal

from PIL import Image

from agent.llm import ModelReply, ToolCall


class ScriptError(BaseException):
    """Not an Exception, so the agent's own error handling can't hide it."""


class ScriptedModel:
    """Stands in for the model: returns the scripted replies in order, and remembers what it saw."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.seen = []

    def __call__(self, settings, messages, tools=None, model=None):
        self.seen.append(list(messages))
        if not self.replies:
            raise ScriptError("the model was called more often than the test expected")
        return self.replies.pop(0)


def calls(*tool_calls):
    """A model reply that calls tools: calls(("check_receipt", fields), ...)."""
    made = [
        ToolCall(id=f"call_{n}", name=name, arguments=args, raw_arguments=json.dumps(args))
        for n, (name, args) in enumerate(tool_calls)
    ]
    message = {
        "role": "assistant",
        "tool_calls": [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.raw_arguments}}
            for c in made
        ],
    }
    return ModelReply(None, made, 1000, 50, Decimal("0.0004"), 0.1, message)


def says(text):
    """A model reply in words, without tool calls."""
    return ModelReply(text, [], 1000, 20, Decimal("0.0003"), 0.1, {"role": "assistant", "content": text})


def photo():
    """A small white JPEG: enough for the agent's image checks."""
    buffer = io.BytesIO()
    Image.new("RGB", (300, 500), "white").save(buffer, format="JPEG")
    return buffer.getvalue()
