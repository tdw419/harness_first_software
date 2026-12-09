# How Self-Diagnosing & Self-Patching Software Works

**Date:** 2026-12-09  
**Reference Implementation:** xTunes (`itunes_for_linux`) Phase-Q (`x28–x31`)  
**Companion Research:** [Inside-Out AI Harness Architecture Research.md](file:///home/jericho/zion/docs/research/Inside-Out%20AI%20Harness%20Architecture%20Research.md)

---

## 1. Core Thesis: Verification-First, Outside-In Self-Healing

Most naive "AI self-healing apps" fail for the same reason: they wire an LLM directly into the running process and let it mutate live code (`importlib.reload`, `exec`, or `eval`). That design collapses under four predictable failure modes:

1. **Suicide bugs:** A single syntax error or UI crash breaks the very prompt UI needed to fix it.
2. **In-memory image rot:** Reloading Python modules leaves stale class tables, orphaned GUI callbacks, and leaked threads/handles in RAM.
3. **Unverified fixes:** The model fixes one symptom while silently breaking three existing features.
4. **Indirect prompt injection:** External untrusted data (e.g., 14,000 MP3 ID3 tags or XML libraries) leaks into an agent running with host shell permissions.

**Self-diagnosing & self-patching software solves all four by separating diagnosis, verification, and landing:**

> **The LLM proposes. Isolated headless tests judge. A human Apply gate lands.**

```
┌────────────────────────────────────────────────────────────────────────────┐
│                        RUNNING APPLICATION (xTunes)                        │
│                                                                            │
│   [Crash Hook: _capture_cb_exc]  OR  [Manual: Help → Diagnose / Fix Bug]   │
│                                 │                                          │
│                                 ▼                                          │
│   ┌────────────────────────────────────────────────────────────────────┐   │
│   │ STAGE 1 — Sanitized Bug Receipt (bug_receipt.py, x28)              │   │
│   │  • Symptom description (works for SILENT bugs, not just crashes)   │   │
│   │  • Runtime invariants (booleans/counts: cache_path_is_set, etc.)   │   │
│   │  • Action-name ring (identifier names only, never user data)       │   │
│   │  • Error ring + deny-by-default ui_snapshot() (x25)                │   │
│   │  • Recursive secret & /home/<user> redaction                       │   │
│   └─────────────────────────────┬──────────────────────────────────────┘   │
│                                 ▼                                          │
│   ┌────────────────────────────────────────────────────────────────────┐   │
│   │ STAGE 2 — Scoped Dual-Mode LLM Diagnosis (llm_client.py, x29)      │   │
│   │  • Stdlib urllib OpenAI-compatible API OR local `hermes` CLI       │   │
│   │  • Context = redacted receipt + suspect module + test file (≤60k)  │   │
│   │  • Strict two-block output: ```test (RED repro) + ```patch (diff)  │   │
│   │  • Background thread + cancel flag (never blocks UI loop)          │   │
│   └─────────────────────────────┬──────────────────────────────────────┘   │
│                                 ▼                                          │
│   ┌────────────────────────────────────────────────────────────────────┐   │
│   │ STAGE 3 — Isolated Git Worktree Verifier (patch_pipeline.py, x30)  │   │
│   │  git worktree add --detach <tmp> HEAD                              │   │
│   │   Gate 1 (RED):   apply ```test only   → pytest MUST FAIL          │   │
│   │   Gate 2 (GREEN): apply ```patch too   → pytest MUST PASS          │   │
│   │   Gate 3 (SUITE): run regression suite → MUST PASS (zero network)  │   │
│   └─────────────────────────────┬──────────────────────────────────────┘   │
│                                 ▼                                          │
│   ┌────────────────────────────────────────────────────────────────────┐   │
│   │ STAGE 4 — Boundary Router & Human Apply Gate (x31)                 │   │
│   │  • Renders in-app Diff Card (proof summary + unified diff)         │   │
│   │  • Plugin-scope diff → probe_plugin_file() → live PluginAPI reload │   │
│   │  • Core-scope diff   → git apply --check → atomic commit → restart │   │
│   │                        (or escalate to .factory/asks/)             │   │
│   │  • Always removes temp worktree on Apply, Cancel, Close, or Crash  │   │
│   └────────────────────────────────────────────────────────────────────┘   │
└────────────────────────────────────────────────────────────────────────────┘
```

---

## 2. Stage 1: Bug-Receipt Capture (Why Silent Bugs Matter Most)

A common mistake is hooking only `sys.excepthook` or `root.report_callback_exception`. Many of the worst real-world bugs **never raise an exception**.

For example, in xTunes (`bc1f519`), importing 7,464 ratings from `iTunes Music Library.xml` succeeded silently, yet zero stars appeared on screen. There was no traceback — `iTunesApp` had simply started with `cache_path=None`, so `Library._load_cache()` returned early without reading `~/.config/itunes_for_linux/cache.json`.

To catch both **crashes** and **silent logic bugs**, Stage 1 ([bug_receipt.py](file:///home/jericho/projects/zion/projects/itunes_for_linux/src/itunes_for_linux/bug_receipt.py), landed in `9d2275a`) uses two triggers feeding one pinned JSON schema (`<config_dir>/last_bug_receipt.json`):

1. **Automatic Exception Capture:** Extends the existing Tk `report_callback_exception` closure (`_capture_cb_exc` in `app.py`) to record `_last_cb_exc` alongside the 5-entry `_error_ring` — never clobbering existing telemetry.
2. **Manual Symptom Capture (`Help → Diagnose / Fix a Bug...`):** Lets the user describe what looks wrong in plain English when no crash occurred.

### What Goes Into a Receipt (and What Is Forbidden)

| Field | Purpose | Security / Privacy Rule |
|---|---|---|
| `description` | User's plain-English symptom | Capped at `4,000` chars; redacted |
| `invariants` | Structural runtime health (`cache_path_is_set`, `tracks_count`, `rated_count`, `backend`, `view_mode`) | **Counts, booleans, and enum modes only** — exposes silent bugs immediately without leaking user content |
| `recent_actions` | Last `20` UI actions triggered by the user | **Name-only law:** regex-validated `^[A-Za-z_][A-Za-z0-9_]{0,63}$` (e.g., `import_itunes_xml`, `render_table` — never filenames or titles) |
| `error_ring` / `last_exception` | Last `5` Tk callback tracebacks | Redacted; capped at `4,000` chars |
| `ui_snapshot` | Opt-in structural UI state (`x25`) | **Deny-by-default allowlist**, search query reduced to length only, `2 KB` hard cap |

### Redaction & Anti-Injection Boundary
`redact_receipt()` recursively traverses the entire receipt before it touches disk or an LLM:
- **Strips secret keys:** drops any dict key matching `key|token|secret|password` (case-insensitive).
- **Scrubs host paths:** replaces `/home/<username>` with `~`.
- **Zero external media content:** track titles, artist tags, playlist names, and file paths never enter the receipt — eliminating the indirect prompt-injection vector from untrusted media metadata.

---

## 3. Stage 2: Scoped, Dual-Mode LLM Diagnosis

Stage 2 ([llm_client.py](file:///home/jericho/projects/zion/projects/itunes_for_linux/src/itunes_for_linux/llm_client.py), landed in `4284dbd`) turns a redacted receipt into a machine-verifiable fix proposal without adding third-party dependencies or blocking the UI.

### Dual-Mode Transport (Zero New Dependencies)
- **OpenAI-compatible HTTP mode (stdlib `urllib.request`):** Configured purely via environment variables (`XTUNES_LLM_URL`, `XTUNES_LLM_KEY`, `XTUNES_LLM_MODEL`), defaulting to local Ollama (`http://localhost:11434/v1`) and supporting LM Studio, OpenRouter, or OpenAI. Uses `stream: false`, low temperature (`0.2`), explicit timeout, and a single retry on transient transport errors.
- **Local CLI fallback (`hermes chat --oneshot`):** Reuses the local Hermes harness when no HTTP endpoint is configured.
- **Secret isolation:** `resolve_config()` returns only `key_present: bool`. The raw API key exists exclusively in the outbound `Authorization` header, is never written to config/receipts, and is stripped from all error messages via `_scrub_secret()`.

### Scope Enforcement by Context Selection
Rather than hoping the LLM behaves, `build_bugfix_prompt()` enforces scope structurally (capped at `60,000` chars):
1. `SYSTEM_BUGFIX_PROMPT` (the Outside-In contract + redaction law).
2. The redacted `BugReceipt` JSON.
3. Only the named suspect source module(s) and their corresponding test file(s).

### The Mandatory Two-Block Output Contract
The model is forbidden from outputting free-form instructions or directly invoking shell tools. It must emit **exactly two fenced blocks**:

1. ```` ```test ```` **(FIRST):** A self-contained pytest reproduction that **fails on current `HEAD`**.
2. ```` ```patch ```` **(SECOND):** A minimal unified diff that fixes the root cause and makes the new test pass.

`parse_solution()` extracts both blocks via regex with zero `eval()` or `exec()`, and the dialog runs on a background thread with a **Cancel** flag so the UI remains responsive.

---

## 4. Stage 3: Isolated Verification in a Temporary `git worktree`

This is the mechanical heart of safe self-patching (`patch_pipeline.py`, `x30`). An LLM patch is treated as **untrusted** until proven inside an isolated sandbox.

### Why `git worktree add --detach` Beats a Scratch Branch
Switching branches (`git checkout -b scratch`) inside the live repository is unsafe for a self-patching app:
- It mutates `.py` files underneath the live running process (breaking editable installs).
- It fails whenever the user has uncommitted changes.
- It collides with external autonomous build lanes (`.factory/`).

Creating a disposable detached worktree (`git worktree add --detach <tmp_dir> HEAD`) gives the verifier a clean, independent filesystem copy sharing the same git object store in milliseconds.

### The 3-Gate Proof Ladder
Inside the temporary worktree (strictly **zero network** during test execution):

| Gate | Action in Temp Worktree | Required Outcome | What It Proves |
|---|---|---|---|
| **1. RED Proof** | Apply **only** the ```` ```test ```` block; run targeted `pytest` | **MUST FAIL** | The test actually reproduces a real defect on `HEAD` (blocks vacuous always-pass tests) |
| **2. GREEN Proof** | Apply the ```` ```patch ```` block on top; re-run targeted `pytest` | **MUST PASS** | The patch genuinely fixes the reproduced defect |
| **3. Suite Proof** | Run the regression/full `pytest` suite headlessly | **MUST PASS** | The patch introduces zero regressions across existing behavior |

If any gate fails, the pipeline rejects the proposal, reports the exact failure output to the user (optionally allowing a retry with the failure log), and tears down the worktree.

---

## 5. Stage 4: Boundary Routing & The Human Apply Gate

When all three gates pass, the app displays an **in-app Diff Card** summarizing:
- RED-on-HEAD → GREEN-with-patch verification status
- Regression suite result
- Exact files touched and unified diff preview
- Explicit **Apply** / **Discard** controls

### Boundary Routing (`x31`): Plugin vs. Core
Not every fix should take the same landing path:

| Scope | Files Touched | Landing Mechanism | Restart Needed? | Rollback |
|---|---|---|---|---|
| **Plugin-scope** | `<config_dir>/plugins/*.py` | Validated by `probe_plugin_file()` → hot-loaded via narrow `PluginAPI` (`x1.7`, `try/except` auto-disable isolation) | **No** (instant live reload) | Toggle off or delete plugin file |
| **Core-scope** | `src/<pkg>/*.py`, `tests/*.py` | `git apply --check` against main repo → atomic patch + single git commit (`fix(ai-apply): ...`), OR filed to `.factory/asks/` | **Yes** (never `importlib.reload()` core modules) | One-click `git revert <sha>` |

### Cleanup Invariant
Temporary worktrees **must** be removed (`git worktree remove --force <tmp_dir>`) on every exit path: **Apply**, **Discard**, window close (`WM_DELETE_WINDOW`), timeout, or unexpected exception — leaving zero orphan `.git/worktrees/*` state.

---

## 6. Real-World Walkthrough: The `cache_path=None` Stars Bug

Here is how this exact pipeline diagnoses and fixes a silent bug end-to-end (based on the real Dec 8 bug fixed in `bc1f519`):

1. **Trigger (Silent Bug):** User opens **Help → Diagnose / Fix a Bug...** and types:
   > *"I imported my iTunes XML ratings, but no stars show up in xTunes."*
2. **Receipt Generated (`x28`):** Zero exceptions in `_error_ring`, **but `invariants` immediately expose the smoking gun:**
   ```json
   {
     "invariants": {
       "cache_path_is_set": false,
       "tracks_count": 33096,
       "rated_count": 0,
       "backend": "pty",
       "view_mode": "songs"
     },
     "recent_actions": ["import_itunes_xml", "render_table"]
   }
   ```
3. **LLM Diagnosis (`x29`):** Seeing `cache_path_is_set: false` alongside `app.py` (`self.library = Library(cache_path)`), the LLM emits:
   - ```` ```test ````: constructs `iTunesApp(root, config_dir=cfg)` with no `cache_path` and asserts ratings from `cfg/cache.json` appear in `table.item(..., "values")[1]`.
   - ```` ```patch ````: defaults `cache_path = os.path.join(self.store.config_dir, "cache.json")` when `cache_path is None`.
4. **Worktree Verification (`x30`):**
   - Gate 1 (RED): `test_default_cache_path_loads_imported_ratings_and_shows_stars` **FAILS** on `HEAD` (`assert app.library.cache_path == str(cache)` → `None != ...`).
   - Gate 2 (GREEN): After applying the 2-line diff, the test **PASSES**.
   - Gate 3 (SUITE): Existing `app` / `library` / `import` tests **PASS**.
5. **Human Apply Gate (`x31`):** User reviews the 2-line diff on the Diff Card, clicks **Apply**, gets an atomic git commit, restarts xTunes — and all **7,464 rated tracks** immediately appear with stars.

---

## 7. Choosing the Right AI Self-Modification Architecture

This pattern sits cleanly between **Outside-In autonomous factories** and **Inside-Out self-hosting shells** (see [Inside-Out AI Harness Architecture Research.md](file:///home/jericho/zion/docs/research/Inside-Out%20AI%20Harness%20Architecture%20Research.md)):

| Architecture | Best Fit | Live Hot-Swap? | Verification Model | Primary Hazard Mitigated |
|---|---|---|---|---|
| **Outside-In Factory (`.factory/`)** | Overnight backlogs, parity campaigns, OS/Rust/GPU cores | No | Headless RED/GREEN CI + receipts | Prevents human-bottlenecked drudgery |
| **Inside-Out Living Seed (`factory_seed`)** | Greenfield operational consoles & personal dashboards (~400 LOC immutable kernel) | Yes (`OrganHost` organs) | Subprocess pre-flight + git checkpoint | Fast (~15–25s) live UI sculpting |
| **Self-Diagnosing & Self-Patching App (`Phase-Q`)** | Mature user-facing apps with large state/test suites (e.g., xTunes: 364+ tests, GStreamer, 33k media files) | Plugins only; Core = commit + restart | Isolated `git worktree` 3-gate proof + human Apply | Eliminates image rot, silent-bug blindness, and `--yolo` prompt injection |

---

## 8. Reusable Checklist for Any Future Application

To add self-diagnosing & self-patching capability to any desktop or web application:

1. **Instrument runtime invariants early:** Expose a compact, sanitized dict of boolean/numeric health facts (loaded counts, active paths-set flags, backend mode) — never rely solely on uncaught exceptions.
2. **Enforce a deny-by-default receipt schema:** Redact secrets and user home paths centrally; never let untrusted external files/content flow into LLM context.
3. **Require two-artifact LLM responses (`test` + `patch`):** Never accept a patch without an automated reproduction test.
4. **Verify in an isolated `git worktree` (never in-place):** Enforce RED-on-HEAD → GREEN-with-patch → regression suite, with guaranteed teardown on all exit paths.
5. **Keep the LLM client thin and provider-agnostic:** Support standard OpenAI-compatible HTTP (local Ollama/LM Studio or cloud API via env vars) plus optional local CLI adapters.
6. **Never hot-reload stateful core code in CPython:** Hot-swap only narrow, capability-gated plugins; land core fixes as atomic, revertible commits applied on clean restart.
7. **Always gate landing behind an explicit human Diff Card:** Show proof results + exact diff before modifying the repository, with one-click `git revert` as the undo button.
8. **Run all LLM and pytest work off the UI thread:** Keep the app interactive and cancellable while diagnosis and verification execute.

---

## 9. Empirical Audit Follow-Up (2026-12-09): gaps found in the landed implementation

A security audit of this document's recommendations, cross-checked against
the ACTUAL landed xTunes code (`tdw419/xtunes` `d2949c1`,
`src/itunes_for_linux/patch_pipeline.py`), found that two recommendations
above were implemented less strictly than written — worth recording because
the gap pattern generalizes:

| # | Rec (as written) | Landed reality | Gap class |
|---|---|---|---|
| 1 | "deny-by-default receipt schema" | Receipt redaction WAS deny-by-default; but the pytest **environment** was a 6-var git denylist — full `$HOME`, unrelated API keys, and network inherited by LLM-written tests | Same principle, wrong layer: redact the payload, forget the process env |
| 2 | "RED-on-HEAD" gate | `red_rc == 0` was the only check — pytest rc **5 (zero tests collected)** and rc 2 (collection error) both passed as "RED repro confirmed" | Accepting *any nonzero* exit as semantic success = reward-hacking surface; rc values carry meaning |
| 3 | "guaranteed teardown on all exit paths" | `finally:` removal was correct, but no **pre-run prune** — a prior SIGKILL (observed live: a crashed agent test left a stale worktree entry) leaves residue the finally can never see | Teardown covers your own exits, not prior crashes |
| 4 | LLM diff reliability | Strict `git apply` only — LLMs miscount `@@` headers; safe failure mode (patch rejected) but avoidable | Low severity; `--recount` fallback suffices |
| 5 | "plugins only; core = restart" | Already correct (x31 routing) | — |

**Hardening applied in x32** (strict `red_rc == 1` + AST ban on
skip/exit tricks; env allowlist flip with temp HOME + explicit UV_CACHE_DIR;
best-effort `bwrap --unshare-net` / `unshare -rn` ladder with honest
`net_isolation` reporting in the result card; pre-run `git worktree prune`;
`git apply --recount` fallback): each fix ordered by severity — the fake-RED
gate first, because a pipeline whose purpose is "the test suite judges" must
not accept a judge that never scored.

**Generalized lessons for future implementations of this checklist:**
- Exit-code semantics are part of the gate: pytest rc 1 = real failure;
  rc 5 = *no evidence at all*. "Nonzero" is not "RED".
- Sandboxing must cover the *process environment*, not just the data
  payload — denylist env scrubbing silently inherits whatever you forgot
  to list.
- Recovery from *prior* crashes needs startup-time sweeps, not just
  in-path `finally:` blocks.
- When a mitigation can't engage (no bwrap/unshare available), report
  that fact to the human in the decision card rather than degrading
  silently.
