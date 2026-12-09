"""Tk console for the self-patching pipeline.

Layout:
    repo row          [repo path entry] [Browse]
    symptom           [text]
    suspect modules   [entry: comma-separated repo-relative paths]
    pasted proposal   [text]        <- model-agnostic alternative to the LLM
    actions           [Diagnose with LLM] [Verify proposal] [Cancel]
    human gate        [commit message] [Apply] [Discard]   (Apply only after 3 gates pass)
    proof             [readonly text: gate proof + scope + isolation]
    diff              [readonly text: patch preview]
    log               [readonly text: timestamped event lines]

Skill laws honored here:
- LLM + verification + git all run on a background thread; the mainloop
  only drains a queue (cooperative cancel flag, checked between stages).
- every after() job id is tracked and cancelled by the guarded,
  idempotent teardown (_on_close) — no zombies, no stale ticks.
- errors surface to the status line, never a modal traceback dialog.
"""
from __future__ import annotations

import queue
import threading
import time
import tkinter as tk
from tkinter import filedialog, scrolledtext, ttk
from pathlib import Path

from ..pipeline.pipeline import PatchPipeline, PipelineError
from ..pipeline.verifier import WorktreeVerifier
from . import controller
from .controller import DiagnosisOutcome

POLL_MS = 100


