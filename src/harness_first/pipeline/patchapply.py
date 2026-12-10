"""Shared patch-application ladder (verifier worktree + pipeline landing).

Two patch formats:
  * unified diff — ladder, in order:
    1. git apply                     — strict, canonical diffs
    2. git apply --recount           — model miscounts hunk line numbers
    3. patch -p1 --fuzz=3            — model DROPS context lines (observed
       live with qwen2.5-coder: it omitted a blank context line, which no
       amount of recounting can repair; GNU patch's fuzz accepts it)
  * SEARCH/REPLACE (FILE:/SEARCH:/REPLACE: sections) — for models that
    mangle hunk context. SEARCH text must occur EXACTLY once in the
    target file (count == 1); full-file rewrites only for short files.

Every failure detail is key-safe: diffs contain no secrets by contract.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

from .proposal import (
    FULL_REWRITE_MAX_LINES,
    is_search_replace,
    normalize_diff_headers,
    parse_search_replace,
)

# reject files and .orig backups must never land in the repo (the apply
# path runs `git add -A`); send rejects to /dev/null and skip backups.
_PATCH_CMD = ["patch", "-p1", "--fuzz=3", "--no-backup-if-mismatch",
              "-r", "/dev/null"]


def _apply_search_replace(
        workdir: str | Path, diff: str, check: bool) -> tuple[bool, str]:
    """Apply FILE:/SEARCH:/REPLACE: sections.

    P0 confinement: every path is resolved against the worktree root and
    must stay strictly inside it — absolute paths, ``..`` escapes and
    symlinks resolving outside the root are all refused, and ``.git/``
    is untouchable (a proposal is UNTRUSTED; Gate 2 runs it before any
    human sees Apply).

    P1 atomicity: all sections are validated and applied IN MEMORY
    first (multiple sections to one file compose in order); nothing is
    written unless every section passes. check=True validates and
    writes nothing.
    """
    try:
        sections = parse_search_replace(diff)
    except ValueError as exc:
        return False, f"search/replace parse: {exc}"
    root = Path(workdir).resolve()
    texts: dict[Path, str] = {}     # resolved target -> working copy
    touched: set[Path] = set()
    for sec in sections:
        # -- confinement ------------------------------------------------
        if not sec.path or sec.path.startswith("/"):
            return False, (f"{sec.path or '(empty path)'}: absolute/empty "
                           "paths are not allowed in SEARCH/REPLACE patches")
        target = (root / sec.path).resolve()
        if root not in target.parents:
            return False, (f"{sec.path}: path escapes the worktree — "
                           "refused")
        rel = target.relative_to(root)
        if ".git" in rel.parts:
            return False, f"{sec.path}: refusing to patch inside .git/"
        # -- validate + stage in memory ----------------------------------
        if sec.search is None:
            # full-file rewrite — short files and new files only
            current = texts.get(target)
            if current is None and target.is_file():
                current = target.read_text(
                    encoding="utf-8", errors="replace")
            if current is not None:
                n = len(current.splitlines())
                if n > FULL_REWRITE_MAX_LINES:
                    return False, (
                        f"{sec.path}: full-file rewrite refused — target "
                        f"has {n} lines (max {FULL_REWRITE_MAX_LINES}); "
                        "use SEARCH:/REPLACE: sections")
            texts[target] = sec.replace
            touched.add(target)
            continue
        text = texts.get(target)
        if text is None:
            if not target.is_file():
                return False, f"{sec.path}: not found for SEARCH/REPLACE"
            text = target.read_text(encoding="utf-8", errors="replace")
        old, new = sec.search, sec.replace
        count = text.count(old)
        if count != 1 and text.count(old + "\n") == 1:
            # fence artifact: model's block cut the trailing newline —
            # retry newline-inclusive, still strict count == 1
            old, new, count = old + "\n", new + "\n", 1
        if count == 0:
            return False, (
                f"{sec.path}: SEARCH text appears 0 times (must be "
                "exactly once) — copy it verbatim from the current file")
        if count > 1:
            return False, (
                f"{sec.path}: SEARCH text appears {count} times (must be "
                "exactly once) — add more surrounding context")
        texts[target] = text.replace(old, new, 1)
        touched.add(target)
    if check:
        return True, "search/replace validated (count == 1 everywhere)"
    for target in touched:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(texts[target], encoding="utf-8")
    files = ", ".join(s.path for s in sections)
    return True, f"applied search/replace to {len(sections)} file(s): {files}"


def apply_patch(workdir: str | Path, diff: str, check: bool = False) -> tuple[bool, str]:
    if is_search_replace(diff):
        # dispatch BEFORE normalize_diff_headers — SR bodies may contain
        # "--- " lines that header canonicalization would corrupt
        return _apply_search_replace(workdir, diff, check)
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
