# RECEIPT — r5: ACP (stdio JSON-RPC 2.0) Generator Transport

## What PASS proves
A third generator transport (`kind: "acp"`) now runs the Agent Client
Protocol handshake (`initialize` → `session/new` → `session/prompt`) over
newline-delimited JSON-RPC 2.0 on stdio against installed agents
(`agy acp`, `opencode acp`, custom templates), accumulating streamed
`session/update` text chunks into the two-block proposal. The 20-test
battery in `tests/test_acp_generator.py` proves, against a local stdlib
mock ACP subprocess (zero network, zero tokens): the handshake completes
and two streamed chunks reassemble byte-exactly; the agent provably runs
inside a throwaway detached `hfs_gen_` worktree (mock reports its cwd —
non-zero activity asserted before teardown) while the real repo HEAD and
worktree list stay untouched with no residue; the full integration path
`diagnose_from_symptom` streams a GOOD_PROPOSAL through the ACP transport
to a gate-verified DiffCard; cooperative Cancel kills a stalled agent in
<2s (measured) and timeout kills at the deadline, both raising
`LLMError`; malformed JSON, non-zero exit (stderr surfaced), unknown
binary, empty command, and a `{prompt}`-token template (illegal for ACP —
prompts travel in `session/prompt`) all raise `LLMError` without hanging;
unsupported agent→client requests are denied (-32601) instead of
deadlocking; the zero-token probe resolves executables via PATH and the
`HFS_HARNESS_PATHS` discovery fallback; and `SettingsStore` round-trips
`kind="acp"` for both active settings and named connections while clamping
unknown kinds and staying backward-compatible with existing `http`/`cli`
files. Two Tk tests prove the Connection tab toggles the form, builds an
`transport="acp"` config, maps a named acp connection onto the
`Custom ACP` preset, and banners "ACP generator". A mid-stage regression
(the initially-added explicit `transport="cli"` default made legacy
no-command HTTP configs stateful — 12 controller test failures) was fixed
by deriving the transport from `command` when `transport=""`, restoring
legacy semantics. Full suite: 332 passed (312 pre-existing + 20 new).

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_acp_generator.py -q
....................                                                     [100%]
20 passed in 1.99s
```

```bash
uv run pytest -q
........................................................................ [ 86%]
............................................                             [100%]
332 passed in 25.17s
```

## What this does NOT prove (proof-limiting section — required)
- Live third-party ACP binary sessions requiring authenticated cloud
  accounts are not run in CI/offline tests; wire conformance is proved
  against the local mock ACP JSON-RPC 2.0 server only. Real agents may
  send session/request_permission or fs callbacks beyond the -32601
  denial path exercised here.
- The mock speaks the subset of the ACP wire protocol the transport
  consumes (initialize/session-new/session-prompt/agent_message_chunk);
  server-initiated `loadSession`, `session/cancel`, or binary/toll
  content blocks are untested.
- Cancel promptness (<2s) is measured on this Linux host's scheduler;
  heavily loaded machines may exceed it (the select-poll granularity is
  100ms, but process kill/wait adds OS-dependent latency).
- A live end-to-end diagnose against a real installed `agy acp`/`opencode
  acp` server generating an actual gate-passing fix was not performed in
  this rung.
