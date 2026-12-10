"""Escalation layer (Two-Tier Boundary) — bounded retry lock + tickets.

The Inner tier (generator + gates + human Apply) must never spin: a
generator that fails the same way three times in a row is a loop, not
progress. `RetryGuard` counts strikes per (repo, normalized symptom)
and locks; the locked attempt refuses BEFORE spending an LLM call and
points at `stage_ticket()`.

`stage_ticket()` emits a redacted, timestamped Markdown escalation
ticket under the configured tickets dir — the structured handoff from
the Inner tier to the Outer factory/human lane. Redaction reuses the
receipt scrubbers (home paths, Bearer tokens, URL credentials, key
prefixes) so a ticket is safe to leave on disk or hand upstream.
"""
from __future__ import annotations

import hashlib
import re
import time
from pathlib import Path
from typing import Sequence

from .receipt import scrub_text

LOOP_REFUSAL = "loop suspected — use stage_ticket"
DEFAULT_MAX_STRIKES = 3
_SLUG_RE = re.compile(r"[^A-Za-z0-9._-]+")
_SLUG_MAX = 48
_BODY_CAP = 8_000
STAMP_FMT = "%Y%m%dT%H%M%SZ"


def symptom_key(repo: str | Path, symptom: str) -> str:
    """Stable fault key: repo identity + whitespace/case-normalized
    symptom. Same bug restated by a different generator still collides;
    a distinct symptom never shares the lock."""
    base = str(Path(repo).resolve())
    norm = " ".join(str(symptom).split()).casefold()
    return hashlib.sha256(f"{base}\x00{norm}".encode("utf-8")).hexdigest()


class RetryGuard:
    """Bounded strike counter keyed by symptom_key. Locking is a refusal
    signal, not a punishment: `record_success`/`reset` clear it the
    moment the fault is actually fixed."""

    def __init__(self, max_strikes: int = DEFAULT_MAX_STRIKES):
        self.max_strikes = max(1, int(max_strikes))
        self._strikes: dict[str, int] = {}

    def strikes(self, key: str) -> int:
        return self._strikes.get(key, 0)

    def is_locked(self, key: str) -> bool:
        return self.strikes(key) >= self.max_strikes

    def record_failure(self, key: str) -> int:
        n = self.strikes(key) + 1
        self._strikes[key] = n
        return n

    def record_success(self, key: str) -> None:
        self._strikes.pop(key, None)

    def reset(self, key: str) -> None:
        self._strikes.pop(key, None)


def check_protected_paths(
    files: Sequence[str], protected_prefixes: Sequence[str]
) -> list[str]:
    """Repo-relative files that target an immutable/protected prefix.
    Empty list = clear to land. Prefixes are normalized to directory
    form; a file equals or lives under a prefix -> violation."""
    prefixes = []
    for p in protected_prefixes:
        p = str(p).strip().replace("\\", "/")
        if not p:
            continue
        prefixes.append(p if p.endswith("/") else p + "/")
    if not prefixes:
        return []
    out = []
    for f in files:
        nf = str(f).strip().replace("\\", "/").lstrip("./")
        if any(nf.startswith(p) or nf + "/" == p for p in prefixes):
            out.append(str(f))
    return sorted(out)


def _slugify(text: str) -> str:
    slug = _SLUG_RE.sub("-", text)[:_SLUG_MAX].strip("-.")
    return slug or "ticket"


def stage_ticket(
    tickets_dir: str | Path,
    *,
    symptom: str,
    failed_gate: str,
    proof_summary: str,
    files_changed: Sequence[str],
    reason: str,
) -> Path:
    """Write one redacted Markdown escalation ticket; return its path.

    The output path is strictly confined inside `tickets_dir`: the
    filename is `<utc-stamp>-<slugified-reason>.md` where the slug can
    never contain a separator, so a hostile `reason` cannot traverse.
    """
    root = Path(tickets_dir)
    root.mkdir(parents=True, exist_ok=True)
    resolved = root.resolve()
    stamp = time.strftime(STAMP_FMT, time.gmtime())
    target = resolved / f"{stamp}-{_slugify(reason)}.md"
    if target.parent != resolved:  # belt and braces — cannot happen post-slug
        raise ValueError("ticket path escaped tickets_dir")
    lines = [
        "# ESCALATION TICKET",
        "",
        f"- stamped: {stamp}",
        f"- reason: {scrub_text(reason)}",
        f"- failed gate: {scrub_text(str(failed_gate))}",
        f"- target files: {', '.join(scrub_text(str(f)) for f in files_changed) or '(none)'}",
        "",
        "## Symptom (redacted)",
        "",
        scrub_text(symptom)[:_BODY_CAP],
        "",
        "## Failure summary (redacted gate proof)",
        "",
        scrub_text(proof_summary)[:_BODY_CAP] or "(none)",
        "",
        "---",
        "Raised by the Inner tier retry lock — resolve or route to the Outer lane.",
    ]
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target
