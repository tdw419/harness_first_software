"""Headless diagnose controller — everything the GUI does, minus the Tk.

Flow (Phase-Q): symptom -> redacted BugReceipt -> scoped prompt ->
LLM -> two-block proposal -> 3-gate worktree verification -> DiffCard.

NOTHING here lands code. The caller inspects the DiffCard and routes it
through `PatchPipeline.apply()` — that call is the human gate.

`complete_fn` dependency-injects the LLM transport so tests (and
offline use) can supply any callable with the same shape as
`pipeline.llm.complete`.
"""
from __future__ import annotations

import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from ..pipeline.llm import (
    LLMConfig,
    LLMError,
    build_bugfix_prompt,
    complete,
    resolve_config,
)
from ..pipeline.pipeline import DiffCard, PatchPipeline
from ..pipeline.proposal import parse_solution
from ..pipeline.receipt import DESCRIPTION_CAP, make_receipt
from ..pipeline.verifier import WorktreeVerifier

ProgressFn = Callable[[str], None]
CompleteFn = Callable[[LLMConfig, str, "str | None"], str]

MODULE_SRC_CAP = 20_000


@dataclass
class DiagnosisOutcome:
    repo: Path
    card: DiffCard | None = None
    proposal_text: str = ""
    llm_raw: str = ""
    error: str | None = None
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return self.card is not None and self.card.verification.ok


def _read_modules(repo: Path, names: Sequence[str],
                  include_test_style: bool = True) -> dict[str, str]:
    modules: dict[str, str] = {}
    for name in names:
        path = (repo / name).resolve()
        if repo.resolve() not in path.parents:
            continue  # refuse paths that escape the repo
        try:
            src = path.read_text(encoding="utf-8")
        except OSError:
            continue
        modules[name] = src[:MODULE_SRC_CAP]
    if include_test_style:
        # show the model the repo's own test style — it must imitate the
        # import lines, or its repro fails with NameError at GREEN
        tests_dir = repo / "tests"
        if tests_dir.is_dir():
            for path in sorted(tests_dir.glob("test_*.py"))[:3]:
                key = f"tests/{path.name}"
                if key not in modules:
                    try:
                        modules[key] = path.read_text(
                            encoding="utf-8")[:MODULE_SRC_CAP]
                    except OSError:
                        continue
    return modules


def diagnose_from_symptom(
    repo_path: str | Path,
    symptom: str,
    suspect_modules: Sequence[str] = (),
    llm_config: LLMConfig | None = None,
    llm_key: str | None = None,
    complete_fn: CompleteFn | None = None,
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
    timeout_s: float = 120.0,
) -> DiagnosisOutcome:
    """Full LLM path: receipt -> prompt -> completion -> judge.

    Never raises — every failure lands in `outcome.error` so the UI can
    surface it inline (skill law: no traceback dialogs).
    """
    progress = progress or (lambda _msg: None)
    cancel = cancel or threading.Event()
    outcome = DiagnosisOutcome(repo=Path(repo_path))
    if cancel.is_set():
        outcome.cancelled = True
        return outcome
    cfg = llm_config or resolve_config()
    fn = complete_fn or complete
    try:
        progress("building redacted bug receipt")
        receipt = make_receipt(symptom[:DESCRIPTION_CAP], {}, [])
        modules = _read_modules(outcome.repo, suspect_modules)
        progress(f"prompting {cfg.model} @ {cfg.url}")
        prompt = build_bugfix_prompt(receipt.to_json(), modules)
        raw = fn(cfg, prompt, llm_key)
        outcome.llm_raw = raw
        if cancel.is_set():
            outcome.cancelled = True
            return outcome
    except Exception as exc:  # noqa: BLE001 — surfaced to the UI, never raised
        outcome.error = f"{type(exc).__name__}: {exc}"
        return outcome
    return _judge(outcome, raw, progress, timeout_s)


def diagnose_from_proposal(
    repo_path: str | Path,
    proposal_text: str,
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
    timeout_s: float = 120.0,
) -> DiagnosisOutcome:
    """Model-agnostic path: judge a pasted proposal directly."""
    progress = progress or (lambda _msg: None)
    cancel = cancel or threading.Event()
    outcome = DiagnosisOutcome(repo=Path(repo_path))
    if cancel.is_set():
        outcome.cancelled = True
        return outcome
    return _judge(outcome, proposal_text, progress, timeout_s)


def _judge(
    outcome: DiagnosisOutcome,
    proposal_text: str,
    progress: ProgressFn,
    timeout_s: float,
) -> DiagnosisOutcome:
    try:
        progress("parsing two-block proposal")
        parse_solution(proposal_text)  # fail fast before the worktree
        progress("verifying in isolated worktree (RED / GREEN / SUITE)")
        verifier = WorktreeVerifier(outcome.repo, timeout_s=timeout_s)
        pipeline = PatchPipeline(verifier)
        card = pipeline.diagnose(proposal_text)
        outcome.card = card
        outcome.proposal_text = proposal_text
        if card.verification.ok:
            progress(f"verification PASSED ({card.scope.value} scope)")
        else:
            progress(f"verification FAILED at gate '{card.verification.failed_gate}'")
    except Exception as exc:  # noqa: BLE001 — surfaced to the UI
        outcome.error = f"{type(exc).__name__}: {exc}"
    return outcome
