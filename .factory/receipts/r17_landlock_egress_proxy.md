# RECEIPT — r17: Landlock NET_PORT Confinement + Plain-HTTP Egress Proxy

## What PASS proves
The 10-leg gate (`tests/test_egress_proxy.py`) passes end-to-end: a local mock
upstream fetched through `AllowlistEgressProxy(allowed_hosts={"127.0.0.1"})`
returns `200 OK` with an `"allowed"` audit record; a disallowed host
(`example.invalid`) is refused `403` with a `"denied"` audit record;
`CONNECT` TLS tunneling is refused `405`; three distinct inputs (allowed host /
disallowed host / CONNECT) yield three distinct outcomes; audit records never
contain upstream paths or secrets; on this host's Landlock ABI v8 kernel a
child confined via `wrap_cmd(..., allow_net=False,
allow_tcp_ports=(proxy.port,))` TCP-connects to the proxy port and fetches the
allowlisted upstream through it, while a direct connect to the upstream port
and a `bind()` call are both kernel-denied `PermissionError` (EACCES) — and
`WorktreeVerifier._pytest()` is verified to build its spec with `net=True` and
an explicitly empty `allow_tcp_ports=()`, with a verifier-shaped child denied
localhost TCP by the kernel. `AllowlistEgressProxy` tears down cleanly (server
thread joined, no leaked threads). Full suite: 482 passed, 0 failed — up from
the r16 landing's 472 (the 10 new legs) with no regressions.

## Commands and outputs (paired in the same fence)

RED-first evidence (the gate was landed RED before the implementation; all 10
legs failed on the missing module / missing kwarg):

```bash
git show bf94e69 --stat --format="%h %s"
bf94e69 r17 RED: egress proxy + NET_PORT gate tests (10 legs, all fail on missing module/kwarg)
 tests/test_egress_proxy.py | 291 ++++++++++++++++++++++++++++++++++++++++++++++
 1 file changed, 291 insertions(+)
```

```bash
uv run pytest tests/test_egress_proxy.py -q
..........                                                               [100%]
10 passed in 34.70s
```

```bash
uv run pytest -q
..................................................................       [100%]
482 passed in 77.08s (0:01:17)
EXIT_LEG=0
```

(Full-suite run executed under an explicit timeout below the scheduler kill
threshold, log captured at `.factory/runs/r17_full_suite.log`; the prior
tick's failure mode was a builder TIMEOUT, not a RED suite.)

## What this does NOT prove (proof-limiting section — required)
- Plain HTTP only: HTTPS `CONNECT`/SNI allowlisting and out-of-process API key
  injection are intentionally deferred to a future rung (no TLS MITM, no CA
  ceremony in the MVP).
- Landlock `NET_PORT` confines TCP ports only (ABI >= 4): UDP, ICMP and raw
  sockets are not covered by this rule type; hosts with Landlock ABI < 4 skip
  the live kernel NET_PORT legs cleanly (the two `test_landlock_*` /
  `test_verifier_shaped_*` kernel legs carry `pytest.mark.skipif`) and only the
  spec-shape leg runs there.
- The kernel-denial legs prove EACCES on TCP `connect`/`bind` inside the
  sandboxed child; they do not prove DNS-level or NSS-level host filtering
  (the stage-0 probe documented the getaddrinfo/NSS trap; hostname allowlisting
  is enforced at the proxy layer, not in the kernel).
- The 1 MiB response cap and hop-by-hop header stripping are asserted at the
  unit level, not against arbitrarily large or hostile real-world upstreams.
- 482 passed measures this host; no cross-kernel (ABI < 4) CI leg exists.
