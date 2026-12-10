"""Patch pipeline (Phase-Q Stages 2+4) — boundary router and human gate.

The LLM proposes. The verifier judges. A human Apply gate lands.

`diagnose()` produces an inert DiffCard (proof summary + diff + honest
net_isolation). NOTHING lands until `apply(card)` is called explicitly —
that call IS the human gate. Landing routes by scope:

- plugin-scope (all files under the plugins dir): validated direct write;
  no restart (the hot-load path)
- core-scope: `git apply --check` first, then apply + atomic
  `fix(ai-apply): ...` commit — never importlib.reload(); undo is
  one `git revert`

`discard(card)` is the other half of the gate: nothing is ever
half-landed.
"""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from .patchapply import apply_patch
from .proposal import (
    Proposal,
    ProposalFormatError,
    is_search_replace,
    parse_search_replace,
    parse_solution,
    scan_test_code,
)
from .verifier import VerificationResult, WorktreeVerifier

COMMIT_PREFIX = "fix(ai-apply)"


class PipelineError(RuntimeError):
    pass


class Scope(str, Enum):
    CORE = "core"
    PLUGIN = "plugin"


@dataclass
class DiffCard:
    proposal: Proposal
    verification: VerificationResult
    scope: Scope
    files_changed: list[str]

    def summary(self) -> str:
        lines = [
            "=== DIFF CARD (inert — nothing landed) ===",
            f"scope: {self.scope.value}",
            f"files: {', '.join(self.files_changed) or '(none)'}",
            self.verification.proof_summary(),
            "patch preview:",
        ]
        diff_lines = self.proposal.patch_diff.splitlines()
        lines += ["  " + l for l in diff_lines[:40]]
        if len(diff_lines) > 40:
            lines.append(f"  ... ({len(diff_lines) - 40} more lines)")
        return "\n".join(lines)


@dataclass
class ApplyResult:
    scope: Scope
    committed: bool
    commit_sha: str | None
    files_written: list[str] = field(default_factory=list)
    detail: str = ""


