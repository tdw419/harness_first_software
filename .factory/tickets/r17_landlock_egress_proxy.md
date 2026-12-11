# TICKET — r17: Landlock NET_PORT Confinement + Stdlib Plain-HTTP Domain-Allowlisted Egress Proxy (Generators / Tier 2)

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Give Tier-2 extensions and optional Generators a middle ground between "blanket TCP deny" and "unrestricted host network": a stdlib plain-HTTP domain-allowlisted egress proxy on localhost, paired with Linux Landlock `LANDLOCK_RULE_NET_PORT` (ABI >= 4) so the sandboxed child can connect **only** to that ephemeral loopback proxy port while every other TCP destination is kernel-denied (`EACCES`).
- **What the silicon measured:** `r4b` (`38ee19d`) unlocked full Landlock ABI v8 on this host (`{'mode': 'full', 'net': True, 'abi': 8, 'scopes': True}`), denying all TCP bind/connect when `net=True` in `_landlock_exec.py`. Currently `_landlock_exec.py` only adds `PATH_BENEATH` rules (rule type 1) and does not yet emit `LANDLOCK_RULE_NET_PORT` rules (rule type 2, ABI >= 4).
- **Divergence check:**
  - [x] ALIGNED — MVP scoped strictly to plain HTTP (local Ollama / HTTP endpoints, NO TLS MITM / CA ceremony), while preserving zero-network isolation on `WorktreeVerifier` gates as a tested invariant.

## Charter
`README.md` (Isolation Boundary & Egress Proxy) and `src/harness_first/common/_landlock_exec.py`, `src/harness_first/common/isolation.py`, `src/harness_first/common/egress_proxy.py`, `tests/test_egress_proxy.py`.

