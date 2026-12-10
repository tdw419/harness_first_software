# TICKET — r7: stage_ticket() Escalation & Max-3 Bounded Retry Lock

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Close the Inner → Outer escalation loop from the Two-Tier Harness specification: enforce a hard max-3 retry lock on repeated failures of the same fault and emit a structured, redacted escalation ticket (`stage_ticket()`) whenever retry budget is exhausted or a proposal attempts to edit immutable/protected core paths.
- **What the silicon measured:** `controller.py` currently supports a proof-feedback retry loop, and `pipeline.py` enforces Apply gating, but there is no fault-key retry lock across attempts nor a structured `stage_ticket()` writer to escalate immutable-core requests to an outer factory lane.
- **Divergence check:**
  - [x] ALIGNED — builds directly on `controller.py`, `pipeline.py`, `receipt.py`, and `gui/app.py` with zero external dependencies.

## Charter
`README.md` (Two-Tier Boundary & Human Gate) and `src/harness_first/pipeline/escalation.py`, `src/harness_first/gui/controller.py`, `src/harness_first/gui/app.py`.

## Goal
Add a stdlib-only escalation module (`src/harness_first/pipeline/escalation.py`) implementing `stage_ticket()` and a bounded 3-attempt fault-retry guard, wired into `controller.py` and surfaced in the Diagnose tab so runaway retries and immutable-core edits escalate cleanly instead of spinning.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `src/harness_first/gui/controller.py`, `src/harness_first/pipeline/pipeline.py`, and `src/harness_first/gui/app.py` to see current retry and gate handling.
- **stage-1 RED:** Add `tests/test_stage_ticket.py` asserting:
  1. Retry lock: recording 3 consecutive failed attempts on the same `(repo, symptom_hash)` locks attempt 4 with an explicit `"loop suspected — use stage_ticket"` refusal (and makes **0** LLM calls on attempt 4!).
  2. Protected-path confinement escalation: when `protected_prefixes=("src/harness_first/tier1/",)` is configured, a proposal targeting a protected path is refused before landing and flagged as escalation-required.
  3. `stage_ticket()` writes a well-formed Markdown ticket under the configured `tickets_dir` containing redacted symptom, failure summary, and target files, with **zero** home paths, Bearer tokens, URL credentials, or key prefixes (verified on synthetic secret inputs).
  4. Resetting or succeeding clears the fault strike counter (two-state check).
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Create `src/harness_first/pipeline/escalation.py`: `RetryGuard(max_strikes=3)` (keyed by repo + normalized symptom hash), `check_protected_paths(files, protected_prefixes)`, and `stage_ticket(tickets_dir, *, symptom, failed_gate, proof_summary, files_changed, reason)` emitting a redacted, timestamped Markdown ticket file.
  2. Wire `RetryGuard` and optional `protected_prefixes` into `controller.py` (`DiagnosisOutcome.escalated`, `DiagnosisOutcome.ticket_path`) without breaking any existing callers/tests.
  3. Add a **Stage ticket** button in `gui/app.py` (Diagnose tab, enabled when a run fails or locks out) that writes the ticket into `<repo>/.factory/tickets/` (or a temp fallback if `.factory` is absent) and reports the path in the status line.
  4. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r7_stage_ticket_retry_lock.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core; zero third-party deps.
- `stage_ticket()` must strictly confine its output path inside `tickets_dir` (no path traversal via slug/filename).
- Public repo hygiene: zero private user paths or private project names in code, tests, or receipts.

## Measured state (do not re-derive)
- `r4b` landed (`312 passed`); `controller.py` already threads retry loops and `receipt.scrub_text()` is available.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r7: stage_ticket() Escalation & Max-3 Bounded Retry Lock

## What PASS proves
<one paragraph with measured counts: 3-strike lock makes 0 LLM calls on attempt 4, protected-path refusal, redacted ticket file verified secret-free, GUI button wiring, full pytest count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_stage_ticket.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- `stage_ticket()` writes a structured escalation ticket for an outer human/factory tier; it does not automatically dispatch or register tickets onto a remote scheduler.
```