class PatchPipeline:
    def __init__(
        self,
        verifier: WorktreeVerifier,
        plugins_dir: str | Path | None = None,
        log=None,
    ):
        self.verifier = verifier
        self.repo = verifier.repo
        self.plugins_dir = Path(plugins_dir) if plugins_dir else None
        self.log = log

    # -- diagnose (proposal -> judged DiffCard) --------------------------------

    def diagnose(self, proposal_text: str | Proposal) -> DiffCard:
        if isinstance(proposal_text, str):
            proposal = parse_solution(proposal_text)
        else:
            proposal = proposal_text
        if self.verifier.runner == "pytest":
            # Python-only reward-hacking AST scan. Non-pytest runners
            # (cargo/custom) carry Rust/shell/other repro blocks that a
            # Python ast.parse would reject as SyntaxError — the gates
            # themselves still judge them, so nothing bypasses the RED
            # proof; the AST ban is a pytest-runner invariant.
            violations = scan_test_code(proposal.test_code)
            if violations:
                raise ProposalFormatError(
                    "repro test rejected (reward-hacking scan): "
                    + "; ".join(str(v) for v in violations)
                )
        verification = self.verifier.verify(proposal)
        card = DiffCard(
            proposal=proposal,
            verification=verification,
            scope=self._classify(proposal),
            files_changed=self._files_in_diff(proposal.patch_diff),
        )
        if self.log is not None:
            self.log.emit(
                "pipeline.diagnosed",
                ok=verification.ok,
                failed_gate=verification.failed_gate,
                scope=card.scope.value,
                net_isolation=verification.net_isolation,
            )
        return card

    # -- the human gate ---------------------------------------------------------

    def apply(self, card: DiffCard, message: str = "patch") -> ApplyResult:
        self._check_tick_lock()
        if not card.verification.ok:
            raise PipelineError(
                f"refusing to apply: verification failed at gate "
                f"'{card.verification.failed_gate}'"
            )
        if card.scope is Scope.PLUGIN:
            return self._apply_plugin(card)
        return self._apply_core(card, message)

    def _check_tick_lock(self) -> None:
        """Refuse to land while a software_factory tick holds the repo's
        `.factory/tick.lock` flock — Apply's `git add -A`/commit would
        otherwise race the tick's own staging. Non-blocking probe: an
        uncontended lock (or no lock file at all) applies normally."""
        lock = self.repo / ".factory" / "tick.lock"
        if not lock.exists():
            return
        try:
            import fcntl
        except ImportError:   # non-POSIX: no flock coordination available
            return
        fd = os.open(str(lock), os.O_RDWR)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise PipelineError(
                    "refusing to apply: .factory/tick.lock is held by an "
                    "active software_factory tick"
                )
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)

    def discard(self, card: DiffCard) -> None:
        if self.log is not None:
            self.log.emit("pipeline.discarded", scope=card.scope.value)

    # -- routing ------------------------------------------------------------------

    def _apply_core(self, card: DiffCard, message: str) -> ApplyResult:
        diff = card.proposal.patch_diff
        ok, detail = apply_patch(self.repo, diff, check=True)
        if not ok:
            raise PipelineError(f"git apply --check failed: {detail}")
        ok, detail = apply_patch(self.repo, diff)
        if not ok:
            raise PipelineError(f"git apply failed: {detail}")
        subprocess.run(
            ["git", "-C", str(self.repo), "add", "-A"],
            capture_output=True, text=True, timeout=60,
        )
        commit = subprocess.run(
            ["git", "-C", str(self.repo),
             "-c", "user.name=harness-first", "-c", "user.email=harness@local",
             "commit", "-m", f"{COMMIT_PREFIX}: {message}"],
            capture_output=True, text=True, timeout=60,
        )
        if commit.returncode != 0:
            raise PipelineError(f"commit failed: {commit.stderr.strip()}")
        sha = subprocess.run(
            ["git", "-C", str(self.repo), "rev-parse", "HEAD"],
            capture_output=True, text=True, timeout=30,
        ).stdout.strip()
        if self.log is not None:
            self.log.emit("pipeline.applied", scope="core", sha=sha[:12])
        return ApplyResult(
            scope=Scope.CORE, committed=True, commit_sha=sha,
            files_written=card.files_changed,
            detail=f"atomic commit {sha[:12]} — undo with git revert {sha[:12]}",
        )

    def _apply_plugin(self, card: DiffCard) -> ApplyResult:
        if self.plugins_dir is None:
            raise PipelineError("plugin scope but no plugins_dir configured")
        diff = card.proposal.patch_diff
        # Diff paths are repo-root-relative; every target must land
        # under plugins_dir (which lives inside the repo).
        plugins_root = self.plugins_dir.resolve()
        for path in card.files_changed:
            target = (self.repo / path).resolve()
            if plugins_root not in target.parents:
                raise PipelineError(f"plugin path escapes plugins dir: {path}")
        # one applier for both formats: unified diffs create/edit via
        # the git ladder, SEARCH/REPLACE sections via the SR applier
        # (which itself refuses anything escaping the worktree) — this
        # also covers SR new-file rewrites and SR edits of existing
        # plugins, which _extract_new_file_content could never express
        ok, detail = apply_patch(self.repo, diff, check=True)
        if not ok:
            raise PipelineError(f"plugin apply check failed: {detail}")
        ok, detail = apply_patch(self.repo, diff)
        if not ok:
            raise PipelineError(f"plugin apply failed: {detail}")
        written = [str((self.repo / p).resolve()) for p in card.files_changed]
        if self.log is not None:
            self.log.emit("pipeline.applied", scope="plugin", files=len(written))
        return ApplyResult(
            scope=Scope.PLUGIN, committed=False, commit_sha=None,
            files_written=written,
            detail="plugin files hot-load path (no restart needed)",
        )

    def _classify(self, proposal: Proposal) -> Scope:
        files = self._files_in_diff(proposal.patch_diff)
        if not files:
            return Scope.CORE
        if self.plugins_dir is None:
            return Scope.CORE
        plugins_root = self.plugins_dir.resolve()
        for f in files:
            # diff paths are repo-root-relative — resolve against the repo,
            # never the harness process's cwd
            p = (self.repo / f).resolve()
            if plugins_root not in p.parents:
                return Scope.CORE
        return Scope.PLUGIN

    @staticmethod
    def _files_in_diff(diff: str) -> list[str]:
        if is_search_replace(diff):
            try:
                return sorted({s.path for s in parse_search_replace(diff)})
            except ValueError:
                # unparsable SR text — fall back to the raw FILE: lines
                # so classification still sees the intended targets
                return sorted(set(re.findall(r"^FILE:[ \t]*(.+)$", diff, re.M)))
        return sorted(set(re.findall(r"^\+\+\+ b/(.+)$", diff, re.M)))

