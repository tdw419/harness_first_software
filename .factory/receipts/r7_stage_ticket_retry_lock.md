# RECEIPT — r7: stage_ticket() Escalation & Max-3 Bounded Retry Lock

## What PASS proves

The 3-strike fault lock is real and cheap: 3 consecutive failed attempts on the
same (repo, normalized symptom hash) lock the fault, and attempt 4 returns the
refusal "loop suspected — use stage_ticket" with **0 LLM calls made** (the
counter asserted identical before/after the locked attempt); 3 distinct
symptoms hash to 3 distinct keys that never share the lock (anti-tautology
leg). Protected-path confinement refuses a VERIFIED proposal targeting
`src/harness_first/tier1/` before landing — the DiffCard is cleared, `escalated`
is set, and an unprotected twin proposal still lands its card. `stage_ticket()`
writes a well-formed timestamped Markdown ticket under the configured
`tickets_dir` containing the redacted symptom, failure summary and target
files; on synthetic secret inputs (home path, Bearer token, URL credentials,
`sk-`/`ghp_`/`AKIA` key prefixes) the ticket contains zero of them and `[REDACTED]`
instead, and a hostile `reason="../../.."` cannot escape `tickets_dir`. Reset
and success both clear the strike counter (two-state: locked asserted NON-ZERO
activity before each teardown). The Diagnose tab gained a **Stage ticket**
button, disabled at rest, enabled when the last run failed/was refused/locked
out, writing into `<repo>/.factory/tickets/` (temp fallback when `.factory` is
absent) and reporting the path in the status line. Full suite: 351 passed
(341 baseline, enumerated clean before this rung, + 10 new).

## Commands and outputs (paired in the same fence)

```bash
uv run pytest tests/test_stage_ticket.py -q
..........                                                               [100%]
10 passed in 1.26s
```

```bash
uv run pytest -q
...............................................................          [100%]
351 passed in 28.76s
```

Baseline (pre-existing-failure enumeration, before any r7 change):

```bash
uv run pytest -q
341 passed in 25.15s   # zero pre-existing failures; nothing excluded
```

RED proof (before escalation.py / wiring existed):

```bash
uv run pytest tests/test_stage_ticket.py -q
10 failed in 0.13s
```

## What this does NOT prove (proof-limiting section — required)

- `stage_ticket()` writes a structured escalation ticket for an outer
  human/factory tier; it does not automatically dispatch or register tickets
  onto a remote scheduler.
- The RetryGuard state is in-process only: it does not survive a harness
  restart, so the lock measures consecutive failures within one session, not
  across sessions.
- Protected-path refusal is judged from the proposal's declared diff targets
  (the same paths the human gate would land); it cannot catch files a stateful
  CLI generator smuggled into its throwaway worktree, since those edits are
  discarded by design.
- The GUI Stage ticket button is proven through the headless HarnessGui test
  harness, not through a human clicking a live Tk desktop.
- Redaction covers home paths, Bearer tokens, URL credentials, and known key
  prefixes (the receipt scrubber's classes); an arbitrary secret format not in
  those classes would pass through into the ticket.
