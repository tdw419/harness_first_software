"""SQLite FTS5 failure & rule memory — the feedback layer (Phase 4).

`rejected.jsonl` is write-only training data; this store is the
queryable half: gate rejections and human discards land in a local
FTS5 database so a future Diagnose for a similar symptom surfaces the
lesson automatically (progressive disclosure — no weight retraining,
no third-party embeddings; stdlib `sqlite3` only).

  ~/.config/harness_first/memory.db   (override: HFS_MEMORY_PATH,
                                       disable: HFS_MEMORY=0)

The file is chmod 0600: lessons embed redacted-but-sensitive gate
proofs. Every text field passes `receipt.scrub_text()` before insert,
and every lookup is best-effort — memory errors must never break
judging, so `record`/`search` swallow everything and callers may too.
"""
from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Sequence

from .receipt import scrub_text

DISABLE_ENV = "HFS_MEMORY"
PATH_ENV = "HFS_MEMORY_PATH"
LESSON_CAP = 4_000  # must match controller.FEEDBACK_CAP
MAX_TOKENS = 16

_TOKEN_RE = re.compile(r"\w+")

_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS lessons USING fts5(
    ts, repo_name, suspect_modules, failed_gate, symptom, lesson, source
);
"""


def enabled(env: dict[str, str] | None = None) -> bool:
    e = env if env is not None else os.environ
    return e.get(DISABLE_ENV, "").strip().lower() not in {"0", "off", "false"}


def db_path(env: dict[str, str] | None = None) -> Path:
    e = env if env is not None else os.environ
    return (Path(e[PATH_ENV]) if e.get(PATH_ENV)
            else Path.home() / ".config" / "harness_first" / "memory.db")


def _fts_safe(query: str) -> str:
    """Tokenize a query down to bare words, quoted, OR-joined. FTS5
    MATCH syntax (NEAR, *, quotes, parentheses, colons) is operator
    language — arbitrary punctuation in a bug symptom must never
    reach it, else sqlite3.OperationalError kills the lookup."""
    tokens = _TOKEN_RE.findall(query)[:MAX_TOKENS]
    return " OR ".join(f'"{t}"' for t in tokens)


class RuleMemoryStore:
    """Best-effort FTS5 store of prior failures and human rules."""

    def __init__(self, env: dict[str, str] | None = None) -> None:
        self.disabled = not enabled(env)
        self.path = db_path(env)
        self._db: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection:
        if self._db is not None:
            return self._db
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        db = sqlite3.connect(self.path)
        if new:
            os.chmod(self.path, 0o600)
        db.execute(_SCHEMA)
        db.commit()
        self._db = db
        return db

    def record(self, repo_name: str = "",
               suspect_modules: Sequence[str] = (),
               failed_gate: str = "", symptom: str = "",
               lesson: str = "", source: str = "gate") -> bool:
        """Scrub and store one lesson. Returns True on success; any
        error is swallowed (capture must never break judging)."""
        if self.disabled:
            return False
        try:
            stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
            db = self._connect()
            db.execute(
                "INSERT INTO lessons VALUES (?,?,?,?,?,?,?)",
                (stamp,
                 scrub_text(repo_name),
                 scrub_text(", ".join(suspect_modules)),
                 scrub_text(failed_gate),
                 scrub_text(symptom)[:LESSON_CAP],
                 scrub_text(lesson)[:LESSON_CAP],
                 scrub_text(source)))
            db.commit()
            return True
        except Exception:  # noqa: BLE001 — best-effort by contract
            return False

    def count(self) -> int:
        """Total lessons stored. 0 when disabled or before the db
        exists — counting must never create the database."""
        if self.disabled or not self.path.exists():
            return 0
        try:
            db = self._connect()
            row = db.execute("SELECT count(*) FROM lessons").fetchone()
            return int(row[0]) if row else 0
        except Exception:  # noqa: BLE001 — best-effort by contract
            return 0

    def search(self, query: str, limit: int = 3) -> list[dict]:
        """Top-K lessons ranked by FTS5 bm25. Empty on disable, empty
        query, or any error — lookups must never break a diagnose."""
        if self.disabled or not query.strip():
            return []
        match = _fts_safe(query)
        if not match:
            return []
        try:
            db = self._connect()
            rows = db.execute(
                "SELECT ts, repo_name, suspect_modules, failed_gate,"
                " symptom, lesson, source FROM lessons"
                " WHERE lessons MATCH ? ORDER BY rank LIMIT ?",
                (match, int(limit))).fetchall()
        except Exception:  # noqa: BLE001 — best-effort by contract
            return []
        keys = ("ts", "repo_name", "suspect_modules", "failed_gate",
                "symptom", "lesson", "source")
        return [dict(zip(keys, row)) for row in rows]
