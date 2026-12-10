"""Tk console for the self-patching pipeline.

Two tabs:
  1. Diagnose — repo row, symptom, suspect modules, pasted proposal,
     actions, human gate, proof/diff/log panes.
  2. Connection — three generator kinds. HTTP presets (Ollama / LM Studio /
     vLLM / llama.cpp / OpenRouter / OpenAI / Groq / DeepSeek / Mistral /
     Together / Custom) speak the OpenAI-compatible protocol handled by
     the stdlib `pipeline.llm` client. CLI presets (Hermes / Codex /
     Claude Code / Gemini / agy-ask / Custom) run an INSTALLED coding
     agent inside a throwaway worktree. ACP presets (Antigravity /
     OpenCode / Custom) speak newline-delimited JSON-RPC 2.0 to an
     installed agent's stdio ACP server (`pipeline.acp`). Generator–Gate
     throughout: the agent is an untrusted generator, the three gates
     judge whatever it emits. No third-party LLM dependency either way.

Skill laws honored here:
- LLM + verification + git + connection probe all run on a background
  thread; the mainloop only drains a queue (cooperative cancel flag).
- every after() job id is tracked and cancelled by the guarded,
  idempotent teardown (_on_close) — no zombies, no stale ticks.
- errors surface to the status line, never a modal traceback dialog.
- the API key is never displayed back after entry and never logged.
"""
from __future__ import annotations

import json
import os
import queue
import shlex
import subprocess
import threading
import time
import tkinter as tk
from tkinter import filedialog, scrolledtext, simpledialog, ttk
from pathlib import Path

from ..pipeline.acp import test_acp_connection
from ..pipeline.corpus import corpus_paths, mark_applied
from ..pipeline.escalation import stage_ticket
from ..pipeline.export_corpus import (DPO_NAME, export_dataset, SFT_NAME,
                                      SUMMARY_NAME)
from ..pipeline.llm import LLMConfig, test_cli_connection, test_connection
from ..pipeline import memory as memory_mod
from ..pipeline.pipeline import PatchPipeline, PipelineError
from ..pipeline.verifier import WorktreeVerifier
from . import controller
from .controller import DiagnosisOutcome
from .settings import PRESETS, LLMSettings, SettingsStore
from .projects import ProjectProfile, ProjectsStore
from . import rag as rag_mod
from .rag import RagConfig, RagConfigStore, RagError
from .factory_tab import (FactoryConfig, FactoryConfigStore, FactoryTabError,
                          inspect_lane, register_escalation, run_tick,
                          set_rung_status)
from ..pipeline.discovery import scan_installed

POLL_MS = 100

# Allowlisted declarative organ actions (r11). Every entry maps to a
# harmless GUI-local operation in HarnessGui._organ_action — clipboard
# or status/event log only. No shell, no eval, no Tcl command strings.
ORGAN_ACTION_NAMES = (
    "clear", "copy", "cut", "log_event", "paste", "refresh_status",
)


