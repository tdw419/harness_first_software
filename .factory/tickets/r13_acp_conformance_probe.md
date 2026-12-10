# TICKET — r13: Real-Server ACP Handshake Probe & Wire Conformance Gate

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Upgrade `r5` (`src/harness_first/pipeline/acp.py`) from executable-presence checking to a genuine **zero-token ACP `initialize` handshake probe** and add wire-conformance coverage against both mock and live-installed ACP servers (cleanly skipped when no ACP binary is present on a host).
- **What the silicon measured:** `r5` (`f5f6dc4`) landed `complete_acp()` and `test_acp_connection()`, verified against a local mock ACP server. Right now `test_acp_connection()` only checks whether the binary exists via `find_harness()` — it does not verify that the configured command actually speaks ACP JSON-RPC 2.0 `initialize` or report the server's negotiated `protocolVersion` / `agentInfo`.
- **Divergence check:**
  - [x] ALIGNED — zero-token `initialize` handshake (never calls `session/prompt`, burns 0 API tokens) hardens Connection tab **Test connection** for ACP presets and proves real wire compatibility.

## Charter
`README.md` (ACP Transport & Connection Testing) and `src/harness_first/pipeline/acp.py`, `tests/test_acp_generator.py`.

## Goal
Add a zero-token `probe_acp_handshake(command, timeout_s=8.0)` helper in `src/harness_first/pipeline/acp.py` (sending JSON-RPC 2.0 `initialize`, validating the response, reporting `protocolVersion` / `agentInfo`, and cleanly shutting down the child process), wire it into `test_acp_connection()` (with clear fallback/diagnostics), and prove wire conformance against both mock ACP servers and any locally installed ACP server binary (skipping the live test cleanly when absent).

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `src/harness_first/pipeline/acp.py` (`complete_acp`, `test_acp_connection`, `_shutdown`) and probe whether any installed ACP binary on this host (e.g. discovered via `discovery.find_harness`) responds to a zero-token `initialize` JSON-RPC 2.0 frame.
- **stage-1 RED:** Add tests in `tests/test_acp_conformance.py` asserting:
  1. Mock ACP handshake pass: `probe_acp_handshake` sends `initialize`, parses `protocolVersion` + `agentInfo.name`, terminates the child cleanly (no zombie process left alive), and returns `(True, detail)` containing the protocol version/agent name.
  2. Mock ACP failure modes (distinct-input gate across ≥3 failure shapes): (a) non-ACP binary printing plain text to stdout → `(False, ...)` naming invalid JSON/ACP response; (b) binary exiting non-zero immediately → `(False, ...)` with stderr tail; (c) stalled server never answering → `(False, ...)` cleanly killed within `timeout_s`.
  3. Live-server handshake gate (auto-skipped if neither `agy` nor `opencode` is found via `discovery.find_harness`): runs `probe_acp_handshake` against an installed ACP binary with **zero** `session/prompt` calls (0 tokens!) and asserts either clean handshake `(True, ...)` with negotiated protocol/agent info OR a structured diagnostic (never hangs, never leaves a live child process behind).
  Confirm new tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Implement `probe_acp_handshake(command: str, timeout_s: float = 8.0) -> tuple[bool, str]` in `src/harness_first/pipeline/acp.py`, reusing `_split_command`, `_send`, `_wait_result`, and `_shutdown` (ensuring `proc.kill()` + `proc.wait()` in `finally:` so no child ever leaks).
  2. Update `test_acp_connection(command: str, *, handshake: bool = True, timeout_s: float = 8.0)` so Connection tab **Test connection** verifies both binary resolution AND live `initialize` handshake (while keeping `handshake=False` available for instant offline PATH-only checks if needed).
  3. Fix any real-server ACP wire quirks surfaced during stage-0/stage-1 probing (for example, `protocolVersion` integer vs string handling, `clientInfo` fields, or notification interleaving during `initialize`) with regression tests.
  4. Update `README.md` briefly to note zero-token ACP `initialize` handshake probing.
  5. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r13_acp_conformance_probe.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (zero third-party deps, zero `shell=True`).
- Probe MUST NEVER call `session/prompt` (strictly zero API tokens spent).
- Child subprocess must always be terminated & reaped in `finally:`.
- Public repo hygiene: NEVER write absolute `/home/<user>/...` paths in code, tests, or receipt fences — run receipt commands directly from the repo root.

## Measured state (do not re-derive)
- `r5` (`f5f6dc4`) landed `src/harness_first/pipeline/acp.py` and `tests/test_acp_generator.py`. `discovery.find_harness` resolves installed harnesses across `PATH` and well-known user bin dirs.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r13: Real-Server ACP Handshake Probe & Wire Conformance Gate

## What PASS proves
<one paragraph with measured counts: mock handshake + 3 failure shapes (non-JSON, non-zero exit, timeout kill), live installed ACP server probe result (zero tokens, clean shutdown), full pytest suite count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_acp_conformance.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Live handshake probes `initialize` only (zero tokens); full end-to-end `session/prompt` generation against authenticated remote cloud models remains gated on user credentials and is tested offline via the mock ACP server.
```
