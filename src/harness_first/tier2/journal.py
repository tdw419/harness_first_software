"""Mutation journal (Tier 2) — the reversibility anchor.

Containment layer 4: every state mutation an agent drives through the
framework (staging, activation, revocation) is journaled as a declarative,
JSONL-serializable action record so any live change is auditable and
reversible — including across process restarts.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable


@dataclass
class JournalEntry:
    seq: int
    action: str
    detail: dict[str, Any]
    undo: Callable[[], None] | None = field(default=None, repr=False)
    ts: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "ts": self.ts,
            "action": self.action,
            "detail": self.detail,
        }


UndoHandler = Callable[[dict[str, Any]], None]


class Journal:
    """Append-only mutation journal with optional JSONL persistence and replay."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._path = Path(path) if path is not None else None
        self._entries: list[JournalEntry] = []
        self._undone: list[JournalEntry] = []
        self._seq: int = 0
        self._handlers: dict[str, UndoHandler] = {}
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            if self._path.exists():
                self._replay()

    def register_handler(self, action: str, handler: UndoHandler) -> None:
        """Register a declarative undo handler for a journaled action name."""
        self._handlers[action] = handler

    def record(
        self,
        action: str,
        detail: dict[str, Any] | None = None,
        undo: Callable[[], None] | None = None,
    ) -> JournalEntry:
        self._seq += 1
        entry = JournalEntry(
            seq=self._seq,
            action=action,
            detail=dict(detail or {}),
            undo=undo,
            ts=time.time(),
        )
        self._entries.append(entry)
        if self._path is not None:
            self._append({
                "event": "record",
                "seq": entry.seq,
                "ts": entry.ts,
                "action": entry.action,
                "detail": entry.detail,
            })
        return entry

    def undo_last(self) -> JournalEntry | None:
        if not self._entries:
            return None
        entry = self._entries.pop()
        if entry.undo is not None:
            entry.undo()
        else:
            handler = self._handlers.get(entry.action)
            if handler is not None:
                handler(entry.detail)
        self._undone.append(entry)
        if self._path is not None:
            self._append({
                "event": "undo",
                "seq": entry.seq,
                "ts": time.time(),
                "action": entry.action,
            })
        return entry

    def revert_to(self, seq: int) -> int:
        """Undo every entry with seq > target; returns count undone."""
        count = 0
        while self._entries and self._entries[-1].seq > seq:
            self.undo_last()
            count += 1
        return count

    def entries(self) -> list[JournalEntry]:
        return list(self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    # -- persistence ---------------------------------------------------------

    def _append(self, record: dict[str, Any]) -> None:
        assert self._path is not None
        with self._path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, default=str) + "\n")

    def _replay(self) -> None:
        assert self._path is not None
        for raw in self._path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line:
                continue
            rec = json.loads(line)
            ev = rec.get("event", "record")
            if ev == "record":
                seq = int(rec["seq"])
                entry = JournalEntry(
                    seq=seq,
                    action=str(rec["action"]),
                    detail=dict(rec.get("detail") or {}),
                    undo=None,
                    ts=float(rec.get("ts", 0.0)),
                )
                self._entries.append(entry)
                if seq > self._seq:
                    self._seq = seq
            elif ev == "undo":
                target_seq = int(rec["seq"])
                for idx in range(len(self._entries) - 1, -1, -1):
                    if self._entries[idx].seq == target_seq:
                        self._undone.append(self._entries.pop(idx))
                        break