## Goal
Add `LANDLOCK_RULE_NET_PORT` (`allow_tcp_ports`) support to `_landlock_exec.py` / `isolation.py` and build a stdlib-only localhost plain-HTTP allowlisted egress proxy (`src/harness_first/common/egress_proxy.py`) with per-request audit logging — strictly for opt-in Generators / Tier-2 workloads, while proving `WorktreeVerifier` gates remain strictly zero-network (`allow_net=False`, zero `NET_PORT` rules).

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `src/harness_first/common/_landlock_exec.py`, `src/harness_first/common/isolation.py`, and `WorktreeVerifier._pytest()` in `src/harness_first/pipeline/verifier.py`. Verify `LANDLOCK_RULE_NET_PORT = 2` and `struct landlock_net_port_attr { __u64 allowed_access; __u64 port; }` (`struct.pack("<QQ", _NET_CONNECT_TCP, port)`) live on this ABI v8 kernel.
- **stage-1 RED:** Add `tests/test_egress_proxy.py` asserting:
  1. **Domain allowlist enforcement (two-state + distinct-input gate):** spinning up a local mock upstream HTTP server (`127.0.0.1:<upstream_port>`) and starting `AllowlistEgressProxy(allowed_hosts={"127.0.0.1"})`:
     - Request via proxy to allowed host (`http://127.0.0.1:<upstream_port>/ping`) succeeds (`200 OK`) and logs an `"allowed"` audit record.
     - Request via proxy to disallowed host (`http://example.invalid/secret`) is **refused (`403 Forbidden`)** and logs a `"denied"` audit record.
     - `CONNECT` / HTTPS tunneling requests are **refused (`405` / `403`)** explicitly (MVP is plain HTTP only — no TLS MITM).
  2. **Landlock `NET_PORT` kernel enforcement (auto-skipped if Landlock ABI < 4):** running a child under `_landlock_exec` with `net=True` and `allow_tcp_ports=[proxy.port]`:
     - Child TCP-connect to `127.0.0.1:<proxy.port>` **SUCCEEDS** (and fetches the allowed upstream through the proxy).
     - Child direct TCP-connect to `127.0.0.1:<upstream_port>` (bypassing the proxy!) is **KERNEL-DENIED (`PermissionError` / `EACCES`)**!
     - Child TCP `bind()` is still **KERNEL-DENIED (`EACCES`)** (only `CONNECT_TCP` is granted on `proxy.port`, never `BIND_TCP`).
  3. **Load-bearing invariant — `WorktreeVerifier` stays strictly zero-network:** verify `WorktreeVerifier._pytest()` builds its Landlock spec with `net=True` and **empty** `allow_tcp_ports` (zero `NET_PORT` rules), and a test attempting TCP connect to localhost inside a verifier gate is kernel-denied `EACCES`!
  4. **Clean lifecycle teardown:** `AllowlistEgressProxy` context manager shuts down its server thread cleanly (no leaked sockets or hanging threads).
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Extend `src/harness_first/common/_landlock_exec.py` to support optional `spec["allow_tcp_ports"]` (list of ints `1..65535`): when `abi >= 4` and `net_bits` is active, call `landlock_add_rule(fd, LANDLOCK_RULE_NET_PORT=2, struct.pack("<QQ", _NET_CONNECT_TCP, port), 0)` for each allowed port (never granting `BIND_TCP`).
  2. Expose optional `allow_tcp_ports: tuple[int, ...] = ()` on `isolation.wrap_cmd()` (default `()` — all existing callers including `WorktreeVerifier` stay 100% zero-TCP!).
  3. Create `src/harness_first/common/egress_proxy.py` (stdlib `http.server`, `urllib.request`, `threading`):
     - `AllowlistEgressProxy(allowed_hosts: set[str], audit_log: list[dict] | None = None, bind_host: str = "127.0.0.1", bind_port: int = 0)` context manager exposing `.port` and `.proxy_url`.
     - Enforces lowercase hostname allowlist on plain `http://` requests (blocks `CONNECT` and non-`http` schemes with `403`), caps response size, strips hop-by-hop headers, records structured audit entries (`ts`, `method`, `host`, `port`, `decision`, `status`), and never logs raw secrets.
  4. Update `README.md` with a concise note on the plain-HTTP egress proxy + `LANDLOCK_RULE_NET_PORT` (and the invariant that `WorktreeVerifier` gates stay strictly zero-network).
  5. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r17_landlock_egress_proxy.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (`http.server`, `urllib.request`, `ctypes`, `struct`, `threading`).
- MVP is strictly **plain HTTP** (e.g. local Ollama / local HTTP endpoints) — NO TLS MITM, NO CA certificate generation, NO HTTPS key injection (explicitly deferred to a follow-up rung).
- `WorktreeVerifier` gates MUST remain strictly zero-network (`allow_tcp_ports=()`, verified by test).
- Public repo hygiene: NEVER write absolute `/home/<user>/...` paths in code, tests, tickets, or receipt fences — run receipt commands directly from the repo root.

## Measured state (do not re-derive)
- Baseline HEAD: `caf724a` (`439 passed`). Host kernel supports Landlock ABI v8 (`LANDLOCK_RULE_NET_PORT = 2` available from ABI >= 4).

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r17: Landlock NET_PORT Confinement + Plain-HTTP Egress Proxy

## What PASS proves
<one paragraph with measured counts: plain-HTTP allowlisted host 200 OK, disallowed host 403 denied, CONNECT refused, Landlock NET_PORT allows connect to proxy port while kernel-denying direct connect to upstream port and bind(), WorktreeVerifier zero-network invariant verified, clean server shutdown, full pytest suite count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_egress_proxy.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Plain HTTP only; HTTPS `CONNECT`/SNI allowlisting and out-of-process API key injection are intentionally deferred to a future rung to avoid TLS MITM CA complexity in the MVP.
- Landlock `NET_PORT` confines TCP ports (ABI >= 4), not UDP/ICMP/raw sockets; hosts with ABI < 4 skip the live `NET_PORT` kernel test cleanly.
```
