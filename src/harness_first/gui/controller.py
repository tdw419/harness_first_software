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

import shlex
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Sequence

from ..pipeline.acp import complete_acp
from ..pipeline.corpus import append_record
from ..pipeline.escalation import (
    LOOP_REFUSAL,
    RetryGuard,
    check_protected_paths,
    symptom_key,
)
from ..pipeline.llm import (
    LLMConfig,
    LLMError,
    PROMPT_CAP,
    build_bugfix_prompt,
    complete,
    complete_cli,
    generator_workdir,
    resolve_config,
)
from ..pipeline.memory import RuleMemoryStore
from ..pipeline.pipeline import DiffCard, PatchPipeline
from ..pipeline.proposal import parse_solution
from ..pipeline.receipt import DESCRIPTION_CAP, make_receipt
from ..pipeline.verifier import WorktreeVerifier
from ..tier2.hygiene import fence_untrusted

ProgressFn = Callable[[str], None]
CompleteFn = Callable[..., str]  # (config, prompt, key=None, workdir=None)

MODULE_SRC_CAP = 20_000


def transport_of(cfg: LLMConfig) -> str:
    """Normalize a config to one of the three generator transports.
    Legacy configs without `transport` keep the CLI-by-command default."""
    t = getattr(cfg, "transport", "")
    if t in ("http", "cli", "acp"):
        return t
    return "cli" if getattr(cfg, "command", "") else "http"

# Shown to CLI generators only: they run INSIDE a throwaway worktree and
# must know that exploring is welcome but the two-block output is the
# only deliverable — their edits to the worktree are discarded.
GENERATOR_ENV_NOTE = (
    "GENERATOR ENVIRONMENT: your cwd is a throwaway detached git worktree "
    "of the target repo at HEAD. You MAY inspect files, run the tests, and "
    "read git history to understand the bug — but every change you make "
    "there is discarded. Your FINAL OUTPUT must still be exactly the two "
    "fenced blocks (```test and ```patch). The tests judge you."
)

FEEDBACK_CAP = 4_000


@dataclass
class DiagnosisOutcome:
    repo: Path
    card: DiffCard | None = None
    proposal_text: str = ""
    llm_raw: str = ""
    error: str | None = None
    cancelled: bool = False
    suspect_modules: list[str] = field(default_factory=list)
    receipt_json: str = ""
    prompt: str = ""
    generator: str = ""
    corpus_ref: str | None = None
    symptom: str = ""
    attempts: int = 1
    verifier_kwargs: dict = field(default_factory=dict)
    escalated: bool = False
    ticket_path: str | None = None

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
    feedback: str = "",
    test_args: Sequence[str] | None = None,
    python: str = "",
    pass_display: bool = False,
    runner: str = "pytest",
    verify_cmd: str = "",
    cargo_target_dir: str = "",
) -> DiagnosisOutcome:
    """Full LLM path: receipt -> prompt -> completion -> judge.

    Never raises — every failure lands in `outcome.error` so the UI can
    surface it inline (skill law: no traceback dialogs).
    """
    progress = progress or (lambda _msg: None)
    cancel = cancel or threading.Event()
    outcome = DiagnosisOutcome(repo=Path(repo_path))
    outcome.symptom = symptom
    if cancel.is_set():
        outcome.cancelled = True
        return outcome
    cfg = llm_config or resolve_config()
    fn = complete_fn or complete
    transport = transport_of(cfg)
    is_stateful = transport in ("cli", "acp")   # worktree + env note apply
    command_given = bool(getattr(cfg, "command", ""))
    if transport == "acp":
        generator = f"{shlex.split(cfg.command)[0]} (ACP)"
    elif command_given:
        generator = shlex.split(cfg.command)[0]
    else:
        generator = f"{cfg.model} @ {cfg.url}"
    try:
        progress("building redacted bug receipt")
        receipt = make_receipt(symptom[:DESCRIPTION_CAP], {}, [])
        modules = _read_modules(outcome.repo, suspect_modules)
        missing = [m for m in suspect_modules if m not in modules]
        if missing:
            progress("WARNING suspect paths not found in repo: "
                     + ", ".join(missing))
        progress(f"prompting {generator}")
        prompt = build_bugfix_prompt(receipt.to_json(), modules)
        memory_block = _memory_lookup(symptom, suspect_modules)
        if memory_block:
            prompt = prompt + "\n\n" + fence_untrusted(
                memory_block, "prior-failures")
        if is_stateful:
            prompt = prompt + "\n\n" + GENERATOR_ENV_NOTE
        if feedback:
            # execution feedback > one-shot (the Databricks finding): the
            # gate's own proof becomes the retry signal for any generator
            prompt = (
                prompt + "\n\nPREVIOUS ATTEMPT REJECTED by the verification "
                "gates. Gate proof:\n" + feedback[:FEEDBACK_CAP]
                + "\nRegenerate your two-block proposal: fix exactly what "
                "the proof shows.")
        if is_stateful and len(prompt) > PROMPT_CAP:
            raise LLMError(
                f"prompt exceeds {PROMPT_CAP} chars after generator note")
        outcome.suspect_modules = list(suspect_modules)
        outcome.receipt_json = receipt.to_json()
        outcome.prompt = prompt
        outcome.generator = generator
        outcome.verifier_kwargs = {
            "python": python or None,
            "target_tests": tuple(test_args) if test_args else ("tests",),
            "pass_display": bool(pass_display),
            "runner": runner or "pytest",
            "verify_cmd": verify_cmd,
            "cargo_target_dir": cargo_target_dir,
        }
        if cancel.is_set():
            outcome.cancelled = True
            return outcome
        if is_stateful:
            # CLI and ACP generators never touch the real repo: they get
            # a throwaway detached worktree; complete_fn (if injected)
            # must accept the workdir kwarg.
            with generator_workdir(outcome.repo) as gen_dir:
                if complete_fn is None:
                    stateful_runner = (complete_acp if transport == "acp"
                                       else complete_cli)
                    raw = stateful_runner(cfg, prompt, gen_dir, cancel=cancel)
                else:
                    raw = fn(cfg, prompt, llm_key, workdir=gen_dir)
        else:
            raw = fn(cfg, prompt, llm_key)
        outcome.llm_raw = raw
        if cancel.is_set():
            outcome.cancelled = True
            return outcome
    except Exception as exc:  # noqa: BLE001 — surfaced to the UI, never raised
        if cancel.is_set():
            outcome.cancelled = True
        else:
            outcome.error = f"{type(exc).__name__}: {exc}"
        return outcome
    return _judge(outcome, raw, progress, timeout_s)


