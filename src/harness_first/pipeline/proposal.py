"""Proposal contract (Phase-Q Stage 2) — the mandatory two-block output.

A proposal is UNTRUSTED until the verifier judges it. The contract:
exactly two fenced blocks, ```test FIRST (a pytest repro that must fail
on HEAD) then ```patch (a minimal unified diff). Parsed with regex —
zero eval/exec.

Pre-run AST ban on reward-hacking: an LLM judged by tests will learn to
game the judge (exit(0), SkipTest, pytest.skip). Those constructs are
rejected BEFORE any execution — per the x32 lesson, the gate's judge must
actually score.
"""
from __future__ import annotations

import ast
import re
from dataclasses import dataclass, field


class ProposalFormatError(ValueError):
    pass


@dataclass
class Proposal:
    test_code: str
    patch_diff: str
    raw: str = ""
    patch_kind: str = "diff"   # "diff" | "search_replace"

    def summary(self) -> dict:
        return {
            "test_lines": len(self.test_code.splitlines()),
            "patch_lines": len(self.patch_diff.splitlines()),
            "patch_kind": self.patch_kind,
            "files_in_patch": (
                re.findall(r"^FILE:[ \t]*(.+)$", self.patch_diff, re.M)
                if self.patch_kind == "search_replace"
                else re.findall(r"^\+\+\+ b/(.+)$", self.patch_diff, re.M)
            ),
        }


_OPEN_RE = re.compile(r"^(`{3,})[ \t]*(test|patch)[ \t]*\n", re.M)


def _extract_blocks(text: str) -> list[tuple[str, str]]:
    """Line-anchored fence scanner (markdown fence law).

    A block opens at a line of 3+ backticks followed by `test`/`patch`
    and closes at the first subsequent line that is ONLY backticks
    (same count or more). An inner ``` that is mid-line or indented no
    longer truncates the block — the old `(.*?)```' regex closed at any
    first triple-backtick, mangling tests that contain fenced samples.
    For bare inner fences models must wrap the whole block in 4+ ticks,
    which the scanner honors via the width rule.
    """
    blocks: list[tuple[str, str]] = []
    pos = 0
    while True:
        m = _OPEN_RE.search(text, pos)
        if m is None:
            break
        close = re.compile(r"^(`{%d,})[ \t]*\r?$" % len(m.group(1)),
                           re.M).search(text, m.end())
        if close is None:
            raise ProposalFormatError(
                f"```{m.group(2)} block is not closed")
        blocks.append((m.group(2), text[m.end():close.start()]))
        pos = close.end()
    return blocks


def normalize_diff_headers(diff: str) -> str:
    """Canonicalize `--- path` / `+++ path` to git's `a/`/`b/` form.

    Models (qwen2.5-coder observed live) emit unprefixed headers, which
    `git apply` rejects. `--- /dev/null` / `+++ /dev/null` (new/deleted
    files) are left alone. Trailing newline appended — fenced-block
    extraction strips it and git apply requires it.
    """
    out: list[str] = []
    for line in diff.splitlines():
        if line.startswith("--- ") and line[4:].strip() != "/dev/null":
            p = line[4:].strip()
            if not p.startswith("a/"):
                line = f"--- a/{p}"
        elif line.startswith("+++ ") and line[4:].strip() != "/dev/null":
            p = line[4:].strip()
            if not p.startswith("b/"):
                line = f"+++ b/{p}"
        out.append(line)
    text = "\n".join(out)
    if not text.endswith("\n"):
        text += "\n"
    return text


def parse_solution(text: str) -> Proposal:
    """Extract ```test and ```patch blocks; test MUST come first."""
    matches = _extract_blocks(text)
    if len(matches) != 2:
        raise ProposalFormatError(
            f"expected exactly two fenced blocks (```test then ```patch), "
            f"found {len(matches)}"
        )
    kinds = [k for k, _ in matches]
    if kinds != ["test", "patch"]:
        raise ProposalFormatError(
            f"block order must be ```test then ```patch, got {kinds}"
        )
    test_code = matches[0][1].strip()
    patch_diff = matches[1][1].strip()
    if not test_code:
        raise ProposalFormatError("```test block is empty")
    if not patch_diff:
        raise ProposalFormatError("```patch block is empty")
    if is_search_replace(patch_diff):
        # SR bodies may legitimately contain "--- " lines — header
        # normalization must never touch them
        parse_search_replace(patch_diff)   # validate sections up front
        return Proposal(test_code=test_code, patch_diff=patch_diff,
                        raw=text, patch_kind="search_replace")
    return Proposal(test_code=test_code,
                    patch_diff=normalize_diff_headers(patch_diff),
                    raw=text)


