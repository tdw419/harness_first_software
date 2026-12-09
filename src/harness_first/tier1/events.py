"""Structured, auditable event log (Tier 1).

Every harness decision — attempt start, verdicts, capability denials,
activations, invocations — is appended here as a JSONL-serializable event
with a monotonic sequence number. This is the audit trail that makes
agent-driven state mutations inspectable and reversible.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator


@dataclass(frozen=True)
class Event:
    seq: int
    ts: float
    type: str
    payload: dict[str, Any]

    def to_json(self) -> str:
        return json.dumps(
            {"seq": self.seq, "ts": self.ts, "type": self.type, **self.payload},
            default=str,
        )


class EventLog:
    """In-memory event log with optional JSONL sink."""

    def __init__(self, path: str | Path | None = None):
        self._path = Path(path) if path else None
        self._events: list[Event] = []
        self._seq = 0
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)

    def emit(self, type: str, **payload: Any) -> Event:
        self._seq += 1
        event = Event(seq=self._seq, ts=time.time(), type=type, payload=payload)
        self._events.append(event)
        if self._path is not None:
            with self._path.open("a", encoding="utf-8") as f:
                f.write(event.to_json() + "\n")
        return event

    def events(self, type: str | None = None) -> list[Event]:
        if type is None:
            return list(self._events)
        return [e for e in self._events if e.type == type]

    def __len__(self) -> int:
        return len(self._events)

    def __iter__(self) -> Iterator[Event]:
        return iter(self._events)
