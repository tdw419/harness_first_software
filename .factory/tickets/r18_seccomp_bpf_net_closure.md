# TICKET — r18: Stdlib Seccomp-BPF Network Closure (UDP + RAW + MPTCP) in Landlock Shim

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Close the network confinement gaps left open by Linux Landlock ABI v8 on hosts where unprivileged user namespaces (`CLONE_NEWNET`) are blocked by AppArmor (`apparmor_restrict_unprivileged_userns = 1`). Specifically, Landlock ABI v8 confines classic TCP bind/connect (ABI >= 4) and abstract UNIX socket / signal scopes (ABI >= 6), but does **not** restrict UDP (`SOCK_DGRAM`, ABI v10), raw IP sockets (`SOCK_RAW`), or Multipath TCP (`IPPROTO_MPTCP = 262`, kernel issue `landlock-lsm/linux#54`).
- **What the silicon measured:** Live kernel probe on `x86_64` Linux `7.0.0-44-generic` with `apparmor_restrict_unprivileged_userns = 1` confirmed that a 14–15 instruction classic BPF filter installed via `prctl(PR_SET_NO_NEW_PRIVS=38, 1)` + `prctl(PR_SET_SECCOMP=22, SECCOMP_MODE_FILTER=2, &sock_fprog)` (`struct sock_filter` = `<HBBI`, `struct sock_fprog` = `<H6xQ`) installs cleanly with zero root and zero userns, returning `EACCES` (errno 13) for `AF_INET`/`AF_INET6` `SOCK_DGRAM` (including `SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC` via `type & 0xf`) and `IPPROTO_MPTCP (262)`, while allowing classic `AF_INET` `SOCK_STREAM` (confined by Landlock TCP / `r17` `NET_PORT`) and `AF_UNIX` sockets (confined by Landlock filesystem/scope rules).
- **Divergence check:**
  - [x] ALIGNED — Composes cleanly on top of Landlock ABI v8 and `r17` (`LANDLOCK_RULE_NET_PORT`), requires zero third-party deps and zero user namespaces, and fails closed honestly (or degrades with truthful `caps` reporting on non-`x86_64` architectures).

## Charter
`README.md` (Isolation Boundary & Seccomp-BPF Network Closure) and `src/harness_first/common/_landlock_exec.py`, `src/harness_first/common/isolation.py`, `tests/test_seccomp_net.py`.

## Goal
Extend `src/harness_first/common/_landlock_exec.py` to install a minimal, stdlib-only `ctypes` seccomp-BPF socket filter alongside Landlock whenever network confinement is active (`net=True` on `x86_64` Linux), denying `AF_INET`/`AF_INET6` `SOCK_DGRAM` (UDP), `SOCK_RAW`, and `IPPROTO_MPTCP (262)` with `EACCES`, and report `seccomp_net: bool` truthfully in the Landlock `caps_file` / proof-card capability string.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `src/harness_first/common/_landlock_exec.py`, `src/harness_first/common/isolation.py`, and `tests/test_isolation.py`. Confirm `platform.machine() == "x86_64"`, `PR_SET_NO_NEW_PRIVS = 38`, `PR_SET_SECCOMP = 22`, `SECCOMP_MODE_FILTER = 2`, `AUDIT_ARCH_X86_64 = 0xc000003e`, `__NR_socket = 41`, and verify `struct.pack("<HBBI", ...)` + `struct.pack("<H6xQ", ...)` live in a throwaway subprocess.
- **stage-1 RED:** Add `tests/test_seccomp_net.py` (auto-skipped on non-Linux or non-`x86_64`) asserting that a child executed through `isolation.wrap_cmd(..., allow_net=False)` under the Landlock shim:
  1. **UDP IPv4 denied (`EACCES`):** `socket.socket(AF_INET, SOCK_DGRAM)` fails with `PermissionError` (`EACCES`).
  2. **UDP with socket flags denied (`EACCES`):** `socket.socket(AF_INET, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC)` fails with `PermissionError` (`EACCES`) — proves the BPF mask `type & 0xf` catches flag-ORed sockets.
  3. **UDP IPv6 denied (`EACCES`):** `socket.socket(AF_INET6, SOCK_DGRAM)` fails with `PermissionError` (`EACCES`).
  4. **MPTCP denied (`EACCES`):** `socket.socket(AF_INET, SOCK_STREAM, 262)` fails with `PermissionError` (`EACCES`) — closes `landlock-lsm/linux#54`.
  5. **RAW IP denied (`EACCES`):** `socket.socket(AF_INET, SOCK_RAW, socket.IPPROTO_ICMP)` fails with `PermissionError` (`EACCES`, not solely `EPERM` from missing `CAP_NET_RAW`).
  6. **No regressions on allowed paths:** `socket.socket(AF_UNIX, SOCK_DGRAM)` remains allowed by seccomp (for local pytest/IPC plumbing), classic `AF_INET` `SOCK_STREAM` creation still succeeds while TCP `connect()` stays kernel-denied by Landlock (`EACCES`), and `caps` truthfully reports `seccomp_net=True` (and `allow_net=True` leaves UDP allowed).
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Add a clean helper `_install_seccomp_net_filter(libc) -> tuple[bool, str]` in `src/harness_first/common/_landlock_exec.py`:
     - Only active when `spec.get("net", True)` is True and `platform.machine() == "x86_64"` (on other architectures, skip cleanly and report `seccomp_net=False` in `caps`).
     - Builds the classic BPF program filtering `AUDIT_ARCH_X86_64` + `__NR_socket (41)` on `args[0] in (AF_INET=2, AF_INET6=10)`:
       - `(args[1] & 0xf) in (SOCK_DGRAM=2, SOCK_RAW=3)` -> `SECCOMP_RET_ERRNO | EACCES`
       - `args[2] == 262 (IPPROTO_MPTCP)` -> `SECCOMP_RET_ERRNO | EACCES`
       - All other syscalls/sockets -> `SECCOMP_RET_ALLOW`
     - Installs after `PR_SET_NO_NEW_PRIVS` and Landlock `restrict_self` (or before `execvpe`, keeping `buf` alive through the `prctl` call!).
  2. Surface `seccomp_net` in the `caps` dict written to `caps_file` and reflect it honestly in `isolation.py` capability descriptions (e.g. `udp/raw/mptcp denied via seccomp-bpf`).
  3. Document the Landlock + Seccomp-BPF layered confinement in `README.md`.
  4. Run `uv run pytest tests/test_seccomp_net.py tests/test_isolation.py -q` and full `uv run pytest -q` — all pass.
