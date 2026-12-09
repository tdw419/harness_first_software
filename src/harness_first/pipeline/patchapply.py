"""Shared patch-application ladder (verifier worktree + pipeline landing).

Ladder, in order:
  1. git apply                     — strict, canonical diffs
  2. git apply --recount           — model miscounts hunk line numbers
  3. patch -p1 --fuzz=3            — model DROPS context lines (observed
     live with qwen2.5-coder: it omitted a blank context line, which no
     amount of recounting can repair; GNU patch's fuzz accepts it)

Every failure detail is key-safe: diffs contain no secrets by contract.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from .proposal import normalize_diff_headers

# reject files and .orig backups must never land in the repo (the apply
# path runs `git add -A`); send rejects to /dev/null and skip backups.
_PATCH_CMD = ["patch", "-p1", "--fuzz=3", "--no-backup-if-mismatch",
              "-r", "/dev/null"]


def apply_patch(workdir: str | Path, diff: str, check: bool = False) -> tuple[bool, str]:
    diff = normalize_diff_headers(diff)
    if check:
        attempts: list[tuple[list[str], str]] = [
            (["git", "apply", "--check"], "git apply --check"),
            (_PATCH_CMD[:5] + ["--dry-run"] + _PATCH_CMD[5:], "patch --dry-run"),
        ]
    else:
        attempts = [
            (["git", "apply"], "git apply"),
            (["git", "apply", "--recount"], "git apply --recount"),
            (_PATCH_CMD, "patch --fuzz=3"),
        ]
    last = ""
    for cmd, label in attempts:
        proc = subprocess.run(cmd, cwd=str(workdir), input=diff,
                              capture_output=True, text=True, timeout=60)
        if proc.returncode == 0:
            note = "" if label.startswith("git apply") else f" (via {label})"
            return True, f"applied{note}"
        last = f"{label}: {proc.stderr.strip()[:300]}"
    return False, last