class HarnessGui:
    """Owns widgets on `master` (or its own Tk when master is None).

    Does NOT subclass tk.Tk — tests mount it on the session-scoped root,
    real use (`main()`) lets it create one. Borrowed roots are never
    destroyed by teardown.
    """

    def __init__(self, master: tk.Tk | tk.Toplevel | None = None,
                 complete_fn=None) -> None:
        self._owns_root = master is None
        root = master if master is not None else tk.Tk()
        self.root: tk.Tk | tk.Toplevel = root
        root.title("harness_first — self-patching console")
        root.geometry("880x720")

        self._complete_fn = complete_fn
        self._worker: threading.Thread | None = None
        self._cancel = threading.Event()
        self._events: queue.Queue = queue.Queue()
        self._card = None          # live, verified DiffCard — the only landable thing
        self._closed = False
        self._after_jobs: set[str] = set()

        self._build_widgets()
        self._set_llm_banner()
        self._schedule_poll()

    # -- widget construction ---------------------------------------------------

    def _build_widgets(self) -> None:
        top = ttk.Frame(self.root); top.pack(fill="x", padx=8, pady=(8, 2))
        ttk.Label(top, text="target repo:").pack(side="left")
        self.repo_var = tk.StringVar(value="")
        self.repo_entry = ttk.Entry(top, textvariable=self.repo_var)
        self.repo_entry.pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(top, text="Browse…", command=self._browse).pack(side="left")

        self.llm_banner = ttk.Label(self.root, foreground="#555")
        self.llm_banner.pack(fill="x", padx=8)

        box = ttk.Frame(self.root); box.pack(fill="both", expand=True, padx=8, pady=4)

        ttk.Label(box, text="describe the bug (prompted to the LLM):").grid(
            row=0, column=0, sticky="w")
        self.symptom = scrolledtext.ScrolledText(box, height=5)
        self.symptom.grid(row=1, column=0, sticky="nsew")

        ttk.Label(box, text="suspect modules (comma-separated repo-relative paths):").grid(
            row=2, column=0, sticky="w", pady=(4, 0))
        self.modules_var = tk.StringVar()
        ttk.Entry(box, textvariable=self.modules_var).grid(row=3, column=0, sticky="ew")

        ttk.Label(box, text="…or paste a proposal directly (model-agnostic):").grid(
            row=4, column=0, sticky="w", pady=(4, 0))
        self.proposal = scrolledtext.ScrolledText(box, height=6)
        self.proposal.grid(row=5, column=0, sticky="nsew")

        acts = ttk.Frame(box); acts.grid(row=6, column=0, sticky="w", pady=6)
        self.diagnose_btn = ttk.Button(
            acts, text="Diagnose with LLM", command=self._on_diagnose)
        self.diagnose_btn.pack(side="left")
        self.verify_btn = ttk.Button(
            acts, text="Verify pasted proposal", command=self._on_verify)
        self.verify_btn.pack(side="left", padx=6)
        self.cancel_btn = ttk.Button(
            acts, text="Cancel", command=self._on_cancel, state="disabled")
        self.cancel_btn.pack(side="left")

        gate = ttk.LabelFrame(box, text="human gate — nothing lands without Apply")
        gate.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        ttk.Label(gate, text="commit message:").pack(side="left", padx=4)
        self.msg_var = tk.StringVar(value="fix")
        ttk.Entry(gate, textvariable=self.msg_var, width=40).pack(
            side="left", padx=4)
        self.apply_btn = ttk.Button(
            gate, text="Apply", command=self._on_apply, state="disabled")
        self.apply_btn.pack(side="left", padx=4)
        self.discard_btn = ttk.Button(
            gate, text="Discard", command=self._on_discard, state="disabled")
        self.discard_btn.pack(side="left")

        ttk.Label(box, text="gate proof:").grid(row=8, column=0, sticky="w", pady=(8, 0))
        self.proof = scrolledtext.ScrolledText(box, height=7, state="disabled")
        self.proof.grid(row=9, column=0, sticky="nsew")

        ttk.Label(box, text="patch preview:").grid(row=10, column=0, sticky="w", pady=(8, 0))
        self.diff = scrolledtext.ScrolledText(box, height=8, state="disabled")
        self.diff.grid(row=11, column=0, sticky="nsew")

        self.status_var = tk.StringVar(value="ready")
        ttk.Label(self.root, textvariable=self.status_var,
                  relief="sunken", anchor="w").pack(fill="x", padx=8, pady=(4, 0))

        ttk.Label(self.root, text="event log:").pack(fill="x", padx=8, pady=(6, 0))
        self.log = scrolledtext.ScrolledText(self.root, height=6, state="disabled")
        self.log.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)
        box.rowconfigure(9, weight=1)
        box.rowconfigure(11, weight=2)

    def _set_llm_banner(self) -> None:
        cfg = controller.resolve_config()
        key = "key present" if cfg.key_present else "no key (local mode)"
        self.llm_banner.config(
            text=f"LLM: {cfg.model} @ {cfg.url} — {key} (env: HFS_LLM_URL/HFS_LLM_KEY/HFS_LLM_MODEL)")

    # -- actions -----------------------------------------------------------------

    def _browse(self) -> None:
        path = filedialog.askdirectory(parent=self.root)
        if path:
            self.repo_var.set(path)

    def _repo(self) -> Path:
        raw = self.repo_var.get().strip()
        if not raw:
            raise ValueError("pick a target repo first")
        repo = Path(raw).expanduser()
        if not (repo / ".git").exists():
            raise ValueError(f"{repo} is not a git repository (no .git)")
        return repo

    def _run_worker(self, fn) -> None:
        """One worker at a time; buttons reflect state; cancel is cooperative."""
        if self._worker is not None and self._worker.is_alive():
            self._set_status("a job is already running")
            return
        self._cancel.clear()
        self._set_running(True)

        def runner():
            try:
                fn()
            finally:
                self._events.put(("idle", None))

        self._worker = threading.Thread(target=runner, daemon=True)
        self._worker.start()

    def _on_diagnose(self) -> None:
        try:
            repo = self._repo()
        except ValueError as exc:
            self._set_status(str(exc))
            return
        symptom = self.symptom.get("1.0", "end").strip()
        if not symptom:
            self._set_status("describe the bug first")
            return
        suspects = [m.strip() for m in self.modules_var.get().split(",") if m.strip()]

        def job():
            outcome = controller.diagnose_from_symptom(
                repo, symptom, suspects,
                complete_fn=self._complete_fn,
                progress=lambda m: self._events.put(("status", m)),
                cancel=self._cancel,
            )
            self._events.put(("done", outcome))

        self._run_worker(job)

    def _on_verify(self) -> None:
        try:
            repo = self._repo()
        except ValueError as exc:
            self._set_status(str(exc))
            return
        text = self.proposal.get("1.0", "end").strip()
        if not text:
            self._set_status("paste a proposal first")
            return

        def job():
            outcome = controller.diagnose_from_proposal(
                repo, text,
                progress=lambda m: self._events.put(("status", m)),
                cancel=self._cancel,
            )
            self._events.put(("done", outcome))

        self._run_worker(job)

    def _on_cancel(self) -> None:
        self._cancel.set()
        self._set_status("cancelling (finishes current stage)…")

    def _on_apply(self) -> None:
        if self._card is None:
            self._set_status("nothing verified to apply")
            return
        card, repo = self._card, Path(self.repo_var.get().strip())
        message = self.msg_var.get().strip() or "fix"
        self.apply_btn.config(state="disabled")

        def job():
            try:
                pipeline = PatchPipeline(WorktreeVerifier(repo))
                result = pipeline.apply(card, message=message)
                self._events.put(("applied", result))
            except PipelineError as exc:
                self._events.put(("crash", f"apply refused: {exc}"))

        self._run_worker(job)

    def _on_discard(self) -> None:
        self._card = None
        self._gate_state()
        self._set_text(self.proof, "")
        self._set_text(self.diff, "")
        self._set_status("card discarded — nothing was ever landed")

    # -- event loop drain ----------------------------------------------------------

    def _schedule_poll(self) -> None:
        job = self.root.after(POLL_MS, self._poll)
        self._after_jobs.add(job)

    def _poll(self) -> None:
        self._drain_events()
        self._schedule_poll()

    def _drain_events(self) -> None:
        while True:
            try:
                kind, payload = self._events.get_nowait()
            except queue.Empty:
                return
            if kind == "status":
                self._set_status(str(payload))
                self._log_line(str(payload))
            elif kind == "done":
                self._handle_done(payload)
            elif kind == "idle":
                self._set_running(False)
            elif kind == "applied":
                self._handle_applied(payload)
            elif kind == "crash":
                self._set_status(str(payload))
                self._log_line(f"ERROR {payload}")

    def _handle_done(self, outcome: DiagnosisOutcome) -> None:
        if outcome.cancelled:
            self._set_status("cancelled — nothing judged, nothing landed")
            return
        if outcome.error:
            self._set_status(outcome.error)
            self._log_line(f"ERROR {outcome.error}")
            return
        card = outcome.card
        assert card is not None
        if card.verification.ok:
            self._card = card
            self._set_text(self.proof, card.summary())
            self._set_text(self.diff, card.proposal.patch_diff)
            self._set_status(
                f"verified — review the proof, then Apply or Discard "
                f"({card.scope.value} scope)")
        else:
            self._card = None
            self._set_text(self.proof, card.summary())
            self._set_text(
                self.diff,
                f"verification failed at gate '{card.verification.failed_gate}' "
                "— nothing is landable")
            self._set_status(
                f"verification FAILED at '{card.verification.failed_gate}' — "
                "review the proof pane")
        self._gate_state()

    def _handle_applied(self, result) -> None:
        self._card = None
        self._gate_state()
        self._set_status(f"APPLIED: {result.detail}")
        self._log_line(f"APPLIED {result.detail}")

    # -- state helpers ------------------------------------------------------------

    def _gate_state(self) -> None:
        state = "normal" if self._card is not None else "disabled"
        self.apply_btn.config(state=state)
        self.discard_btn.config(state=state)

    def _set_running(self, running: bool) -> None:
        state = "disabled" if running else "normal"
        self.diagnose_btn.config(state=state)
        self.verify_btn.config(state=state)
        self.cancel_btn.config(state="normal" if running else "disabled")

    def _set_status(self, text: str) -> None:
        self.status_var.set(text)

    def _log_line(self, text: str) -> None:
        stamp = time.strftime("%H:%M:%S")
        self.log.config(state="normal")
        self.log.insert("end", f"[{stamp}] {text}\n")
        self.log.see("end")
        self.log.config(state="disabled")

    def _set_text(self, widget: tk.Text, text: str) -> None:
        widget.config(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.config(state="disabled")

    # -- guarded idempotent teardown (skill law: one quit path, no zombies) --------

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._cancel.set()
        for job in list(self._after_jobs):
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self._after_jobs.clear()
        worker = self._worker
        if worker is not None and worker.is_alive():
            worker.join(timeout=2.0)
        if self._owns_root:
            try:
                self.root.destroy()
            except tk.TclError:
                pass

    def run(self) -> None:
        try:
            self.root.mainloop()
        finally:
            self.close()


def main() -> None:
    app = HarnessGui()
    app.run()


if __name__ == "__main__":
    main()