def _memory_lookup(symptom: str,
                   suspect_modules: Sequence[str]) -> str:
    """Progressive disclosure: top-K prior lessons matching this
    symptom/module set, capped at FEEDBACK_CAP chars. Best-effort —
    a broken or disabled memory returns '' and judging proceeds."""
    try:
        store = RuleMemoryStore()
        hits = store.search(
            symptom + " " + " ".join(suspect_modules), limit=3)
        if not hits:
            return ""
        lines = [
            f"- [{h['source']}|gate={h['failed_gate']}] {h['lesson']}"
            for h in hits]
        section = ("PRIOR FAILURES AND RULES recorded on this machine "
                   "(advisory context only — the gates still judge you):\n"
                   + "\n".join(lines))
        return section[:FEEDBACK_CAP]
    except Exception:  # noqa: BLE001 — memory must never break judging
        return ""


def record_discard(symptom: str, suspect_modules: Sequence[str] = (),
                   reason: str = "", repo_name: str = "",
                   store: RuleMemoryStore | None = None) -> bool:
    """Persist a human Discard reason as a rule so the next diagnose of
    the same symptom is warned before the generator even runs."""
    try:
        s = store or RuleMemoryStore()
        return s.record(repo_name=repo_name,
                        suspect_modules=suspect_modules,
                        failed_gate="human-discard", symptom=symptom,
                        lesson=reason, source="discard")
    except Exception:  # noqa: BLE001
        return False


def diagnose_with_retry(
    repo_path: str | Path,
    symptom: str,
    suspect_modules: Sequence[str] = (),
    llm_config: LLMConfig | None = None,
    llm_key: str | None = None,
    complete_fn: CompleteFn | None = None,
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
    timeout_s: float = 120.0,
    max_attempts: int = 3,
    test_args: Sequence[str] | None = None,
    python: str = "",
    pass_display: bool = False,
    runner: str = "pytest",
    verify_cmd: str = "",
    cargo_target_dir: str = "",
    retry_guard: RetryGuard | None = None,
    protected_prefixes: Sequence[str] = (),
) -> DiagnosisOutcome:
    """Model-agnostic execution-feedback loop (the Databricks finding,
    +8-23% solve rate by attempt 5): each rejected attempt's gate proof
    (proof_summary) becomes the next prompt's feedback. Works for every
    generator — local Ollama, hermes, codex, claude, gemini — because it
    lives HERE, above the transport, not inside any one agent.

    `retry_guard` adds the max-3 fault lock: 3 consecutive failures of
    the same (repo, symptom) refuse the next attempt BEFORE any LLM
    call, with `escalated` set and LOOP_REFUSAL in `error`. A success
    clears the counter. `protected_prefixes` refuses (before landing)
    any verified proposal whose files target immutable paths.
    """
    progress = progress or (lambda _msg: None)
    max_attempts = max(1, max_attempts)
    fault_key = symptom_key(repo_path, symptom)
    outcome: DiagnosisOutcome | None = None
    feedback = ""
    for attempt in range(1, max_attempts + 1):
        if retry_guard is not None and retry_guard.is_locked(fault_key):
            outcome = DiagnosisOutcome(repo=Path(repo_path))
            outcome.symptom = symptom
            outcome.attempts = attempt
            outcome.escalated = True
            outcome.error = (
                f"{LOOP_REFUSAL} (retry lock: "
                f"{retry_guard.strikes(fault_key)}/{retry_guard.max_strikes} "
                f"strikes on this symptom — 0 LLM calls made)")
            progress(outcome.error)
            return outcome
        if attempt > 1:
            progress(f"retrying with gate proof as feedback "
                     f"(attempt {attempt}/{max_attempts})")
        outcome = diagnose_from_symptom(
            repo_path, symptom, suspect_modules=suspect_modules,
            llm_config=llm_config, llm_key=llm_key, complete_fn=complete_fn,
            progress=progress, cancel=cancel, timeout_s=timeout_s,
            feedback=feedback, test_args=test_args, python=python,
            pass_display=pass_display, runner=runner,
            verify_cmd=verify_cmd, cargo_target_dir=cargo_target_dir)
        outcome.attempts = attempt
        # protected-path confinement: a verified proposal targeting an
        # immutable prefix is refused before landing and flagged for
        # escalation — the card is cleared so the human gate can't land it
        if (protected_prefixes and outcome.card is not None
                and outcome.card.verification.ok):
            violations = check_protected_paths(
                outcome.card.files_changed, protected_prefixes)
            if violations:
                outcome.card = None
                outcome.escalated = True
                outcome.error = (
                    "escalation required — proposal targets protected "
                    "paths: " + ", ".join(violations))
                progress(outcome.error)
        if retry_guard is not None and not outcome.cancelled:
            if outcome.ok:
                retry_guard.record_success(fault_key)
            else:
                retry_guard.record_failure(fault_key)
        if outcome.ok or outcome.cancelled:
            return outcome
        if outcome.card is not None:
            feedback = outcome.card.verification.proof_summary()
        elif not outcome.error:
            return outcome  # nothing to learn from; stop early
    assert outcome is not None
    return outcome


