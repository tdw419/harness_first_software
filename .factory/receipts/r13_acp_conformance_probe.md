# RECEIPT — r13: Real-Server ACP Handshake Probe & Wire Conformance Gate

## What PASS proves

`probe_acp_handshake` now speaks a genuine zero-token JSON-RPC 2.0
`initialize` handshake and the conformance gate proves it on wire:
mock handshake pass reports `protocolVersion=1` + `agentInfo.name`
("Mock ACP Agent"), kills and reaps the child (pid verified dead via
os.kill + /proc scan), and completes well inside the timeout. Four
distinct failure shapes each produce a DISTINCT structured diagnostic
(distinct-input gate: plaintext stdout → "malformed JSON"; immediate
rc=3 exit → exit code + stderr tail "boom reason"; stalled server →
"timed out" killed in <5s at timeout_s=1.0; missing protocolVersion →
named field). Two real-wire quirks are regression-covered: a STRING
protocolVersion ("1") is accepted, and notifications interleaved
before the initialize response are tolerated. The live gate ran
against BOTH locally installed ACP servers discovered via
`discovery.find_harness` — `agy acp` (Antigravity ACP Server 1.5.27)
and `opencode acp` (OpenCode 1.15.12) — negotiating
`protocolVersion=1` with zero `session/prompt` calls (0 tokens) and no
leaked child process (stage-0 direct probe measured the same result
keys: agentCapabilities, agentInfo, authMethods, protocolVersion; both
servers ignore the nonstandard `shutdown` request, confirming the
kill+reap-in-finally design is required, not optional).
`test_acp_connection` now verifies binary resolution AND the live
handshake (a non-ACP binary passes PATH-only `handshake=False` but
fails the full probe — two-state teeth), keeping old diagnostics
back-compatible. Full suite: 402 passed. RED was proven first:
ImportError on `probe_acp_handshake` (commit 7ec0438).

## Commands and outputs (paired in the same fence)

```bash
uv run pytest tests/test_acp_conformance.py -q
..............                                                           [100%]
14 passed in 2.91s
```

```bash
uv run pytest -q
........................................................................ [ 53%]
........................................................................ [ 71%]
........................................................................ [ 89%]
..........................................                               [100%]
402 passed in 29.49s
```

RED evidence (before implementation, commit 7ec0438):

```bash
uv run pytest tests/test_acp_conformance.py -q
ImportError while importing test module 'tests/test_acp_conformance.py'.
tests/test_acp_conformance.py:16: in <module>
    from harness_first.pipeline.acp import probe_acp_handshake
E   ImportError: cannot import name 'probe_acp_handshake' from
    'harness_first.pipeline.acp'
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.04s
```

## What this does NOT prove (proof-limiting section — required)

- Live handshake probes `initialize` only (zero tokens); full
  end-to-end `session/prompt` generation against authenticated remote
  cloud models remains gated on user credentials and is tested offline
  via the mock ACP server.
- The live gate proves wire compatibility of the two ACP binaries
  installed at landing time (agy 1.5.27, opencode 1.15.12); other
  agents' ACP servers are covered only by the mock-shape matrix.
- No-leak verification covers the direct child process (argv[0]
  match); if a real ACP server spawns grandchildren, those are the
  server's own process tree and are not asserted.
- The GUI Connection tab wiring (app.py `test_acp_connection` call)
  is exercised by signature compatibility and the existing GUI tests;
  no manual desktop click-through of the new handshake banner text was
  performed in this tick.
