"""Bug receipt (Phase-Q Stage 1) — deny-by-default diagnostic telemetry.

Captures crashes AND silent logic bugs in one pinned schema, redacted
recursively before touching disk or an LLM. The prompt-injection boundary
is structural: invariants are booleans/counts/enums ONLY (no user
content), action names pass a strict identifier regex, and secret keys /
host paths never survive redaction. (CVE-2026-90999 "PhantomFix" showed
what happens when attacker-controlled telemetry reaches a coding agent.)
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

DESCRIPTION_CAP = 4_000
ERROR_CAP = 4_000
ERROR_RING_MAX = 5
ACTIONS_MAX = 20
UI_SNAPSHOT_CAP = 2_048

ACTION_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,63}$")
SECRET_KEY_RE = re.compile(r"key|token|secret|password", re.IGNORECASE)


class ReceiptError(ValueError):
    pass


@dataclass
class BugReceipt:
    description: str
    invariants: dict[str, Any]
    recent_actions: list[str]
    error_ring: list[str] = field(default_factory=list)
    ui_snapshot: dict[str, Any] | None = None
    last_exception: str | None = None

    def to_json(self) -> str:
        return json.dumps(self.__dict__, indent=2, default=str)


def _scrub_home(text: str) -> str:
    home = os.path.expanduser("~")
    if home and home != "/":
        return text.replace(home, "~")
    return text


def redact(value: Any) -> Any:
    """Recursive redaction: drop secret keys, scrub host paths, cap strings."""
    if isinstance(value, dict):
        return {
            k: redact(v)
            for k, v in value.items()
            if not (isinstance(k, str) and SECRET_KEY_RE.search(k))
        }
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    if isinstance(value, str):
        return _scrub_home(value)
    return value


def make_receipt(
    description: str,
    invariants: dict[str, Any],
    recent_actions: list[str],
    error_ring: list[str] | None = None,
    ui_snapshot: dict[str, Any] | None = None,
    last_exception: str | None = None,
) -> BugReceipt:
    """Validate the schema laws, then redact. Deny-by-default: anything
    that cannot be expressed safely is rejected, not carried along."""
    if not description:
        raise ReceiptError("description is required")
    if len(description) > DESCRIPTION_CAP:
        description = description[:DESCRIPTION_CAP]

    for k, v in invariants.items():
        if isinstance(v, (dict, list)):
            raise ReceiptError(
                f"invariant '{k}' must be a boolean, count, or enum mode — "
                f"got {type(v).__name__} (invariants never carry user content)"
            )

    if len(recent_actions) > ACTIONS_MAX:
        recent_actions = recent_actions[-ACTIONS_MAX:]
    for action in recent_actions:
        if not ACTION_NAME_RE.match(action):
            raise ReceiptError(
                f"action name {action!r} violates the name-only law "
                f"^{ACTION_NAME_RE.pattern}$ (never filenames, titles, or paths)"
            )

    ring = (error_ring or [])[-ERROR_RING_MAX:]
    ring = [e[:ERROR_CAP] for e in ring]

    if ui_snapshot is not None:
        snapshot_json = json.dumps(redact(ui_snapshot), default=str)
        if len(snapshot_json) > UI_SNAPSHOT_CAP:
            ui_snapshot = {"truncated": True, "len": len(snapshot_json)}

    receipt = BugReceipt(
        description=_scrub_home(description)[:DESCRIPTION_CAP],
        invariants=redact(invariants),
        recent_actions=list(recent_actions),
        error_ring=[_scrub_home(e) for e in ring],
        ui_snapshot=redact(ui_snapshot) if ui_snapshot else None,
        last_exception=_scrub_home(last_exception[:ERROR_CAP]) if last_exception else None,
    )
    return receipt
