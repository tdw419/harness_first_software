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

    def summary(self) -> dict:
        return {
            "test_lines": len(self.test_code.splitlines()),
            "patch_lines": len(self.patch_diff.splitlines()),
            "files_in_patch": re.findall(r"^\+\+\+ b/(.+)$", self.patch_diff, re.M),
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
    return Proposal(test_code=test_code,
                    patch_diff=normalize_diff_headers(patch_diff),
                    raw=text)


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