class HarnessGui:
    """Owns widgets on `master` (or its own Tk when master is None).

    Does NOT subclass tk.Tk — tests mount it on the session-scoped root,
    real use (`main()`) lets it create one. Borrowed roots are never
    destroyed by teardown.
    """

    def __init__(self, master: tk.Tk | tk.Toplevel | None = None,
                 complete_fn=None, settings_path=None,
                 projects_path=None, rag_path=None) -> None:
        self._owns_root = master is None
        root = master if master is not None else tk.Tk()
        self.root: tk.Tk | tk.Toplevel = root
        root.title("harness_first — self-patching console")
        root.geometry("920x760")

        self._complete_fn = complete_fn
        self._worker: threading.Thread | None = None
        self._cancel = threading.Event()
        self._rag_cancel = threading.Event()
        self._events: queue.Queue = queue.Queue()
        self._card = None          # live, verified DiffCard — the only landable thing
        self._last_outcome: DiagnosisOutcome | None = None  # last judged run (drives Stage ticket)
        self._closed = False
        self._after_jobs: set[str] = set()
        self._mounted_tabs: dict[str, dict] = {}   # tab organ registry
        self._corpus_ref: str | None = None
        self._attached_art: str = ""     # fenced RAG prior art riding along
        self._rag_results: list[dict] = []

        self.store = SettingsStore(settings_path)
        self.store.load()

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True)
        self.tab_diagnose = ttk.Frame(self.notebook)
        self.tab_connection = ttk.Frame(self.notebook)
        self.tab_projects = ttk.Frame(self.notebook)
        self.notebook.add(self.tab_diagnose, text="Diagnose")
        self.notebook.add(self.tab_connection, text="Connection")
        self.notebook.add(self.tab_projects, text="Projects")
        self.tab_rag = self.mount_tab("rag", "Knowledge (RAG)")
        self.tab_factory = self.mount_tab("factory", "Factory")

        self.projects_store = ProjectsStore(projects_path)
        self._active_profile: ProjectProfile | None = None
        self._active_connection_name: str | None = None
        self.pf_conn_combo: ttk.Combobox | None = None
        self.rag_store = RagConfigStore(rag_path)
        self.rag_store.load()

        self._build_diagnose_tab()
        self._build_connection_tab()
        self._build_projects_tab()
        self._build_organ_panel()
        self._build_export_panel()
        self._build_rag_tab()
        self.factory_store = FactoryConfigStore()
        self.factory_store.load()
        self._factory_cancel = threading.Event()
        self._factory_rung_ids: list[str] = []
        self._build_factory_tab()
        self._load_settings_into_widgets()
        self._set_llm_banner()
        self._schedule_poll()

    # -- tab 1: diagnose ---------------------------------------------------------

    def _build_diagnose_tab(self) -> None:
        root = self.tab_diagnose
        top = ttk.Frame(root); top.pack(fill="x", padx=8, pady=(8, 2))
        ttk.Label(top, text="target repo:").pack(side="left")
        self.repo_var = tk.StringVar(value="")
        self.repo_entry = ttk.Entry(top, textvariable=self.repo_var)
        self.repo_entry.pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(top, text="Browse…", command=self._browse).pack(side="left")

        self.llm_banner = ttk.Label(root, foreground="#555")
        self.llm_banner.pack(fill="x", padx=8)
        self.prior_art_label = ttk.Label(root, foreground="#0a6")
        self.prior_art_bar_hidden = True

        box = ttk.Frame(root); box.pack(fill="both", expand=True, padx=8, pady=4)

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
        self.ticket_btn = ttk.Button(
            acts, text="Stage ticket", command=self._on_stage_ticket,
            state="disabled")
        self.ticket_btn.pack(side="left", padx=6)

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

        ttk.Label(box, text="gate proof:").grid(row=9, column=0, sticky="w", pady=(8, 0))
        self.proof = scrolledtext.ScrolledText(box, height=6, state="disabled")
        self.proof.grid(row=10, column=0, sticky="nsew")

        ttk.Label(box, text="patch preview:").grid(row=11, column=0, sticky="w", pady=(8, 0))
        self.diff = scrolledtext.ScrolledText(box, height=7, state="disabled")
        self.diff.grid(row=12, column=0, sticky="nsew")

        self._build_memory_section(box, gate_row=8)

        self.status_var = tk.StringVar(value="ready")
        ttk.Label(root, textvariable=self.status_var,
                  relief="sunken", anchor="w").pack(fill="x", padx=8, pady=(4, 0))

        ttk.Label(root, text="event log:").pack(fill="x", padx=8, pady=(6, 0))
        self.log = scrolledtext.ScrolledText(root, height=5, state="disabled")
        self.log.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        box.columnconfigure(0, weight=1)
        box.rowconfigure(1, weight=1)
        box.rowconfigure(10, weight=1)
        box.rowconfigure(12, weight=2)

    def _build_memory_section(self, box, gate_row: int) -> None:
        """r10 — prior-failures (FTS5 rule memory) panel. Read-only,
        best-effort: the local FTS5 lookup is a sub-millisecond SQLite
        query, so the refresh runs inline and never blocks on I/O."""
        mem = ttk.LabelFrame(box, text="prior failures (FTS5 memory)")
        mem.grid(row=gate_row, column=0, sticky="ew", pady=(6, 0))
        self.memory_status_var = tk.StringVar(value=self._memory_status_text())
        ttk.Label(mem, textvariable=self.memory_status_var,
                  foreground="#555").pack(side="left", padx=4)
        self.memory_check_btn = ttk.Button(
            mem, text="Check memory", command=self._on_check_memory)
        self.memory_check_btn.pack(side="left", padx=4)
        ttk.Label(mem, text="discard reason:").pack(side="left", padx=(10, 0))
        self.discard_reason_var = tk.StringVar()
        ttk.Entry(mem, textvariable=self.discard_reason_var, width=32).pack(
            side="left", padx=4)
        self.memory_preview = scrolledtext.ScrolledText(
            mem, height=3, state="disabled")
        self.memory_preview.pack(fill="x", padx=4, pady=(2, 4))
        self._memory_hits: list[dict] = []

    def _memory_status_text(self) -> str:
        if not memory_mod.enabled():
            return "memory: off"
        try:
            n = memory_mod.RuleMemoryStore().count()
        except Exception:  # noqa: BLE001 — memory must never break the UI
            n = 0
        return f"memory: on ({n} lessons)"

    def _on_check_memory(self) -> None:
        self._refresh_memory_preview()

    def _refresh_memory_preview(self) -> None:
        """Refresh the status badge and the matching-lesson preview from
        the current symptom text. Best-effort end to end."""
        self.memory_status_var.set(self._memory_status_text())
        if not memory_mod.enabled():
            self._memory_hits = []
            self._set_text(self.memory_preview,
                           "memory is off (HFS_MEMORY=0) — nothing recorded")
            return
        query = self.symptom.get("1.0", "end").strip()
        try:
            hits = memory_mod.RuleMemoryStore().search(query, limit=3)
        except Exception:  # noqa: BLE001 — memory must never break the UI
            hits = []
        self._memory_hits = hits
        if not hits:
            self._set_text(self.memory_preview, "no matching prior failures")
            return
        lines = [f"- [{h['source']}|gate={h['failed_gate']}] {h['lesson']}"
                 for h in hits]
        self._set_text(self.memory_preview, "\n".join(lines))

    # -- tab 2: connection -------------------------------------------------------

    def _build_connection_tab(self) -> None:
        f = ttk.Frame(self.tab_connection)
        f.pack(fill="both", expand=True, padx=12, pady=12)

        ttk.Label(f, text="provider preset:").grid(row=0, column=0, sticky="w")
        self.provider_combo = ttk.Combobox(
            f, values=list(PRESETS), state="readonly", width=28)
        self.provider_combo.grid(row=0, column=1, sticky="w", padx=6)
        self.provider_combo.bind("<<ComboboxSelected>>", self._on_preset)

        ttk.Label(f, text="base URL:").grid(row=1, column=0, sticky="w", pady=(6, 0))
        self.url_var = tk.StringVar()
        self.url_entry = ttk.Entry(f, textvariable=self.url_var, width=52)
        self.url_entry.grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 0))

        ttk.Label(f, text="model:").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.model_var = tk.StringVar()
        self.model_entry = ttk.Entry(f, textvariable=self.model_var, width=52)
        self.model_entry.grid(row=2, column=1, sticky="ew", padx=6, pady=(6, 0))

        ttk.Label(f, text="command template:").grid(
            row=3, column=0, sticky="w", pady=(6, 0))
        self.command_var = tk.StringVar()
        self.command_entry = ttk.Entry(
            f, textvariable=self.command_var, width=52)
        self.command_entry.grid(row=3, column=1, sticky="ew", padx=6, pady=(6, 0))

        ttk.Label(f, text="API key:").grid(row=4, column=0, sticky="w", pady=(6, 0))
        self.key_entry = ttk.Entry(f, show="•", width=52)
        self.key_entry.grid(row=4, column=1, sticky="ew", padx=6, pady=(6, 0))
        self.key_state_label = ttk.Label(f, foreground="#555")
        self.key_state_label.grid(row=5, column=1, sticky="w", padx=6)

        self.remember_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            f, text="remember key on disk (settings file chmod 600 — "
                    "leave OFF for shared machines)",
            variable=self.remember_var).grid(
            row=6, column=1, sticky="w", padx=6, pady=(8, 0))

        btns = ttk.Frame(f); btns.grid(row=7, column=1, sticky="w", pady=(12, 0))
        self.test_btn = ttk.Button(
            btns, text="Test connection", command=self._on_test_connection)
        self.test_btn.pack(side="left")
        self.save_btn = ttk.Button(
            btns, text="Save connection", command=self._on_save_settings)
        self.save_btn.pack(side="left", padx=8)
        self.scan_btn = ttk.Button(
            btns, text="Scan installed harnesses",
            command=self._on_scan_harnesses)
        self.scan_btn.pack(side="left")

        self.discovered_label = ttk.Label(f, foreground="#555",
                                          wraplength=640, justify="left")
        self.discovered_label.grid(row=8, column=0, columnspan=2,
                                   sticky="w", padx=6, pady=(8, 0))

        hint = ttk.Label(
            f, foreground="#555", justify="left", wraplength=640, text=(
                "HTTP presets speak the OpenAI-compatible protocol — Ollama, "
                "LM Studio, vLLM, llama.cpp-server, OpenAI, OpenRouter, Groq, "
                "DeepSeek, Mistral and Together all work with the same stdlib "
                "client. CLI presets run an installed coding agent (its cwd is "
                "a throwaway worktree; it cannot touch your repo until you "
                "click Apply). {prompt} = prompt as argument; without it the "
                "prompt is piped on stdin. Env vars (HFS_LLM_URL / HFS_LLM_KEY "
                "/ HFS_LLM_MODEL / HFS_LLM_COMMAND) are honored when fields "
                "are left at defaults. The key is masked, never logged, and "
                "only written to disk if you check the box above."))
        hint.grid(row=9, column=0, columnspan=2, sticky="w", pady=(16, 0))

        ttk.Label(f, text="named connections:").grid(
            row=10, column=0, sticky="w", pady=(14, 0))
        self.conn_combo = ttk.Combobox(f, values=[], state="readonly",
                                       width=28)
        self.conn_combo.grid(row=10, column=1, sticky="w", padx=6,
                             pady=(14, 0))
        conn_btns = ttk.Frame(f)
        conn_btns.grid(row=11, column=1, sticky="w", pady=(4, 0))
        ttk.Button(conn_btns, text="Save current as…",
                   command=self._on_connection_save_as).pack(side="left")
        ttk.Button(conn_btns, text="Apply selected",
                   command=self._on_connection_apply).pack(side="left",
                                                           padx=6)
        ttk.Button(conn_btns, text="Delete selected",
                   command=self._on_connection_delete).pack(side="left")
        self.conn_hint = ttk.Label(
            f, foreground="#555", justify="left", wraplength=640, text=(
                "Named connections store routing only (kind / URL / model / "
                "command) — never an API key. Projects bind one by name, so "
                "switching projects switches generators automatically."))
        self.conn_hint.grid(row=12, column=0, columnspan=2, sticky="w",
                            padx=6, pady=(8, 0))

        f.columnconfigure(1, weight=1)
        self._refresh_connection_combo()

    # -- named connections ---------------------------------------------------

    def _refresh_connection_combo(self) -> None:
        names = sorted(self.store.connections)
        self.conn_combo["values"] = names
        if self.conn_combo.get() not in names:
            self.conn_combo.set(names[0] if names else "")
        # the Projects form's binding picker shares the same name space
        if self.pf_conn_combo is not None:
            self.pf_conn_combo["values"] = [""] + names

    def _on_connection_save_as(self) -> None:
        name = simpledialog.askstring(
            "Named connection", "connection name:", parent=self.root)
        if not name or not name.strip():
            return
        self.store.upsert_connection(
            name.strip(), kind=self._current_kind(),
            url=self.url_var.get().strip(),
            model=self.model_var.get().strip(),
            command=self.command_var.get().strip())
        self._persist_settings_quietly()
        self._refresh_connection_combo()
        self.conn_combo.set(name.strip())
        self._set_status(f"named connection '{name.strip()}' saved")

    def _preset_for_kind(self, kind: str) -> str:
        """The provider combo is preset-keyed; map a stored kind onto its
        Custom* preset so named-connection applies light the right form."""
        return {"cli": "Custom CLI", "acp": "Custom ACP"}.get(kind, "Custom")

    def _on_connection_apply(self) -> None:
        name = self.conn_combo.get().strip()
        snap = self.store.connection(name)
        if not snap:
            self._set_status("select a named connection first")
            return
        self._active_connection_name = name
        self.provider_combo.set(self._preset_for_kind(snap.get("kind", "http")))
        self.url_var.set(snap.get("url", ""))
        self.model_var.set(snap.get("model", ""))
        self.command_var.set(snap.get("command", ""))
        self._apply_kind_state()
        self._set_llm_banner()
        self._set_status(f"applied named connection '{name}'")

    def _on_connection_delete(self) -> None:
        name = self.conn_combo.get().strip()
        if not name:
            self._set_status("select a named connection first")
            return
        self.store.delete_connection(name)
        if self._active_connection_name == name:
            self._active_connection_name = None
        self._persist_settings_quietly()
        self._refresh_connection_combo()
        self._set_status(f"deleted named connection '{name}'")

    def _persist_settings_quietly(self) -> None:
        try:
            self.store.save(self.store.settings)
        except OSError as exc:
            self._set_status(f"could not save settings: {exc}")

    def _apply_named_connection(self, name: str) -> bool:
        """Switch the active generator to a named connection (project
        binding). Returns False when the name is unknown."""
        snap = self.store.connection(name)
        if not snap:
            return False
        self._active_connection_name = name
        self.provider_combo.set(self._preset_for_kind(snap.get("kind", "http")))
        self.url_var.set(snap.get("url", ""))
        self.model_var.set(snap.get("model", ""))
        self.command_var.set(snap.get("command", ""))
        self._apply_kind_state()
        self._set_llm_banner()
        return True

    def _on_preset(self, _event=None) -> None:
        preset = PRESETS.get(self.provider_combo.get())
        if preset:
            self.url_var.set(preset.get("url", ""))
            if preset.get("model"):
                self.model_var.set(preset.get("model", ""))
            self.command_var.set(preset.get("command", ""))
            self._apply_kind_state()
            self._set_llm_banner()

    def _current_kind(self) -> str:
        preset = PRESETS.get(self.provider_combo.get())
        return (preset or {}).get("kind", "http")

    def _apply_kind_state(self) -> None:
        # acp behaves like cli in the form: command entry live, URL /
        # model / API key disabled (the ACP agent is local, tokenless)
        stateful = self._current_kind() in ("cli", "acp")
        state = "disabled" if stateful else "normal"
        self.url_entry.config(state=state)
        self.model_entry.config(state=state)
        self.key_entry.config(state=state)
        self.command_entry.config(state="normal" if stateful else "disabled")

    def _load_settings_into_widgets(self) -> None:
        s = self.store.settings
        self.provider_combo.set(s.provider)
        self.url_var.set(s.url)
        self.model_var.set(s.model)
        self.command_var.set(s.command)
        self.remember_var.set(s.remember_key)
        self._apply_kind_state()
        # the key is never echoed back into the entry
        if s.remember_key and s.saved_key:
            self.key_state_label.config(text="a key is saved on disk")
        elif s.remember_key:
            self.key_state_label.config(text="remember ON, but no key saved yet")

    def _current_config(self) -> LLMConfig:
        kind = self._current_kind()
        if kind in ("cli", "acp"):
            argv0 = (self.command_var.get().strip().split() or ["cli"])[0]
            return LLMConfig(url="", model=argv0, key_present=False,
                             command=self.command_var.get().strip(),
                             transport=kind)
        return LLMConfig(
            url=self.url_var.get().strip() or "http://localhost:11434/v1",
            model=self.model_var.get().strip() or "qwen2.5-coder:14b-64k",
            key_present=bool(self._session_key()),
        )

    def _session_key(self) -> str | None:
        """Typed key wins; then the opted-in saved key. Env remains the
        fallback inside pipeline.llm.complete when this returns None."""
        typed = self.key_entry.get().strip()
        if typed:
            return typed
        s = self.store.settings
        if s.remember_key and s.saved_key:
            return s.saved_key
        return None

    def _on_test_connection(self) -> None:
        kind = self._current_kind()
        if kind == "cli":
            command = self.command_var.get().strip()

            def job():
                ok, detail = test_cli_connection(command)
                self._events.put(("tested", (ok, detail)))

        elif kind == "acp":
            command = self.command_var.get().strip()

            def job():
                ok, detail = test_acp_connection(command)
                self._events.put(("tested", (ok, detail)))

        else:
            cfg = self._current_config()
            key = self._session_key()

            def job():
                ok, detail = test_connection(cfg, key)
                self._events.put(("tested", (ok, detail)))

        self._run_worker(job)

    def _on_scan_harnesses(self) -> None:
        def job():
            results = scan_installed()
            self._events.put(("scanned", results))

        self._run_worker(job)

    def _bind_discovered(self, results: list[dict]) -> None:
        """Bind absolute paths into CLI preset command templates — a
        desktop-launched GUI can't rely on PATH, and absolute paths keep
        the saved command working from any launcher."""
        if not results:
            self.discovered_label.config(
                text="no installed harnesses found (checked PATH, "
                     "~/.local/bin, ~/.nvm/*/bin, …)")
            return
        by_name = {r["name"]: r["path"] for r in results}
        flags = {"hermes": ["-z", "{prompt}"], "codex": ["exec", "{prompt}"],
                 "claude": ["-p", "{prompt}"], "gemini": ["-p", "{prompt}"]}
        lines = []
        for name, path in by_name.items():
            if name == "agy-ask":
                PRESETS["agy-ask (CLI)"]["command"] = path
            elif name in flags:
                key = {"hermes": "Hermes (CLI)", "codex": "Codex (CLI)",
                       "claude": "Claude Code (CLI)",
                       "gemini": "Gemini (CLI)"}[name]
                PRESETS[key]["command"] = " ".join([path] + flags[name])
        for preset_name in ("Hermes (CLI)", "Codex (CLI)",
                            "Claude Code (CLI)", "Gemini (CLI)",
                            "agy-ask (CLI)"):
            cmd = PRESETS[preset_name]["command"]
            if cmd:
                lines.append(f"{preset_name.replace(' (CLI)', '')}: {cmd}")
        self.discovered_label.config(text="installed: " + "  |  ".join(lines))
        # live-update the visible command field if a CLI preset is selected
        current = PRESETS.get(self.provider_combo.get())
        if current and current.get("kind") == "cli":
            self.command_var.set(current.get("command", ""))

    def _on_save_settings(self) -> None:
        typed = self.key_entry.get().strip()
        remember = bool(self.remember_var.get())
        if typed and not remember:
            self._set_status("key typed but remember is OFF — "
                             "it will be used this session only")
        s = LLMSettings(
            provider=self.provider_combo.get() or "Custom",
            url=self.url_var.get().strip(),
            model=self.model_var.get().strip(),
            remember_key=remember,
            saved_key=typed if remember else self.store.settings.saved_key,
            kind=self._current_kind(),
            command=self.command_var.get().strip(),
        )
        try:
            self.store.save(s)
        except OSError as exc:
            self._set_status(f"could not save settings: {exc}")
            return
        self._set_llm_banner()
        self._set_status(f"connection saved to {self.store.path}")

    def _set_llm_banner(self) -> None:
        named = (f" [named: {self._active_connection_name}]"
                 if self._active_connection_name else "")
        kind = self._current_kind()
        if kind in ("cli", "acp"):
            label = "ACP generator" if kind == "acp" else "CLI generator"
            self.llm_banner.config(
                text=f"LLM: {self._current_config().model} ({label} — "
                     f"judged by the gates){named}")
            return
        cfg = self._current_config()
        key = self._session_key()
        key_desc = "key set (session)" if key else "no key (local mode)"
        self.llm_banner.config(
            text=f"LLM: {cfg.model} @ {cfg.url} — {key_desc}{named}")

    # -- tab 3: projects ---------------------------------------------------------

    def _build_projects_tab(self) -> None:
        f = ttk.Frame(self.tab_projects)
        f.pack(fill="both", expand=True, padx=12, pady=12)

        top = ttk.Frame(f)
        top.pack(fill="x")
        ttk.Label(top, text="saved projects:").pack(side="left")
        self.projects_list = tk.Listbox(top, height=5, exportselection=False)
        self.projects_list.pack(side="left", fill="x", expand=True, padx=6)
        self.projects_list.bind("<<ListboxSelect>>",
                                self._on_profile_selected)

        form = ttk.LabelFrame(f, text="profile")
        form.pack(fill="x", pady=6)
        self.pf_name_var = tk.StringVar()
        self.pf_repo_var = tk.StringVar()
        self.pf_suspects_var = tk.StringVar()
        self.pf_test_args_var = tk.StringVar(value="tests")
        self.pf_python_var = tk.StringVar()
        self.pf_launch_var = tk.StringVar()
        self.pf_timeout_var = tk.StringVar(value="120")
        self.pf_conn_var = tk.StringVar(value="")
        self.pf_display_var = tk.BooleanVar(value=False)
        self.pf_runner_var = tk.StringVar(value="pytest")
        self.pf_verify_var = tk.StringVar()
        self.pf_cargo_var = tk.StringVar()
        rows = [
            ("name:", self.pf_name_var),
            ("repo path:", self.pf_repo_var),
            ("suspects (repo-relative, comma-separated):", self.pf_suspects_var),
            ("suite targets (comma-separated):", self.pf_test_args_var),
            ("python ('' = <repo>/.venv/bin/python):", self.pf_python_var),
            ("launch command:", self.pf_launch_var),
            ("per-gate timeout (seconds):", self.pf_timeout_var),
            ("verify command (custom runner argv):", self.pf_verify_var),
            ("shared CARGO_TARGET_DIR (cargo runner):", self.pf_cargo_var),
        ]
        for i, (label, var) in enumerate(rows):
            ttk.Label(form, text=label).grid(row=i, column=0, sticky="w",
                                             pady=2)
            ttk.Entry(form, textvariable=var, width=60).grid(
                row=i, column=1, sticky="ew", padx=6)
        ttk.Label(form, text="verifier runner:").grid(
            row=len(rows), column=0, sticky="w", pady=2)
        ttk.Combobox(
            form, textvariable=self.pf_runner_var,
            values=["pytest", "cargo", "custom"], state="readonly",
            width=12).grid(row=len(rows), column=1, sticky="w", padx=6)
        extra_row = len(rows) + 1
        ttk.Checkbutton(
            form, text="pass DISPLAY into gated tests (GUI projects)",
            variable=self.pf_display_var).grid(row=extra_row, columnspan=2,
                                               sticky="w", pady=2)
        ttk.Label(form, text="bound connection ('' = default):").grid(
            row=extra_row + 1, column=0, sticky="w", pady=2)
        self.pf_conn_combo = ttk.Combobox(
            form, textvariable=self.pf_conn_var, values=[""],
            state="readonly", width=28)
        self.pf_conn_combo.grid(row=extra_row + 1, column=1, sticky="w",
                                padx=6)
        form.columnconfigure(1, weight=1)

        btns = ttk.Frame(f)
        btns.pack(fill="x", pady=6)
        ttk.Button(btns, text="Save profile",
                   command=self._on_profile_save).pack(side="left")
        ttk.Button(btns, text="Delete selected",
                   command=self._on_profile_delete).pack(side="left", padx=6)
        ttk.Button(btns, text="Use for Diagnose",
                   command=self._on_profile_use).pack(side="left")
        ttk.Button(btns, text="Launch app",
                   command=self._on_profile_launch).pack(side="left", padx=6)

        ttk.Label(f, foreground="#555", justify="left", text=(
            "Profiles live in ~/.config/harness_first/projects.json (0600) —\n"
            "never in this public repo. 'Use for Diagnose' fills the\n"
            "Diagnose tab; suspect paths must be repo-relative (e.g.\n"
            "src/<pkg>/module.py). Suite targets become Gate 3 (SUITE).\n"
            "The gates auto-use <repo>/.venv/bin/python and always shadow\n"
            "the worktree over editable installs via PYTHONPATH."
        )).pack(fill="x", pady=(8, 0))

        self._refresh_profiles()
        self._refresh_connection_combo()

    # -- projects tab: declarative organ gallery & live hot-swap editor (r11) ------
    #
    # The r8 declarative engine driven from the GUI itself: pick a
    # starter template, edit its JSON, Mount / Hot-Swap Live with zero
    # restart, Unmount clean. Specs carry only action NAMES resolved
    # against ORGAN_ACTION_NAMES — no shell/eval authority anywhere.

    def _build_organ_panel(self) -> None:
        from .declarative import STARTER_SPECS

        panel = ttk.LabelFrame(self.tab_projects,
                               text="declarative organs")
        panel.pack(fill="x", padx=12, pady=(0, 12))

        row = ttk.Frame(panel)
        row.pack(fill="x", padx=6, pady=(6, 2))
        ttk.Label(row, text="starter template:").pack(side="left")
        self.organ_template_var = tk.StringVar(
            value=next(iter(STARTER_SPECS)))
        self.organ_template_combo = ttk.Combobox(
            row, textvariable=self.organ_template_var,
            values=list(STARTER_SPECS), state="readonly", width=24)
        self.organ_template_combo.pack(side="left", padx=6)
        self.organ_template_combo.bind("<<ComboboxSelected>>",
                                       self._organ_load_template)
        ttk.Label(row, text="organ key:").pack(side="left", padx=(12, 0))
        self.organ_key_var = tk.StringVar(value="demo_organ")
        ttk.Entry(row, textvariable=self.organ_key_var,
                  width=16).pack(side="left", padx=6)

        ttk.Label(panel, text="JSON spec (edit, then Mount / "
                              "Hot-Swap Live):").pack(
            anchor="w", padx=6)
        self.organ_spec_text = tk.Text(panel, width=64, height=10)
        self.organ_spec_text.pack(fill="x", padx=6, pady=2)

        btns = ttk.Frame(panel)
        btns.pack(fill="x", padx=6, pady=(2, 4))
        self.organ_mount_btn = ttk.Button(
            btns, text="Mount / Hot-Swap Live", command=self._organ_mount)
        self.organ_mount_btn.pack(side="left")
        self.organ_unmount_btn = ttk.Button(
            btns, text="Unmount", command=self._organ_unmount)
        self.organ_unmount_btn.pack(side="left", padx=6)
        self.organ_status_var = tk.StringVar(value="organs: none mounted")
        ttk.Label(panel, textvariable=self.organ_status_var).pack(
            anchor="w", padx=6, pady=(0, 6))

        self._organ_load_template()

    def _organ_load_template(self, _event=None) -> None:
        """Combobox selection -> pretty-printed starter JSON in the editor."""
        from .declarative import STARTER_SPECS

        name = self.organ_template_var.get().strip()
        spec = STARTER_SPECS.get(name)
        if spec is None:
            self._set_organ_status(f"organ error: unknown template {name!r}")
            return
        self.organ_spec_text.delete("1.0", "end")
        self.organ_spec_text.insert("1.0", json.dumps(spec, indent=2))
        self._set_organ_status("template loaded — pick an organ key, "
                               "then Mount / Hot-Swap Live")

    def _set_organ_status(self, text: str) -> None:
        self.organ_status_var.set(text)

    def organ_actions(self, key: str) -> dict:
        """Allowlisted host actions bound to organ `key`. Every action is
        a harmless GUI-local operation (clipboard or status/event log);
        a spec can only reference these NAMES, never carry code."""
        return {name: (lambda k=key, n=name: self._organ_action(k, n))
                for name in ORGAN_ACTION_NAMES}

    def _organ_text_widget(self, surface):
        named = surface.named.get("notes")
        if named is not None and int(named.winfo_exists()):
            return named
        for widget in surface.widgets:
            if isinstance(widget, tk.Text) and int(widget.winfo_exists()):
                return widget
        return None

    def _organ_action(self, key: str, name: str) -> None:
        info = self._mounted_tabs.get(key)
        surface = info.get("surface") if info else None
        if name == "log_event":
            self._log_line(f"organ[{key}]: event logged "
                           "(declarative action)")
            self._set_organ_status(f"organ[{key}]: event logged")
            return
        if name == "refresh_status":
            count = len(surface.widgets) if surface else 0
            alive = bool(surface.alive) if surface else False
            self._set_organ_status(
                f"organ[{key}]: {count} widgets, alive={alive}")
            return
        if surface is None:
            self._set_organ_status(f"organ[{key}]: not mounted")
            return
        text_widget = self._organ_text_widget(surface)
        if name == "copy":
            if text_widget is None:
                self._set_organ_status(
                    f"organ[{key}]: no text widget to copy")
                return
            self.root.clipboard_clear()
            self.root.clipboard_append(
                text_widget.get("1.0", "end").rstrip("\n"))
            self._set_organ_status(f"organ[{key}]: copied to clipboard")
        elif name == "cut":
            if text_widget is None:
                self._set_organ_status(
                    f"organ[{key}]: no text widget to cut")
                return
            self.root.clipboard_clear()
            self.root.clipboard_append(
                text_widget.get("1.0", "end").rstrip("\n"))
            text_widget.delete("1.0", "end")
            self._set_organ_status(f"organ[{key}]: cut to clipboard")
        elif name == "paste":
            try:
                blob = self.root.clipboard_get()
            except tk.TclError:
                self._set_organ_status(f"organ[{key}]: clipboard is empty")
                return
            if text_widget is None:
                self._set_organ_status(
                    f"organ[{key}]: no text widget to paste into")
                return
            text_widget.insert("end", blob)
            self._set_organ_status(f"organ[{key}]: pasted from clipboard")
        elif name == "clear":
            for widget in surface.widgets:
                if not int(widget.winfo_exists()):
                    continue
                if isinstance(widget, tk.Text):
                    widget.delete("1.0", "end")
                elif isinstance(widget, ttk.Entry):
                    widget.delete(0, "end")
            self._set_organ_status(f"organ[{key}]: cleared")

    def _organ_mount(self) -> None:
        from .declarative import DeclarativeSchemaError, load_spec

        key = self.organ_key_var.get().strip() or "demo_organ"
        text = self.organ_spec_text.get("1.0", "end").strip()
        try:
            spec = load_spec(text)
            actions = self.organ_actions(key)
            if key in self._mounted_tabs:
                self.update_declarative_tab(key, spec, actions)
                self._set_organ_status(
                    f"organ[{key}]: hot-swapped live — no restart")
            else:
                self.mount_declarative_tab(key, spec, actions)
                self._set_organ_status(
                    f"organ[{key}]: mounted — zero restart")
        except (DeclarativeSchemaError, ValueError) as exc:
            # validate-then-render: rejected specs leave the previous
            # surface and tab layout untouched (zero orphans).
            self._set_organ_status(f"organ error: {exc}")
            return
        info = self._mounted_tabs.get(key)
        if info is not None:
            try:
                self.notebook.select(info["frame"])
            except tk.TclError:
                pass

    def _organ_unmount(self) -> None:
        key = self.organ_key_var.get().strip() or "demo_organ"
        if key not in self._mounted_tabs:
            self._set_organ_status(f"organ[{key}]: not mounted")
            return
        self.unmount_tab(key)
        self._set_organ_status(
            f"organ[{key}]: unmounted — widgets destroyed")

    # -- projects tab: training corpus export (r12) --------------------------------
    #
    # One-click distillation export over pipeline.export_corpus: the
    # heavy work (corpus parse + dedup + redaction audit) runs on the
    # background worker thread; the mainloop only drains the queue.

    def _build_export_panel(self) -> None:
        acc, rej = corpus_paths()
        panel = ttk.LabelFrame(self.tab_projects,
                               text="training corpus export")
        panel.pack(fill="x", padx=12, pady=(0, 12))

        ttk.Label(panel, foreground="#555", text=(
            f"corpus: {acc} + {rej}")).pack(
            anchor="w", padx=6, pady=(4, 0))

        row = ttk.Frame(panel)
        row.pack(fill="x", padx=6, pady=4)
        ttk.Label(row, text="output dir:").pack(side="left")
        self.export_out_var = tk.StringVar(value="")
        ttk.Entry(row, textvariable=self.export_out_var,
                  width=44).pack(side="left", fill="x", expand=True, padx=6)
        ttk.Button(row, text="Browse…",
                   command=self._on_export_browse).pack(side="left")

        self.export_applied_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            panel, text="applied only (restrict SFT to human-applied records)",
            variable=self.export_applied_var).pack(anchor="w", padx=6)

        btns = ttk.Frame(panel)
        btns.pack(fill="x", padx=6, pady=(2, 2))
        self.export_btn = ttk.Button(btns, text="Export SFT/DPO",
                                     command=self._on_export_corpus)
        self.export_btn.pack(side="left")

        self.export_summary_var = tk.StringVar(value="export: no runs yet")
        ttk.Label(panel, foreground="#555", justify="left",
                  textvariable=self.export_summary_var).pack(
            anchor="w", padx=6, pady=(0, 6))

    def _on_export_browse(self) -> None:
        path = filedialog.askdirectory(parent=self.root)
        if path:
            self.export_out_var.set(path)

    def _on_export_corpus(self) -> None:
        out_dir = self.export_out_var.get().strip()
        if not out_dir:
            self._set_status("export: set an output directory first")
            return
        accepted, rejected = corpus_paths()
        applied_only = bool(self.export_applied_var.get())
        self._export_out_dir = out_dir

        def job():
            try:
                summary = export_dataset(accepted, rejected, out_dir,
                                         applied_only=applied_only)
                self._events.put(("exported", summary))
            except OSError as exc:
                self._events.put(("crash", f"export failed: {exc}"))

        self._run_worker(job)

    def _handle_exported(self, summary) -> None:
        out_dir = getattr(self, "_export_out_dir", "")
        files = f"{SFT_NAME} {DPO_NAME} {SUMMARY_NAME} (chmod 0600)"
        self.export_summary_var.set(
            f"sft_records={summary.sft_records} "
            f"dpo_pairs={summary.dpo_pairs} "
            f"scrubbed_count={summary.scrubbed_count} "
            f"parse_warnings={summary.parse_warnings} "
            f"-> {out_dir} [{files}]")
        self._set_status(
            f"exported corpus -> {out_dir}: sft_records="
            f"{summary.sft_records} dpo_pairs={summary.dpo_pairs} "
            f"scrubbed_count={summary.scrubbed_count}")
        self._log_line(f"EXPORT {out_dir}")

    def _refresh_profiles(self) -> None:
        self._profiles = self.projects_store.load()
        self.projects_list.delete(0, "end")
        for p in self._profiles:
            self.projects_list.insert("end", f"{p.name}  —  {p.repo}")
        if self._active_profile is not None:
            names = [p.name for p in self._profiles]
            if self._active_profile.name not in names:
                self._active_profile = None

    def _on_profile_selected(self, _event=None) -> None:
        sel = self.projects_list.curselection()
        if not sel:
            return
        p = self._profiles[sel[0]]
        self.pf_name_var.set(p.name)
        self.pf_repo_var.set(p.repo)
        self.pf_suspects_var.set(", ".join(p.suspects))
        self.pf_test_args_var.set(", ".join(p.test_args))
        self.pf_python_var.set(p.python)
        self.pf_launch_var.set(p.launch_cmd)
        self.pf_display_var.set(p.pass_display)
        self.pf_timeout_var.set(str(int(p.timeout_s)))
        self.pf_conn_var.set(p.connection)
        self.pf_runner_var.set(p.runner)
        self.pf_verify_var.set(p.verify_cmd)
        self.pf_cargo_var.set(p.cargo_target_dir)

    def _profile_from_form(self) -> ProjectProfile | None:
        name = self.pf_name_var.get().strip()
        repo = self.pf_repo_var.get().strip()
        if not name or not repo:
            self._set_status("profile needs at least a name and repo path")
            return None
        split = lambda v: [x.strip() for x in v.split(",") if x.strip()]
        try:
            timeout_s = float(self.pf_timeout_var.get() or 120)
        except ValueError:
            timeout_s = 120.0
        return ProjectProfile(
            name=name, repo=repo,
            suspects=split(self.pf_suspects_var.get()),
            test_args=split(self.pf_test_args_var.get()) or ["tests"],
            python=self.pf_python_var.get().strip(),
            pass_display=bool(self.pf_display_var.get()),
            launch_cmd=self.pf_launch_var.get().strip(),
            timeout_s=timeout_s,
            connection=self.pf_conn_var.get().strip(),
            runner=self.pf_runner_var.get().strip() or "pytest",
            verify_cmd=self.pf_verify_var.get().strip(),
            cargo_target_dir=self.pf_cargo_var.get().strip(),
        )

    def _on_profile_save(self) -> None:
        profile = self._profile_from_form()
        if profile is None:
            return
        profiles = [p for p in self.projects_store.load()
                    if p.name != profile.name]
        profiles.append(profile)
        try:
            self.projects_store.save(profiles)
        except OSError as exc:
            self._set_status(f"ERROR saving profile: {exc}")
            return
        self._refresh_profiles()
        self._set_status(f"saved profile '{profile.name}'")

    def _on_profile_delete(self) -> None:
        sel = self.projects_list.curselection()
        if not sel:
            self._set_status("select a project first")
            return
        victim = self._profiles[sel[0]]
        profiles = [p for p in self.projects_store.load()
                    if p.name != victim.name]
        self.projects_store.save(profiles)
        self._refresh_profiles()
        self._set_status(f"deleted profile '{victim.name}'")

    def _on_profile_use(self) -> None:
        sel = self.projects_list.curselection()
        if sel:
            profile = self._profiles[sel[0]]
        else:
            profile = self._profile_from_form()
        if profile is None:
            return
        self._active_profile = profile
        self.repo_var.set(str(profile.expanded_repo()))
        self.modules_var.set(", ".join(profile.suspects))
        bind_note = ""
        if profile.connection:
            if self._apply_named_connection(profile.connection):
                bind_note = f", bound to '{profile.connection}'"
            else:
                bind_note = (f", WARNING: bound connection "
                             f"'{profile.connection}' not found in "
                             f"llm_settings.json")
        self.notebook.select(self.tab_diagnose)
        extra = ", pass_display" if profile.pass_display else ""
        self._set_status(f"profile '{profile.name}' active"
                         f" (suite: {', '.join(profile.test_args)}{extra}"
                         f"{bind_note})")

    def _on_profile_launch(self) -> None:
        sel = self.projects_list.curselection()
        profile = (self._profiles[sel[0]] if sel
                   else self._active_profile)
        if profile is None or not profile.launch_cmd.strip():
            self._set_status("select a project with a launch command first")
            return
        try:
            cmd = shlex.split(os.path.expanduser(profile.launch_cmd))
            subprocess.Popen(
                cmd, cwd=str(profile.expanded_repo()),
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True)
            self._set_status(f"launched: {profile.launch_cmd}")
        except (OSError, ValueError) as exc:
            self._set_status(f"ERROR launching: {exc}")

    # -- tab 4: knowledge (RAG) --------------------------------------------------

    def _build_rag_tab(self) -> None:
        f = ttk.Frame(self.tab_rag)
        f.pack(fill="both", expand=True, padx=12, pady=12)

        cfgf = ttk.LabelFrame(f, text="config (~/.config/harness_first/rag.json, 0600)")
        cfgf.pack(fill="x")
        self.rag_db_var = tk.StringVar(value=self.rag_store.config.db_path)
        self.rag_query_var = tk.StringVar(value=self.rag_store.config.query_cmd)
        self.rag_update_var = tk.StringVar(value=self.rag_store.config.update_cmd)
        self.rag_cpu_var = tk.BooleanVar(value=self.rag_store.config.cpu_only)
        rows = [
            ("db path (read-only access):", self.rag_db_var),
            ("query command (query.py --json):", self.rag_query_var),
            ("update command (optional):", self.rag_update_var),
        ]
        for i, (label, var) in enumerate(rows):
            ttk.Label(cfgf, text=label).grid(row=i, column=0, sticky="w", pady=2)
            ttk.Entry(cfgf, textvariable=var, width=64).grid(
                row=i, column=1, sticky="ew", padx=6)
        ttk.Checkbutton(
            cfgf, text="CPU-only queries (CUDA_VISIBLE_DEVICES=\"\" — "
                       "never collide with GPU workloads)",
            variable=self.rag_cpu_var).grid(row=3, columnspan=2, sticky="w", pady=2)
        cfg_btns = ttk.Frame(cfgf)
        cfg_btns.grid(row=4, columnspan=2, sticky="w", pady=(4, 2))
        ttk.Button(cfg_btns, text="Save config",
                   command=self._on_rag_save_config).pack(side="left")
        ttk.Button(cfg_btns, text="Reload config",
                   command=self._on_rag_reload_config).pack(side="left", padx=6)
        ttk.Button(cfg_btns, text="DB status",
                   command=self._on_rag_status).pack(side="left")
        self.rag_status_var = tk.StringVar(value="no db loaded")
        ttk.Label(cfgf, textvariable=self.rag_status_var,
                  foreground="#555", justify="left", wraplength=640).grid(
            row=5, columnspan=2, sticky="w", pady=(2, 4))
        cfgf.columnconfigure(1, weight=1)

        sf = ttk.LabelFrame(f, text="semantic search (background thread — never blocks the UI)")
        sf.pack(fill="x", pady=6)
        ttk.Label(sf, text="query:").grid(row=0, column=0, sticky="w", pady=2)
        self.rag_q_var = tk.StringVar()
        ttk.Entry(sf, textvariable=self.rag_q_var, width=52).grid(
            row=0, column=1, sticky="ew", padx=6)
        ttk.Label(sf, text="domain:").grid(row=1, column=0, sticky="w")
        self.rag_domain_var = tk.StringVar(value="")
        self.rag_domain_combo = ttk.Combobox(
            sf, textvariable=self.rag_domain_var, values=[""], width=22)
        self.rag_domain_combo.grid(row=1, column=1, sticky="w", padx=6)
        ttk.Label(sf, text="maturity:").grid(row=2, column=0, sticky="w")
        self.rag_maturity_var = tk.StringVar(value="")
        ttk.Combobox(sf, textvariable=self.rag_maturity_var,
                     values=["", "core", "validated", "draft"],
                     width=22).grid(row=2, column=1, sticky="w", padx=6)
        ttk.Label(sf, text="limit:").grid(row=3, column=0, sticky="w")
        self.rag_limit_var = tk.StringVar(value="5")
        ttk.Spinbox(sf, from_=1, to=25, textvariable=self.rag_limit_var,
                    width=5).grid(row=3, column=1, sticky="w", padx=6)
        s_btns = ttk.Frame(sf)
        s_btns.grid(row=4, columnspan=2, sticky="w", pady=(6, 2))
        self.rag_search_btn = ttk.Button(
            s_btns, text="Search", command=self._on_rag_search)
        self.rag_search_btn.pack(side="left")
        ttk.Button(s_btns, text="Stop",
                   command=self._on_rag_stop).pack(side="left", padx=6)
        sf.columnconfigure(1, weight=1)

        rf = ttk.LabelFrame(f, text="results (select to preview)")
        rf.pack(fill="both", expand=True, pady=6)
        self.rag_results_list = tk.Listbox(rf, height=7, exportselection=False)
        self.rag_results_list.pack(side="top", fill="both", expand=True,
                                   padx=4, pady=4)
        self.rag_results_list.bind("<<ListboxSelect>>", self._on_rag_selected)
        self.rag_preview = scrolledtext.ScrolledText(rf, height=6,
                                                     state="disabled")
        self.rag_preview.pack(side="top", fill="both", expand=True,
                              padx=4, pady=(0, 4))
        a_btns = ttk.Frame(rf)
        a_btns.pack(side="bottom", fill="x", padx=4, pady=(0, 4))
        ttk.Button(a_btns, text="Attach selected to Diagnose",
                   command=self._on_rag_attach).pack(side="left")
        ttk.Button(a_btns, text="Clear attached",
                   command=self._on_rag_clear_attach).pack(side="left", padx=6)

        ttk.Label(f, foreground="#555", justify="left", wraplength=640,
                  text=(
                      "The GUI opens the RAG db strictly read-only "
                      "(mode=ro). Attached prior art is scrubbed, fenced as "
                      "untrusted, capped at 12k chars, and headed by the "
                      "prior-art law: RAG supplies PRIOR ART, never "
                      "VERDICTS — the tests decide. Keep queries CPU-only "
                      "when GPU batteries are running.")
                  ).pack(fill="x")

    def _on_rag_save_config(self) -> None:
        cfg = RagConfig(db_path=self.rag_db_var.get().strip(),
                        query_cmd=self.rag_query_var.get().strip(),
                        update_cmd=self.rag_update_var.get().strip(),
                        cpu_only=bool(self.rag_cpu_var.get()))
        try:
            self.rag_store.save(cfg)
        except OSError as exc:
            self._set_status(f"could not save rag config: {exc}")
            return
        self._set_status(f"rag config saved to {self.rag_store.path}")

    def _on_rag_reload_config(self) -> None:
        cfg = self.rag_store.load()
        self.rag_db_var.set(cfg.db_path)
        self.rag_query_var.set(cfg.query_cmd)
        self.rag_update_var.set(cfg.update_cmd)
        self.rag_cpu_var.set(cfg.cpu_only)
        self._set_status("rag config reloaded")

    def _on_rag_status(self) -> None:
        db = self.rag_db_var.get().strip()
        if not db:
            self._set_status("set the db path first")
            return

        def job():
            try:
                info = rag_mod.status(db)
                facts = rag_mod.curated_facts(db, limit=200)
                self._events.put(("rag_status", (info, facts)))
            except RagError as exc:
                self._events.put(("rag_error", str(exc)))

        self._run_worker(job)

    def _handle_rag_status(self, payload) -> None:
        info, facts = payload
        self.rag_status_var.set(
            f"{info['total']} docs | domains: "
            f"{', '.join(f'{k}={v}' for k, v in info['domains'].items())} | "
            f"maturity: {info['maturities']} | curated facts: "
            f"{info['curated_facts']}")
        self.rag_domain_combo["values"] = [""] + list(info["domains"])
        self._set_status(f"rag db status: {info['total']} docs")

    def _on_rag_search(self) -> None:
        cmd = self.rag_query_var.get().strip()
        query = self.rag_q_var.get().strip()
        if not cmd or not query:
            self._set_status("configure the query command and type a query")
            return
        try:
            limit = int(self.rag_limit_var.get())
        except ValueError:
            limit = 5
        self._rag_cancel.clear()
        cancel = self._rag_cancel

        def job():
            try:
                docs = rag_mod.search(
                    cmd, query,
                    domain=self.rag_domain_var.get(),
                    maturity=self.rag_maturity_var.get(),
                    limit=limit, cpu_only=bool(self.rag_cpu_var.get()),
                    cancel=cancel)
                self._events.put(("rag_results", docs))
            except RagError as exc:
                self._events.put(("rag_error", str(exc)))

        self._run_worker(job)

    def _on_rag_stop(self) -> None:
        self._rag_cancel.set()
        self._set_status("stopping rag search…")

    def _handle_rag_results(self, docs: list[dict]) -> None:
        self._rag_results = docs
        self.rag_results_list.delete(0, "end")
        for i, doc in enumerate(docs, 1):
            concept = str(doc.get("concept", doc.get("file",
                                                     doc.get("subject",
                                                             f"doc {i}"))))
            score = doc.get("similarity", doc.get("score", ""))
            maturity = doc.get("maturity", "")
            suffix = (f"  [{score}]" if score != "" else "") + \
                     (f" ({maturity})" if maturity else "")
            self.rag_results_list.insert("end", f"{i}. {concept}{suffix}")
        self._set_status(f"rag search: {len(docs)} hit(s)")

    def _on_rag_selected(self, _event=None) -> None:
        sel = self.rag_results_list.curselection()
        if not sel or sel[0] >= len(self._rag_results):
            return
        doc = self._rag_results[sel[0]]
        body = str(doc.get("preview", doc.get("content",
                                              doc.get("statement", ""))))
        self.rag_preview.config(state="normal")
        self.rag_preview.delete("1.0", "end")
        self.rag_preview.insert("1.0", body)
        self.rag_preview.config(state="disabled")

    def _on_rag_attach(self) -> None:
        sel = self.rag_results_list.curselection()
        if not sel or sel[0] >= len(self._rag_results):
            self._set_status("select search hits to attach first")
            return
        docs = [self._rag_results[i] for i in sel]
        self._attached_art = rag_mod.format_prior_art(docs)
        n = len(docs)
        self.prior_art_label.config(
            text=f"attached prior art: {n} doc(s), "
                 f"{len(self._attached_art)} chars [Clear on the RAG tab]")
        self.prior_art_label.pack(fill="x", padx=8, after=self.llm_banner)
        self._set_status(f"attached {n} prior-art doc(s) to Diagnose "
                         f"(scrubbed, fenced, capped)")

    def _on_rag_clear_attach(self) -> None:
        self._attached_art = ""
        self.prior_art_label.pack_forget()
        self._set_status("attached prior art cleared")

    # -- shared actions ----------------------------------------------------------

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

    def _profile_knobs(self) -> dict:
        p = self._active_profile
        if p is None:
            return {}
        return {"test_args": list(p.test_args) or None,
                "python": p.python, "pass_display": p.pass_display,
                "timeout_s": p.timeout_s,
                "runner": p.runner, "verify_cmd": p.verify_cmd,
                "cargo_target_dir": p.cargo_target_dir}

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
        if self._attached_art:
            symptom = f"{symptom}\n\n{self._attached_art}"
        suspects = [m.strip() for m in self.modules_var.get().split(",") if m.strip()]
        cfg = self._current_config()
        key = self._session_key()
        knobs = self._profile_knobs()

        def job():
            outcome = controller.diagnose_with_retry(
                repo, symptom, suspects,
                llm_config=cfg, llm_key=key,
                complete_fn=self._complete_fn,
                progress=lambda m: self._events.put(("status", m)),
                cancel=self._cancel,
                max_attempts=3,
                **knobs,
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
        knobs = self._profile_knobs()

        def job():
            outcome = controller.diagnose_from_proposal(
                repo, text,
                progress=lambda m: self._events.put(("status", m)),
                cancel=self._cancel,
                **knobs,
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
        card = self._card
        reason = self.discard_reason_var.get().strip()
        self._card = None
        self._gate_state()
        self._set_text(self.proof, "")
        self._set_text(self.diff, "")
        self._set_status("card discarded — nothing was ever landed")
        if card is not None:
            self._record_discard_lesson(reason)
        self._refresh_memory_preview()

    def _record_discard_lesson(self, reason: str) -> None:
        """Record a human discard lesson into rule memory (r10). The
        operator's reason wins; a verified-but-discarded card always
        leaves a note so the next diagnose of this symptom is warned.
        Best-effort — memory errors never break Discard."""
        try:
            if not memory_mod.enabled():
                return
            if not reason:
                reason = "discarded by operator after verification"
            symptom = self.symptom.get("1.0", "end").strip()
            suspects = [m.strip() for m in self.modules_var.get().split(",")
                        if m.strip()]
            repo_name = Path(self.repo_var.get().strip()).name
            controller.record_discard(symptom, suspects, reason,
                                      repo_name=repo_name)
            self.discard_reason_var.set("")
            self._log_line("memory: discard lesson recorded")
        except Exception:  # noqa: BLE001 — memory must never break Discard
            pass

    # -- event loop drain ----------------------------------------------------------

    # -- factory tab: .factory/ inspector + human promotion authority (r15) --------

    PREVIEW_CAP = 8_000

    def _build_factory_tab(self) -> None:
        f = ttk.Frame(self.tab_factory)
        f.pack(fill="both", expand=True, padx=12, pady=12)

        # lane summary + tick.lock indicator (read-only inspector)
        sumf = ttk.LabelFrame(
            f, text=".factory lane — read-only inspector (human-gated writes only)")
        sumf.pack(fill="x")
        self.factory_summary_var = tk.StringVar(value="no repo selected")
        ttk.Label(sumf, textvariable=self.factory_summary_var,
                  justify="left", wraplength=640).pack(
            anchor="w", padx=6, pady=(4, 2))
        s_btns = ttk.Frame(sumf)
        s_btns.pack(fill="x", padx=6, pady=(0, 4))
        ttk.Button(s_btns, text="Refresh",
                   command=self._on_factory_refresh).pack(side="left")
        self.factory_status_var = tk.StringVar(value="")
        ttk.Label(sumf, textvariable=self.factory_status_var,
                  foreground="#a33", justify="left",
                  wraplength=640).pack(anchor="w", padx=6, pady=(0, 4))

        # rung list + ticket/receipt preview + promote/demote
        rf = ttk.LabelFrame(f, text="rungs (select to preview ticket/receipt)")
        rf.pack(fill="both", expand=True, pady=6)
        self.factory_rung_list = tk.Listbox(rf, height=6, exportselection=False)
        self.factory_rung_list.pack(side="top", fill="both", expand=True,
                                    padx=4, pady=4)
        self.factory_rung_list.bind(
            "<<ListboxSelect>>", lambda _e: self._on_factory_rung_selected())
        self.factory_preview = scrolledtext.ScrolledText(
            rf, height=6, state="disabled")
        self.factory_preview.pack(side="top", fill="both", expand=True,
                                  padx=4, pady=(0, 4))
        r_btns = ttk.Frame(rf)
        r_btns.pack(side="bottom", fill="x", padx=4, pady=(0, 4))
        self.factory_promote_btn = ttk.Button(
            r_btns, text="Promote (DRAFT → OPEN)",
            command=self._on_factory_promote)
        self.factory_promote_btn.pack(side="left")
        self.factory_demote_btn = ttk.Button(
            r_btns, text="Demote (OPEN → DRAFT)",
            command=self._on_factory_demote)
        self.factory_demote_btn.pack(side="left", padx=6)

        # unstaged escalations (stage_ticket() output) — register as DRAFT
        ef = ttk.LabelFrame(f, text="unstaged escalations (tickets/esc_*.md)")
        ef.pack(fill="x", pady=6)
        self.factory_esc_list = tk.Listbox(ef, height=3, exportselection=False)
        self.factory_esc_list.pack(side="left", fill="both", expand=True,
                                   padx=4, pady=4)
        ttk.Button(ef, text="Register as DRAFT",
                   command=self._on_factory_register).pack(
            side="left", padx=6)

        # tick command config (factory.json, 0600) — Dry-run / Run tick
        tf = ttk.LabelFrame(
            f, text="tick command (~/.config/harness_first/factory.json, 0600)")
        tf.pack(fill="x")
        self.factory_tick_var = tk.StringVar(
            value=self.factory_store.config.tick_cmd)
        ttk.Label(tf, text="command:").grid(row=0, column=0, sticky="w", pady=2)
        ttk.Entry(tf, textvariable=self.factory_tick_var, width=64).grid(
            row=0, column=1, sticky="ew", padx=6)
        t_btns = ttk.Frame(tf)
        t_btns.grid(row=1, columnspan=2, sticky="w", pady=(4, 4))
        ttk.Button(t_btns, text="Save config",
                   command=self._on_factory_save_config).pack(side="left")
        ttk.Button(t_btns, text="Dry-run",
                   command=self._on_factory_dry_run).pack(side="left", padx=6)
        ttk.Button(t_btns, text="Run tick",
                   command=self._on_factory_run_tick).pack(side="left")
        tf.columnconfigure(1, weight=1)

    def _factory_repo(self) -> Path:
        raw = self.repo_var.get().strip()
        if not raw:
            raise FactoryTabError("pick a target repo first")
        return Path(raw).expanduser()

    def _factory_selected_rung(self) -> str | None:
        sel = self.factory_rung_list.curselection()
        if not sel:
            self.factory_status_var.set("select a rung first")
            return None
        return self._factory_rung_ids[sel[0]]

    def _on_factory_refresh(self) -> None:
        try:
            repo = self._factory_repo()
        except FactoryTabError as exc:
            self.factory_summary_var.set(str(exc))
            return
        if not (repo / ".factory").is_dir():
            self.factory_summary_var.set(f"no .factory/ under {repo.name}")
            return
        snap = inspect_lane(repo)
        self.factory_summary_var.set(snap.summary())
        self.factory_rung_list.delete(0, "end")
        self._factory_rung_ids = sorted(snap.rungs)
        for rid in self._factory_rung_ids:
            r = snap.rungs[rid]
            self.factory_rung_list.insert(
                "end", f"{rid} — {r.get('status', '?')} — "
                       f"{r.get('title', '')}")
        self.factory_esc_list.delete(0, "end")
        for name in snap.unstaged:
            self.factory_esc_list.insert("end", name)
        if snap.unstaged:
            self.factory_esc_list.selection_set(0)

    def _on_factory_rung_selected(self) -> None:
        rid = self._factory_selected_rung()
        if rid is None:
            return
        try:
            repo = self._factory_repo()
        except FactoryTabError as exc:
            self.factory_status_var.set(str(exc))
            return
        rung = inspect_lane(repo).rungs.get(rid, {})
        text = ""
        ticket = str(rung.get("ticket", "")).strip()
        if ticket and (repo / ticket).is_file():
            text = (repo / ticket).read_text(encoding="utf-8",
                                             errors="replace")
        else:
            receipt = repo / ".factory" / "receipts" / f"{rid}.md"
            if receipt.is_file():
                text = receipt.read_text(encoding="utf-8", errors="replace")
            else:
                text = f"(no ticket/receipt found for {rid})"
        self._set_text(self.factory_preview, text[:self.PREVIEW_CAP])

    def _factory_act(self, action, ok_msg: str) -> None:
        """Run one human-gated action; a tick.lock refusal (or any other
        FactoryTabError) becomes an INLINE message — never a modal, and
        never a disk write."""
        try:
            repo = self._factory_repo()
            action(repo)
        except FactoryTabError as exc:
            self.factory_status_var.set(str(exc))
            return
        self.factory_status_var.set(ok_msg)
        self._on_factory_refresh()

    def _on_factory_promote(self) -> None:
        rid = self._factory_selected_rung()
        if rid is None:
            return
        self._factory_act(
            lambda repo: set_rung_status(repo, rid, "OPEN"),
            f"{rid} → OPEN (human-promoted)")

    def _on_factory_demote(self) -> None:
        rid = self._factory_selected_rung()
        if rid is None:
            return
        self._factory_act(
            lambda repo: set_rung_status(repo, rid, "DRAFT"),
            f"{rid} → DRAFT (demoted)")

    def _on_factory_register(self) -> None:
        sel = self.factory_esc_list.curselection()
        if not sel:
            self.factory_status_var.set("select an unstaged escalation first")
            return
        name = self.factory_esc_list.get(sel[0])
        self._factory_act(
            lambda repo: register_escalation(
                repo, f".factory/tickets/{name}"),
            f"{name} registered as DRAFT (promote explicitly to OPEN)")

    def _on_factory_save_config(self) -> None:
        self.factory_store.save(
            FactoryConfig(tick_cmd=self.factory_tick_var.get().strip()))
        self.factory_status_var.set(
            f"tick command saved (0600): {self.factory_store.path.name}")

    def _factory_tick_job(self, dry_run: bool) -> None:
        try:
            repo = self._factory_repo()
            result = run_tick(self.factory_tick_var.get(), repo,
                              dry_run=dry_run, cancel=self._factory_cancel)
        except FactoryTabError as exc:
            self._events.put(("factory_tick", {"error": str(exc)}))
            return
        self._events.put(("factory_tick", result))

    def _on_factory_dry_run(self) -> None:
        self._factory_cancel.clear()
        self._run_worker(lambda: self._factory_tick_job(dry_run=True))

    def _on_factory_run_tick(self) -> None:
        self._factory_cancel.clear()
        self._run_worker(lambda: self._factory_tick_job(dry_run=False))

    def _handle_factory_tick(self, result: dict) -> None:
        if "error" in result:
            self.factory_status_var.set(str(result["error"]))
            self._log_line(f"FACTORY ERROR {result['error']}")
            return
        tail = (result.get("stdout") or result.get("stderr") or "")[-400:]
        if result.get("dry_run"):
            self.factory_status_var.set(
                "dry-run: would run " + shlex.join(result.get("argv", [])))
        else:
            self.factory_status_var.set(
                f"tick finished rc={result.get('rc')} (output in log)")
            self._log_line(f"FACTORY TICK rc={result.get('rc')}\n{tail}")

    # -- tab organ mount API (r3) ------------------------------------------------
    #
    # Tabs are mountable organs: created, tracked, and removable at
    # runtime with full after()-id teardown. Tk law: nothing is left
    # ticking on a dead tab.

    def mount_tab(self, key: str, title: str) -> ttk.Frame:
        """Create and register a new notebook tab. Returns its frame —
        build the organ's widgets into it."""
        if key in self._mounted_tabs:
            raise ValueError(f"tab '{key}' is already mounted")
        frame = ttk.Frame(self.notebook)
        self.notebook.add(frame, text=title)
        self._mounted_tabs[key] = {"frame": frame, "title": title,
                                   "afters": set()}
        return frame

    def unmount_tab(self, key: str) -> None:
        """Remove a mounted tab: cancel every tracked after() job, drop
        the tab from the notebook, destroy its widgets. Unknown keys are
        a no-op (idempotent)."""
        info = self._mounted_tabs.pop(key, None)
        if info is None:
            return
        for job in list(info["afters"]):
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
        self.notebook.forget(info["frame"])
        info["frame"].destroy()

    def mounted_after(self, key: str, ms: int, func) -> str:
        """after() scoped to a mounted tab — the job id is tracked on
        the tab's organ record and cancelled automatically when the tab
        unmounts."""
        job = self.root.after(ms, func)
        info = self._mounted_tabs.get(key)
        if info is not None:
            info["afters"].add(job)
        return job

    # -- declarative organ mount (r8) ----------------------------------------------
    #
    # A JSON spec renders onto a mounted tab through the locked widget
    # catalog. Validate-then-render: a rejected spec creates zero
    # widgets and leaves the previous surface untouched.

    def mount_declarative_tab(self, key: str, spec: dict, actions: dict):
        """Mount a new tab whose contents render from a declarative
        spec. Raises DeclarativeSchemaError before any widget exists
        when the spec violates the locked catalog / action allowlist."""
        from .declarative import DeclarativeSchemaError, render_surface, validate_spec
        validate_spec(spec, actions)     # zero-widgets-on-failure gate
        title = (spec.get("props") or {}).get("title") or key
        frame = self.mount_tab(key, str(title))
        try:
            surface = render_surface(frame, spec, actions)
        except DeclarativeSchemaError:
            self.unmount_tab(key)        # never leave a half-built organ
            raise
        self._mounted_tabs[key]["surface"] = surface
        return surface

    def update_declarative_tab(self, key: str, spec: dict, actions: dict):
        """Hot-swap a mounted declarative tab's contents in place: the
        old surface is destroyed, the new one rendered, the tab (and
        its position/count) untouched. A rejected spec raises BEFORE
        the old surface is destroyed."""
        from .declarative import DeclarativeSchemaError, render_surface, validate_spec
        info = self._mounted_tabs.get(key)
        if info is None:
            raise ValueError(f"tab '{key}' is not mounted")
        validate_spec(spec, actions)     # validate BEFORE destroying anything
        old = info.get("surface")
        if old is not None:
            for widget in old.widgets:
                try:
                    widget.destroy()
                except tk.TclError:
                    pass
        surface = render_surface(info["frame"], spec, actions)
        info["surface"] = surface
        return surface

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
            elif kind == "exported":
                self._handle_exported(payload)
            elif kind == "tested":
                ok, detail = payload
                self._set_status(
                    ("connection OK — " if ok else "connection FAILED — ") + detail)
                self._log_line(("OK " if ok else "FAILED ") + detail)
            elif kind == "scanned":
                self._bind_discovered(payload)
                self._set_status(
                    f"found {len(payload)} installed harness(es)")
            elif kind == "rag_status":
                self._handle_rag_status(payload)
            elif kind == "rag_results":
                self._handle_rag_results(payload)
            elif kind == "rag_error":
                self._set_status(f"rag: {payload}")
                self._log_line(f"RAG ERROR {payload}")
            elif kind == "factory_tick":
                self._handle_factory_tick(payload)
            elif kind == "crash":
                self._set_status(str(payload))
                self._log_line(f"ERROR {payload}")

    def _handle_done(self, outcome: DiagnosisOutcome) -> None:
        self._corpus_ref = getattr(outcome, "corpus_ref", None)
        self._last_outcome = outcome
        self._ticket_state()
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
        self._refresh_memory_preview()  # r10: prior failures after each run

    def _handle_applied(self, result) -> None:
        if self._corpus_ref:
            mark_applied(self._corpus_ref)
        self._card = None
        self._gate_state()
        self._set_status(f"APPLIED: {result.detail}")
        self._log_line(f"APPLIED {result.detail}")

    # -- state helpers ------------------------------------------------------------

    def _gate_state(self) -> None:
        state = "normal" if self._card is not None else "disabled"
        self.apply_btn.config(state=state)
        self.discard_btn.config(state=state)

    def _ticket_state(self) -> None:
        """Stage ticket is enabled when the last run failed, was refused,
        or locked out — i.e. exactly when escalation is the next move."""
        o = self._last_outcome
        state = "disabled"
        if o is not None and not o.cancelled:
            failed = bool(getattr(o, "escalated", False)) or bool(o.error)
            failed = failed or (o.card is not None and not o.card.verification.ok)
            state = "normal" if failed else "disabled"
        self.ticket_btn.config(state=state)

    def _on_stage_ticket(self) -> None:
        o = self._last_outcome
        if o is None:
            self._set_status("nothing failed to escalate")
            return
        try:
            repo = self._repo()
        except ValueError as exc:
            self._set_status(str(exc))
            return
        card = o.card
        reason = o.error or "verification failed — escalation requested"
        if getattr(o, "escalated", False) and o.error:
            reason = o.error
        failed_gate = "error"
        proof = o.error or ""
        files: list[str] = []
        if card is not None:
            failed_gate = card.verification.failed_gate or "unknown"
            proof = card.verification.proof_summary()
            files = list(card.files_changed)
        tickets_dir = repo / ".factory" / "tickets"
        if not (repo / ".factory").is_dir():
            import tempfile
            tickets_dir = Path(tempfile.mkdtemp(prefix="hfs-tickets-"))
        try:
            path = stage_ticket(
                tickets_dir, symptom=o.symptom, failed_gate=failed_gate,
                proof_summary=proof, files_changed=files, reason=reason)
        except OSError as exc:
            self._set_status(f"ticket write failed: {exc}")
            return
        o.ticket_path = str(path)
        self._set_status(f"escalation ticket staged: {path}")
        self._log_line(f"TICKET {path}")

    def _set_running(self, running: bool) -> None:
        state = "disabled" if running else "normal"
        self.diagnose_btn.config(state=state)
        self.verify_btn.config(state=state)
        self.test_btn.config(state=state)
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
        for key in list(self._mounted_tabs):
            # organ teardown also cancels mounted_after() jobs — needed
            # on borrowed Tk roots where nothing else would
            self.unmount_tab(key)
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