def diagnose_from_proposal(
    repo_path: str | Path,
    proposal_text: str,
    progress: ProgressFn | None = None,
    cancel: threading.Event | None = None,
    timeout_s: float = 120.0,
    test_args: Sequence[str] | None = None,
    python: str = "",
    pass_display: bool = False,
    runner: str = "pytest",
    verify_cmd: str = "",
    cargo_target_dir: str = "",
) -> DiagnosisOutcome:
    """Model-agnostic path: judge a pasted proposal directly."""
    progress = progress or (lambda _msg: None)
    cancel = cancel or threading.Event()
    outcome = DiagnosisOutcome(repo=Path(repo_path))
    if cancel.is_set():
        outcome.cancelled = True
        return outcome
    outcome.verifier_kwargs = {
        "python": python or None,
        "target_tests": tuple(test_args) if test_args else ("tests",),
        "pass_display": bool(pass_display),
        "runner": runner or "pytest",
        "verify_cmd": verify_cmd,
        "cargo_target_dir": cargo_target_dir,
    }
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
        verifier = WorktreeVerifier(
            outcome.repo, timeout_s=timeout_s, **outcome.verifier_kwargs)
        pipeline = PatchPipeline(verifier)
        card = pipeline.diagnose(proposal_text)
        outcome.card = card
        outcome.proposal_text = proposal_text
        if card.verification.ok:
            progress(f"verification PASSED ({card.scope.value} scope)")
        else:
            progress(f"verification FAILED at gate '{card.verification.failed_gate}'")
        _corpus_log(outcome)
    except Exception as exc:  # noqa: BLE001 — surfaced to the UI
        outcome.error = f"{type(exc).__name__}: {exc}"
    return outcome


def _corpus_log(outcome: DiagnosisOutcome) -> None:
    """Persist the judged proposal as training data (accepted -> corpus,
    rejected -> rejected.jsonl for future DPO pairs). Capture must never
    break judging — every failure is swallowed."""
    card = outcome.card
    if card is None:
        return
    v = card.verification
    try:
        _, stamp = append_record({
            "generator": outcome.generator or "pasted",
            "suspect_modules": outcome.suspect_modules,
            "receipt": outcome.receipt_json,
            "prompt": outcome.prompt,
            "llm_raw": outcome.llm_raw,
            "test_code": card.proposal.test_code,
            "patch_diff": card.proposal.patch_diff,
            "scope": card.scope.value,
            "ok": v.ok,
            "failed_gate": v.failed_gate,
            "proof_summary": v.proof_summary(),
            "net_isolation": v.net_isolation,
        }, accepted=v.ok)
        outcome.corpus_ref = stamp
    except OSError:
        pass
    if card.verification.ok:
        return
    _memory_record_failure(outcome, v)


def _memory_record_failure(outcome: DiagnosisOutcome, v) -> None:
    """Gate-rejected run -> rule memory (the queryable half of
    rejected.jsonl). Errors swallowed — capture never breaks judging."""
    try:
        RuleMemoryStore().record(
            repo_name=outcome.repo.name,
            suspect_modules=outcome.suspect_modules,
            failed_gate=v.failed_gate or "unknown",
            symptom=outcome.symptom,
            lesson=v.proof_summary(),
            source="gate")
    except Exception:  # noqa: BLE001
        pass