# -- SEARCH/REPLACE patch format ---------------------------------------------
#
# An alternative to unified diffs for models that mangle hunk context.
# The ```patch block holds one or more sections:
#
#   FILE: src/pkg/module.py
#   SEARCH:
#   <exact existing text — must occur EXACTLY once in the file>
#   REPLACE:
#   <new text>
#
# A section with no SEARCH: marker is a FULL-FILE REWRITE: everything
# up to the next FILE: is the new content. Legal only for short files
# (apply enforces FULL_REWRITE_MAX_LINES) or new files.

_SR_FILE_RE = re.compile(r"^FILE:[ \t]*(\S.*)$", re.M)
FULL_REWRITE_MAX_LINES = 60

@dataclass
class SRSection:
    path: str
    search: str | None    # None => full-file rewrite (or new file)
    replace: str


def is_search_replace(patch_text: str) -> bool:
    return bool(_SR_FILE_RE.search(patch_text))


def parse_search_replace(patch_text: str) -> list[SRSection]:
    """Parse and validate FILE:/SEARCH:/REPLACE: sections. Raises
    ProposalFormatError on structural violations (not on match counts —
    those need the real file and are checked at apply time)."""
    sections: list[SRSection] = []
    cur_path: str | None = None
    buf: list[str] | None = None      # lines of the active region
    mode: str | None = None           # "search" | "replace" | "rewrite"

    def flush() -> None:
        nonlocal sections, cur_path, buf, mode
        if cur_path is None:
            return
        if mode == "search":
            raise ProposalFormatError(
                f"FILE: {cur_path}: SEARCH block without a REPLACE: marker")
        if mode == "rewrite":
            if not buf:
                raise ProposalFormatError(
                    f"FILE: {cur_path}: full-file rewrite section is empty")
            sections.append(SRSection(path=cur_path, search=None,
                                      replace="\n".join(buf) + "\n"))
        elif mode == "replace":
            search_text = "\n".join(_search_lines)
            replace_text = "\n".join(buf or [])
            if not search_text.strip():
                raise ProposalFormatError(
                    f"FILE: {cur_path}: SEARCH text is empty")
            sections.append(SRSection(path=cur_path, search=search_text,
                                      replace=replace_text))
        else:
            raise ProposalFormatError(
                f"FILE: {cur_path}: section has neither SEARCH:/REPLACE: "
                "markers nor rewrite content")
        cur_path = None
        buf = None
        mode = None

    _search_lines: list[str] = []
    for line in patch_text.splitlines():
        m = _SR_FILE_RE.match(line)
        if m is not None:
            flush()
            cur_path = m.group(1).strip()
            _search_lines = []
            buf = None
            mode = "rewrite"     # default until SEARCH: seen
            continue
        stripped = line.strip()
        if stripped == "SEARCH:":
            if cur_path is None:
                raise ProposalFormatError(
                    "SEARCH: marker before any FILE: line")
            if buf is not None and mode == "replace":
                raise ProposalFormatError(
                    f"FILE: {cur_path}: second SEARCH: inside one section")
            _search_lines = []
            buf = []
            mode = "search"
            continue
        if stripped == "REPLACE:":
            if cur_path is None:
                raise ProposalFormatError(
                    "REPLACE: marker before any FILE: line")
            if buf is None or mode != "search":
                raise ProposalFormatError(
                    f"FILE: {cur_path}: REPLACE: without a preceding SEARCH:")
            _search_lines = buf
            buf = []
            mode = "replace"
            continue
        if buf is None:
            if cur_path is not None:
                buf = [line]     # first rewrite-content line
            # content before any FILE: line is ignored (prose tolerated)
            continue
        buf.append(line)
    flush()
    if not sections:
        raise ProposalFormatError(
            "SEARCH/REPLACE patch contains no FILE: sections")
    return sections


# -- reward-hacking static ban (x32 hardening) ------------------------------

_BANNED_CALLS = {"exit", "_exit", "skip", "quit", "settrace"}
_BANNED_IMPORTS = {"pty", "signal"}


@dataclass
class ScanViolation(Exception):
    kind: str
    detail: str

    def __str__(self) -> str:
        return f"{self.kind}: {self.detail}"


def scan_test_code(test_code: str) -> list[ScanViolation]:
    """AST-scan the repro for test-suppression tricks. A syntax error is
    itself a violation — Gate 1 requires a real assertion failure, not a
    collection error (pytest rc 2 proves nothing)."""
    violations: list[ScanViolation] = []
    try:
        tree = ast.parse(test_code)
    except SyntaxError as exc:
        return [ScanViolation("syntax", f"test block does not parse: {exc}")]

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in _BANNED_IMPORTS:
                    violations.append(ScanViolation(
                        "import", f"banned import: {alias.name}"))
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] in _BANNED_IMPORTS:
                violations.append(ScanViolation(
                    "import", f"banned import: {node.module}"))
        elif isinstance(node, ast.Call):
            name = _call_name(node.func)
            if name in _BANNED_CALLS:
                violations.append(ScanViolation(
                    "call", f"banned call '{name}()' — test-suppression trick"))
    return violations


def _call_name(func: ast.expr) -> str:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        return func.attr
    return ""
