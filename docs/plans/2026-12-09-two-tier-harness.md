# Two-Tier Agentic Harness — Implementation Plan

**Goal:** Build a two-tier agent harness per the research doc: a frozen, human-engineered, model-agnostic core (Tier 1) plus a live, agent-extensible tool layer (Tier 2) that runs synthesized extensions inside a capability-scoped sandbox.

**Architecture:** Tier 1 owns the execution-feedback task loop (Databricks pass/fail-count retry), the capability broker (default-deny host API access), and a structured event log. Tier 2 owns extension synthesis, static egress scanning, explicit activation, a mutation journal (reversible state), and a subprocess sandbox where extensions get ONLY broker-mediated host access — no ambient authority. The T1↔T2 contract is the capability token: Tier 1 never executes Tier 2 code in-process.

**Tech Stack:** Python 3.11+, stdlib only (no runtime deps), pytest for tests, uv packaging.

**Design principles taken from the research doc:**
1. Execution feedback > one-shot (Databricks 8-23% lift): retry loop feeds "passed X/Y checks" back to the executor.
2. Model-agnostic core (HarnessDev co-adaptation finding): T1 contains zero model-specific logic; the executor is any callable, typically LLM-backed, supplied by the caller.
3. Capability-scoped sandboxing, not ambient authority (OWASP LLM01 containment layer 1): extensions call host only through broker-validated tokens with method+scope+rate limits.
4. Explicit activation + reversible state (containment layer 4): staged extensions are inert until activate(); every activation/invocation is journaled with undo.
5. Input/artifact hygiene (containment layer 3): zero-width/bidi/homoglyph scanning and untrusted-content fencing; static egress scan blocks dangerous constructs before an extension ever runs.

---

### Task 1: Project skeleton
- Create: `pyproject.toml` (name `harness-first`, stdlib-only, pytest dev group, src layout)
- Create: `src/harness_first/__init__.py`

### Task 2: Tier 1 — event log (`src/harness_first/tier1/events.py`)
JSONL-serializable structured events with monotonic seq. Every harness decision is auditable.

### Task 3: Tier 1 — capability broker (`src/harness_first/tier1/capabilities.py`)
- `CapabilityBroker.register_method(name, handler)` — host API surface
- `grant(name, methods, scopes, rate_per_sec, ttl_s) -> Capability(token)`
- `invoke(token, method, params)` — default-deny: no grant / revoked / expired / method-not-granted / scope-violation / over-rate all raise `CapabilityDenied`; denials are emitted as events
- Scope checks are per-method (e.g. fs methods constrain paths under scratch root)

### Task 4: Tier 1 — feedback loop (`src/harness_first/tier1/core.py`)
- `Verifier.verify(task, output) -> Verdict(ok, passed, total, failures)`
- `Harness.run(task)`: for attempt in 1..max_attempts: `output = executor(task, feedback)`; verify; emit events (`attempt.start/verdict/final`); on failure feedback = `"passed X/Y checks; failed: [...]"`; stop on ok or budget exhaustion. TaskOutcome records attempts, verdicts, ok.

