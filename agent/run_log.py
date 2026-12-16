"""The run log: one JSON line per message, to check speed and cost later.

It records what happened, never what was in the photo or the chat: no images,
no message text, no keys. The chat id is stored as a short hash.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from agent.llm import ModelReply


@dataclass
class RunRecord:
    chat_id: int
    message: str  # "photo" or "text"
    model: str
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal | None = Decimal(0)  # becomes None as soon as one call's cost is unknown
    tools: list[str] = field(default_factory=list)
    result: str = ""
    error: str = ""

    def add_model_call(self, reply: ModelReply) -> None:
        self.model_calls += 1
        self.input_tokens += reply.input_tokens
        self.output_tokens += reply.output_tokens
        if self.cost is not None and reply.cost is not None:
            self.cost += reply.cost
        else:
            self.cost = None

    def write(self, path: Path, when: datetime, seconds: float) -> None:
        line = {
            "time": when.isoformat(timespec="seconds"),
            "chat": hashlib.sha256(str(self.chat_id).encode()).hexdigest()[:10],
            "message": self.message,
            "model": self.model,
            "model_calls": self.model_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": str(self.cost) if self.cost is not None else None,
            "tools": self.tools,
            "result": self.result,
            "seconds": round(seconds, 2),
        }
        if self.error:
            line["error"] = self.error
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(line, ensure_ascii=False) + "\n")
        except OSError:
            pass  # a full disk shouldn't stop the bot from answering
