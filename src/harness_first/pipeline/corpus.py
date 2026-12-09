"""JSONL corpus capture — every gate-judged proposal becomes training data.

Generator–Gate produces, for free, exactly the (context, output, verdict)
triples needed to later distill a local model (SFT from accepted runs,
DPO pairs from accepted/rejected). This module persists them:

  ~/.config/harness_first/corpus.jsonl     — gate-PASSED proposals
  ~/.config/harness_first/rejected.jsonl   — gate-FAILED proposals

Override the accepted-file location with HFS_CORPUS_PATH; disable
capture entirely with HFS_CORPUS=0. Files are chmod 0600: records embed
the scoped prompt (repo source code), so they must stay private even
though receipts themselves are redacted. Append-only — events like
`applied` are new records referencing the proposal timestamp.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

CORPUS_ENV = "HFS_CORPUS_PATH"
DISABLE_ENV = "HFS_CORPUS"


def enabled(env: dict[str, str] | None = None) -> bool:
    e = env if env is not None else os.environ
    return e.get(DISABLE_ENV, "").strip().lower() not in {"0", "off", "false"}


def corpus_paths(env: dict[str, str] | None = None) -> tuple[Path, Path]:
    """(accepted, rejected) file paths for the corpus."""
    e = env if env is not None else os.environ
    accepted = Path(e[CORPUS_ENV]) if e.get(CORPUS_ENV) else (
        Path.home() / ".config" / "harness_first" / "corpus.jsonl")
    return accepted, accepted.with_name("rejected.jsonl")


def append_record(record: dict, accepted: bool,
                  env: dict[str, str] | None = None) -> tuple[Path, str]:
    """Append one record; returns (path, timestamp). Raises OSError to the
    caller (the controller swallows it — capture must never break judging)."""
    if not enabled(env):
        raise OSError("corpus capture disabled")
    accepted_path, rejected_path = corpus_paths(env)
    path = accepted_path if accepted else rejected_path
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    full = {"timestamp": stamp, **record}
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(full, ensure_ascii=False) + "\n")
    if new:
        os.chmod(path, 0o600)
    return path, stamp


def mark_applied(ref: str, env: dict[str, str] | None = None) -> None:
    """Record that the proposal with corpus timestamp `ref` was applied
    (the human gate said yes). Append-only event."""
    try:
        append_record({"event": "applied", "ref": ref}, accepted=True,
                      env=env)
    except OSError:
        pass
