# TICKET — r5: ACP (stdio JSON-RPC 2.0) Generator Transport

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Phase 2b of the Dual AI Harness architecture — add Agent Client Protocol (ACP) `stdio` JSON-RPC 2.0 as a third generator transport alongside HTTP (`http`) and one-shot CLI (`cli`).
- **What the silicon measured:** `r1`–`r4b` landed HTTP + one-shot CLI generators, throwaway detached worktree isolation, harness auto-discovery, Projects tab, Knowledge (RAG) tab, `SEARCH/REPLACE` applier, Tab Organ Mount API, and full Landlock isolation. Multiple installed harnesses (`agy acp`, `opencode acp`, etc.) advertise native `acp` stdio servers.
- **Divergence check:**
  - [x] ALIGNED — extends the existing `kind: http | cli` transport abstraction to `http | cli | acp` without breaking existing settings, tests, or the Generator–Gate contract.

## Charter
`README.md` (Generator–Gate framing) and `src/harness_first/pipeline/llm.py`, `src/harness_first/gui/settings.py`, `src/harness_first/gui/controller.py`, `src/harness_first/gui/app.py`.

## Goal
Implement a stdlib-only ACP (`stdio` newline-delimited JSON-RPC 2.0) generator transport running inside the existing throwaway detached git worktree, wired into Connection presets/settings and the Diagnose controller with cooperative Cancel and full mock-server test coverage.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `src/harness_first/pipeline/llm.py`, `src/harness_first/gui/settings.py`, `src/harness_first/gui/controller.py`, and `src/harness_first/gui/app.py` to map `kind` handling (`http` | `cli` → `http` | `cli` | `acp`).
- **stage-1 RED:** Add tests in `tests/test_acp_generator.py` spinning up a tiny local stdlib mock ACP stdio server script (JSON-RPC 2.0 `initialize` → `session/new` → `session/prompt` returning `session/update` chunks + final result) asserting:
  1. `complete_acp` runs inside a throwaway detached worktree (real repo untouched), captures streamed assistant text as the two-block proposal, and feeds it cleanly through `diagnose_from_symptom`.
  2. Cooperative `cancel` Event kills a stalled mock ACP subprocess promptly (`<2s`) and raises `LLMError`.
  3. Malformed JSON-RPC / non-zero exit / timeout raises `LLMError` without hanging.
  4. `SettingsStore` persists `kind="acp"` and named connections with `kind="acp"` cleanly (backward-compatible with existing `http`/`cli` files).
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Add `src/harness_first/pipeline/acp.py` (or extend `pipeline/llm.py`): stdlib-only newline-delimited JSON-RPC 2.0 over `subprocess.Popen` (`stdin=PIPE, stdout=PIPE, stderr=TemporaryFile`), implementing ACP handshake (`initialize` → `session/new` → `session/prompt`), streaming text accumulation, timeout + cooperative `cancel` kill, and zero-token `test_acp_connection` (resolving executable via `discovery.find_harness` / `shutil.which`).
  2. Add `kind: "acp"` presets (`Antigravity (ACP)` → `agy acp`, `OpenCode (ACP)` → `opencode acp`, `Custom ACP`) to `gui/settings.py` and allow `kind == "acp"` in `_sanitize_connections` and `SettingsStore.load()`.
  3. Wire `kind == "acp"` dispatch inside `gui/controller.py` (using `generator_workdir` detached worktree + `GENERATOR_ENV_NOTE`) and Connection tab UI in `gui/app.py`.
  4. Update `README.md` to document the three generator transports (`http`, `cli`, `acp`).
  5. Run `uv run pytest -q` — all tests green.
- **stage-3:** Write `.factory/receipts/r5_acp_stdio_transport.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (zero new packages in `pyproject.toml`).
- No `shell=True`; split command template with `shlex.split` and resolve executable via `discovery.find_harness`.
- All unit/integration tests must run deterministically against a local mock ACP subprocess with zero network/API-token requirements.
- Public repo hygiene: zero private user paths or private project names in code, tests, tickets, or receipts.

## Measured state (do not re-derive)
- `r1`–`r4b` landed; `discovery.py` and `generator_workdir()` already exist in `src/harness_first/pipeline/`.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r5: ACP (stdio JSON-RPC 2.0) Generator Transport

## What PASS proves
<one paragraph with measured test counts: mock ACP handshake/streaming/worktree isolation/cancel/timeout/settings round-trip + full pytest count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_acp_generator.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Live third-party ACP binary sessions requiring authenticated cloud accounts are not run in CI/offline tests; wire conformance is proved against the local mock ACP JSON-RPC 2.0 server.
```
