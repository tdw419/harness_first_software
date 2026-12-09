"""Mutation journal (Tier 2) — the reversibility anchor.

Containment layer 4: every state mutation an agent drives through the
framework (activation, revocation, staged writes) is journaled with an
undo callable, so any live change is auditable and reversible.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class JournalEntry:
    seq: int
    action: str
    detail: dict[str, Any]
    undo: Callable[[], None]


class Journal:
    def __init__(self) -> None:
        self._entries: list[JournalEntry] = []
        self._undone: list[JournalEntry] = []

    def record(self, action: str, detail: dict[str, Any] | None = None,
               undo: Callable[[], None] | None = None) -> JournalEntry:
        entry = JournalEntry(
            seq=len(self._entries) + len(self._undone) + 1,
            action=action,
            detail=detail or {},
            undo=undo or (lambda: None),
        )
        self._entries.append(entry)
        return entry

    def undo_last(self) -> JournalEntry | None:
        if not self._entries:
            return None
        entry = self._entries.pop()
        entry.undo()
        self._undone.append(entry)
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