### Task 5: Tier 2 — hygiene + egress scan (`src/harness_first/tier2/hygiene.py`)
- `scan_text` — zero-width chars (200B/C/D, 2060, FEFF), bidi overrides (202A-E, 200E/F, 2066-9), report + cleaned text
- `fence_untrusted(text, label)` — explicit untrusted-data demarcation for anything read from external sources
- `scan_extension_source(code) -> violations` — bans ambient-authority constructs: subprocess/socket/urllib/http/pickle/ctypes/importlib/eval/exec/__import__/os./sys./open(/Path( — extensions must go through ctx capabilities only

### Task 6: Tier 2 — mutation journal (`src/harness_first/tier2/journal.py`)
`record(action, detail, undo)` with `undo_last()` / `revert_to(seq)` — the reversibility anchor.

### Task 7: Tier 2 — subprocess sandbox (`src/harness_first/tier2/sandbox.py` + `runner_stub.py`)
- Isolation ladder probe: bwrap → unshare -n → plain; achieved level recorded HONESTLY in every result (on this host AppArmor blocks bwrap/unshare, so `plain` + honest wall note is the expected outcome)
- Child = standalone `runner_stub.py` (no package import needed): applies RLIMIT_AS/RLIMIT_CPU/RLIMIT_NPROC/RLIMIT_FSIZE, stripped env, cwd=scratch
- Host↔child IPC: Unix socketpair (pass_fds) carrying JSON {token, method, params}; parent serves broker requests in a selectors loop alongside child stdout; timeout → SIGKILL
- Extension contract: `def run(ctx, arg): ...` where `ctx.invoke(token, method, **params)`

### Task 8: Tier 2 — registry + synthesizer (`registry.py`, `synth.py`)
- `stage(name, code, meta)` → hygiene+egress scan, write to `extensions/<name>.py`, sha256 pinned
- `activate(name)` — explicit human/agent GO; sha re-verified; journaled with undo
- `invoke(name, ...)` — ACTIVE only; runs sandbox; journaled
- `revoke(name)` / `undo_last()`
- `ToolSynthesizer.synthesize(spec, generator=None)` — model-agnostic: code comes from any callable or the built-in template

### Task 9: Tests (TDD per module)
`tests/test_core_feedback_loop.py`, `test_capabilities.py`, `test_hygiene.py`, `test_sandbox.py`, `test_registry.py`, `test_integration.py` (full path: synthesize → stage → activate → harness loop invokes extension via broker → verifier passes; plus denial and timeout cases)

### Task 10: Verify + document
`uv run pytest` (fallback `PYTHONPATH=src python -m pytest`); README with architecture diagram, honest isolation-boundary statement, usage example.

## Verification
- All tests pass; integration test proves an extension computed a result through broker-mediated fs access only.
- Negative tests prove: ungranted capability denied, out-of-scope path denied, egress-violating source rejected at staging, runaway extension killed at timeout.

---

# Phase 2: Self-Diagnosing / Self-Patching Pipeline (from the Phase-Q research docs)

**Source:** `docs/2026-12-09-self-diagnosing-self-patching-software.md` (x28-x32 lessons) + `docs/Self-Patching Software Architecture Research.md`.

**Architecture:** `src/harness_first/pipeline/` — LLM proposes (two-block contract), isolated headless pytest judges (3-gate ladder), explicit human Apply gate lands. The Tier-1 feedback loop and capability broker stay frozen; this tier composes them.

### Task 11: Shared isolation helpers (`src/harness_first/common/isolation.py`)
Extract the probe ladder (bwrap → unshare-net → plain) from `tier2/sandbox.py` into `common/isolation.py`; sandbox imports from there. Same honest reporting, single source of truth.

### Task 12: Bug receipt (`pipeline/receipt.py`)
Deny-by-default `BugReceipt` schema: description (4k cap), invariants (booleans/counts/enums ONLY), recent_actions (name-only law `^[A-Za-z_][A-Za-z0-9_]{0,63}$`, 20 ring), error ring (5, 4k cap each), ui_snapshot (2k cap, opt-in). `redact_receipt()` recursively strips secret keys (key|token|secret|password), scrubs `/home/<user>` → `~`.

### Task 13: Proposal contract (`pipeline/proposal.py`)
Two fenced blocks, ```test FIRST then ```patch; regex parse, zero eval/exec. AST pre-run ban on reward-hacking (exit/_exit/skip/quit calls) — "nonzero rc is not RED; rc 1 is RED, rc 5 is no evidence".

### Task 14: Worktree verifier (`pipeline/verifier.py`)
`git worktree prune` pre-run sweep (prior-crash residue) + `worktree add --detach` + finally-teardown. Gate 1 RED: test only → pytest rc MUST be exactly 1. Gate 2 GREEN: patch on top (git apply with --recount fallback) → rc 0. Gate 3 SUITE: full suite → rc 0. Subprocess env = ALLOWLIST (temp HOME, no inherited secrets), network-disabled isolation ladder with honest `net_isolation` in results.

### Task 15: Boundary router + human Apply gate (`pipeline/pipeline.py`)
`diagnose()` → `DiffCard` (inert proof summary). `apply(card)` routes: plugin-scope files → validated write into plugins dir (hot-load path); core-scope → `git apply --check` + atomic commit `fix(ai-apply): ...` (restart/revert = undo). `discard(card)` leaves repo untouched.

### Task 16: Thin dual-mode LLM adapter (`pipeline/llm.py`)
Optional, provider-agnostic (env-configured OpenAI-compatible HTTP, default local Ollama; `key_present` only in config; `_scrub_secret` on errors). The pipeline never requires it — proposals come from any source.

### Task 17: Tests
`tests/test_receipt.py`, `test_proposal.py`, `test_verifier.py` (fixture git repo: RED rc semantics, vacuous-pass rejection, skip-trick rejection, regression-suite gate, recount fallback, teardown + stale-worktree prune), `test_pipeline_apply.py` (core commit path, plugin routing, discard), `test_llm.py` (config resolution, secret scrubbing, prompt bounds — no live HTTP).
