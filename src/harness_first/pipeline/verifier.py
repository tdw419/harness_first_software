"""Worktree verifier (Phase-Q Stage 3) — the mechanical heart.

An LLM patch is UNTRUSTED until proven in an isolated disposable detached
worktree. Repository-state isolation (git worktree) is NOT process
security isolation — that's why the pytest subprocess additionally gets:

- an env ALLOWLIST (temp HOME, PATH only — denylist scrubbing silently
  inherits whatever you forgot to list; the x32 lesson),
- network-disabled confinement via the shared isolation ladder, reported
  HONESTLY as net_isolation in every result,
- and the strict exit-code semantics gate:

  Gate 1 (RED):    repro test only, pytest rc MUST be exactly 1.
                   rc 0  = vacuous always-pass test  -> reject
                   rc 5  = zero tests collected      -> NO EVIDENCE, reject
                   rc 2  = collection error          -> reject
  Gate 2 (GREEN):  patch applied on top, targeted pytest rc MUST be 0
  Gate 3 (SUITE):  full regression suite rc MUST be 0

Teardown is guaranteed on all paths, and every run opens with a
`git worktree prune` sweep so a prior SIGKILL's stale records can't
accumulate (finally: covers your exits; prune covers prior crashes).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..common.isolation import (
    IsolationLevel,
    landlock_caps,
    probe,
    wrap_cmd,
)
from .patchapply import apply_patch
from .proposal import Proposal

NET_ISOLATION = "net_isolation"


def _net_isolation_label(level) -> str:
    """Honest confinement label for proof cards — the level name plus,
    for landlock, exactly what the kernel accepted on THIS host."""
    if level is not IsolationLevel.LANDLOCK:
        return level.value
    caps = landlock_caps()
    if caps.get("mode") == "full":
        return ("landlock_fs_tcp (full fs rw/ro allowlists + tcp "
                "connect/bind denied)")
    return ("landlock_fs_tcp (reads confined to allowlist + tcp "
            "connect/bind denied; writes NOT confined — kernel add_rule "
            f"limits, abi {caps.get('abi')})")


class VerificationError(RuntimeError):
    pass


@dataclass
class GateResult:
    gate: str            # "red" | "green" | "suite"
    passed: bool
    rc: int | None
    output_tail: str
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "gate": self.gate, "passed": self.passed,
            "rc": self.rc, "detail": self.detail,
        }


@dataclass
class VerificationResult:
    ok: bool
    net_isolation: str
    gates: list[GateResult] = field(default_factory=list)
    worktree_path: str = ""
    failed_gate: str = ""

    def proof_summary(self) -> str:
        lines = [f"net_isolation: {self.net_isolation}"]
        for g in self.gates:
            mark = "PASS" if g.passed else "FAIL"
            lines.append(f"  gate {g.gate.upper()}: {mark} "
                         f"(rc={g.rc}) {g.detail}".rstrip())
        return "\n".join(lines)


class WorktreeVerifier:
    def __init__(
        self,
        repo_path: str | Path,
        python: str | None = None,
        target_tests: tuple[str, ...] = ("tests",),
        timeout_s: float = 120.0,
        memory_mb: int = 1024,
        log=None,
        pass_display: bool = False,
    ):
        self.repo = Path(repo_path).resolve()
        self.python = python or self._autodetect_python()
        self.target_tests = target_tests
        self.timeout_s = timeout_s
        self.memory_mb = memory_mb
        self.log = log
        self.pass_display = pass_display
        self.net_level = probe(allow_net=False)
        self.net_isolation = _net_isolation_label(self.net_level)

    def _autodetect_python(self) -> str:
        """The target repo's own .venv wins: harness_first's interpreter
        lacks the project's deps (mutagen, the package itself), and Gate 1
        would die at rc=2 (collection error) instead of judging anything."""
        cand = self.repo / ".venv" / "bin" / "python"
        return str(cand) if cand.is_file() else sys.executable

    # -- public ---------------------------------------------------------------

    def verify(self, proposal: Proposal) -> VerificationResult:
        self._git(["worktree", "prune"])   # sweep prior-crash residue FIRST
        wt = Path(tempfile.mkdtemp(prefix="hfs_verify_"))
        result = VerificationResult(
            ok=False, net_isolation=self.net_isolation, worktree_path=str(wt)
        )
        try:
            self._git(["worktree", "add", "--detach", str(wt), "HEAD"])
            try:
                self._run_gates(proposal, wt, result)
            finally:
                self._teardown(wt)
            result.worktree_path = "" if result.ok else ""
            return result
        except VerificationError:
            raise
        except Exception as exc:
            result.failed_gate = result.failed_gate or "setup"
            for g in result.gates:
                if not g.passed:
                    break
            result.ok = False
            result.gates.append(GateResult(
                gate="setup", passed=False, rc=None,
                output_tail=str(exc), detail="worktree setup failed",
            ))
            return result

    # -- gates ---------------------------------------------------------------

    def _run_gates(self, proposal: Proposal, wt: Path, result: VerificationResult):
        # Stage the repro test INSIDE the worktree at a known name so
        # Gates 1-2 can target ONLY it. Gate 1 must judge the repro in
        # isolation — otherwise pre-existing failures in the suite can
        # mask a vacuous always-pass repro.
        tests_dir = wt / "tests"
        tests_dir.mkdir(exist_ok=True)
        repro_rel = "tests/test_ai_repro.py"
        repro_path = wt / repro_rel
        if repro_path.exists():
            repro_rel = f"tests/test_ai_repro_{uuid.uuid4().hex[:8]}.py"
        (wt / repro_rel).write_text(proposal.test_code, encoding="utf-8")
        repro_only = (repro_rel,)

        # Gate 1 — RED: repro alone, rc must be EXACTLY 1.
        rc, tail = self._pytest(wt, repro_only)
        rc_key = rc if rc is not None else -1
        red_detail = {
            0: "test passed on HEAD — vacuous repro (no defect reproduced)",
            2: "collection/runtime error — not a red assertion failure",
            4: "pytest usage error",
            5: "no tests collected — NO EVIDENCE, not RED",
            -1: "pytest timed out",
        }.get(rc_key, "")
        passed = rc == 1
        result.gates.append(GateResult(
            gate="red", passed=passed, rc=rc, output_tail=tail[-2000:],
            detail=red_detail or ("repro failed on HEAD" if passed else "unexpected rc"),
        ))
        if not passed:
            result.failed_gate = "red"
            return

        # Gate 2 — GREEN: apply the patch on top, targeted tests rc 0.
        applied, apply_tail = self._apply_patch(wt, proposal.patch_diff)
        if not applied:
            result.gates.append(GateResult(
                gate="green", passed=False, rc=None,
                output_tail=apply_tail[-2000:], detail="patch failed to apply",
            ))
            result.failed_gate = "green"
            return
        rc, tail = self._pytest(wt, repro_only)
        result.gates.append(GateResult(
            gate="green", passed=rc == 0, rc=rc, output_tail=tail[-2000:],
            detail="patched tests pass" if rc == 0 else "patch does not fix the repro",
        ))
        if rc != 0:
            result.failed_gate = "green"
            return

        # Gate 3 — SUITE: the profile's regression suite rc 0.
        rc, tail = self._pytest(wt, self.target_tests)
        result.gates.append(GateResult(
            gate="suite", passed=rc == 0, rc=rc, output_tail=tail[-2000:],
            detail="regression suite clean" if rc == 0 else "regression(s) introduced",
        ))
        if rc != 0:
            result.failed_gate = "suite"
            return
        result.ok = True

    # -- subprocess plumbing --------------------------------------------------

    def _git(self, args: list[str]) -> subprocess.CompletedProcess:
        proc = subprocess.run(
            ["git", "-C", str(self.repo)] + args,
            capture_output=True, text=True, timeout=60,
        )
        if proc.returncode != 0:
            raise VerificationError(
                f"git {' '.join(args)} failed: {proc.stderr.strip()}"
            )
        return proc

    def _apply_patch(self, wt: Path, diff: str) -> tuple[bool, str]:
        return apply_patch(wt, diff)

    def _pytest(self, wt: Path, targets: tuple[str, ...]) -> tuple[int | None, str]:
        cmd = [self.python, "-m", "pytest", "-x", "-q", *targets]
        tmp_home = tempfile.mkdtemp(prefix="hfs_home_")
        # landlock: kernel-enforced FS confinement — the whole host is
        # read-only except the worktree, the tmp home, and (for display
        # passthrough) the X11 sockets; TCP connect/bind is denied.
        # scopes off when X11 is passed: X can ride abstract sockets.
        rw = [str(wt), tmp_home]
        if self.pass_display:
            rw.append("/tmp/.X11-unix")
        cmd = wrap_cmd(self.net_level, cmd, allow_net=False,
                       ro_paths=["/"], rw_paths=rw,
                       scopes=not self.pass_display)
        env = {  # ALLOWLIST — never inherit the host environment
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": tmp_home,
            "PYTHONDONTWRITEBYTECODE": "1",
            "TMPDIR": tmp_home,
            # the WORKTREE must shadow any editable install: an editable
            # .pth points at the real repo's src/, so GREEN would test the
            # unpatched repo. PYTHONPATH entries precede site-packages.
            "PYTHONPATH": os.pathsep.join(
                [str(wt / "src"), str(wt)]
                + ([os.environ["PYTHONPATH"]] if os.environ.get("PYTHONPATH")
                   else [])
            ),
        }
        if self.pass_display:
            # GUI projects (Tk/Qt conftests) need an X server; still
            # deny-by-default — only these two, never the whole env
            for var in ("DISPLAY", "XAUTHORITY"):
                val = os.environ.get(var)
                if val:
                    env[var] = val
        try:
            proc = subprocess.run(
                cmd, cwd=str(wt), env=env, capture_output=True,
                text=True, timeout=self.timeout_s,
            )
            return proc.returncode, proc.stdout + proc.stderr
        except subprocess.TimeoutExpired:
            return None, f"pytest exceeded {self.timeout_s}s timeout"

    def _teardown(self, wt: Path) -> None:
        subprocess.run(
            ["git", "-C", str(self.repo), "worktree", "remove", "--force", str(wt)],
            capture_output=True, text=True, timeout=60,
        )
        shutil.rmtree(wt, ignore_errors=True)
        self._git(["worktree", "prune"])