- **stage-3:** Write `.factory/receipts/r18_seccomp_bpf_net_closure.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (`ctypes`, `struct`, `errno`, `platform`). No `python-seccomp` / `libseccomp` dependency.
- Must NOT require `CAP_SYS_ADMIN` or unprivileged user namespaces (`apparmor_restrict_unprivileged_userns = 1` on host).
- Must compose cleanly with `r17` (`LANDLOCK_RULE_NET_PORT` TCP allowlist): seccomp blocks UDP/RAW/MPTCP at `socket()` creation while Landlock continues to govern classic TCP `connect()`/`bind()`.
- Public repo hygiene: NEVER write absolute `/home/<user>/...` paths in code, tests, tickets, or receipt fences.

## Measured state (do not re-derive)
- Baseline HEAD: `6af3eae` (plus Phase 2.1 Front Door). Host kernel: `x86_64` Linux `7.0.0-44-generic`, `apparmor_restrict_unprivileged_userns = 1`, Landlock ABI v8 (`{'mode': 'full', 'net': True, 'abi': 8, 'scopes': True}`), live seccomp-BPF probe verified `PR_SET_SECCOMP` (`<HBBI` + `<H6xQ`) returns `EACCES` on UDP_v4, UDP_v4_NONBLOCK, UDP_v6, and MPTCP_v4 while allowing TCP_v4 and UNIX_DGRAM.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r18: Stdlib Seccomp-BPF Network Closure (UDP + RAW + MPTCP)

## What PASS proves
<one paragraph with measured counts: UDP IPv4, UDP+SOCK_NONBLOCK|SOCK_CLOEXEC, UDP IPv6, MPTCP (proto 262), and RAW IP all kernel-denied with EACCES under allow_net=False without userns/root; AF_UNIX and Landlock TCP confinement preserved; allow_net=True unaffected; caps_file reports seccomp_net=True; full pytest suite count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_seccomp_net.py tests/test_isolation.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- `x86_64` BPF audit arch only; non-`x86_64` hosts degrade cleanly with `seccomp_net=False` reported truthfully in `caps`.
- Pathname `AF_UNIX` connect confinement remains governed by Landlock filesystem path allowlists (dedicated UNIX connect rules require Landlock ABI v9+); `AF_PACKET` / `AF_NETLINK` non-IP families are outside this rung's `AF_INET`/`AF_INET6` socket filter scope.
```
