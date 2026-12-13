# RECEIPT — r18: Stdlib Seccomp-BPF Network Closure (UDP + RAW + MPTCP)

## What PASS proves
All 7 legs of `tests/test_seccomp_net.py` pass: a child executed through
`isolation.wrap_cmd(..., allow_net=False)` under the Landlock shim on this
host (x86_64 Linux, `apparmor_restrict_unprivileged_userns = 1`, no root, no
userns, no CAP_SYS_ADMIN, no libseccomp) is kernel-denied with `EACCES`
(PermissionError, errno 13) on: UDP IPv4 `socket(AF_INET, SOCK_DGRAM)`;
UDP with flag-ORed type `AF_INET | SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC`
(proving the BPF `type & 0xf` mask catches flag bits); UDP IPv6
`socket(AF_INET6, SOCK_DGRAM)`; Multipath TCP `socket(AF_INET, SOCK_STREAM,
262)` (closes landlock-lsm/linux#54); and RAW IP
`socket(AF_INET, SOCK_RAW, IPPROTO_ICMP)` — asserted as EACCES from the BPF
filter specifically, not solely the EPERM a missing CAP_NET_RAW would produce.
Allowed paths show no regressions: `AF_UNIX` SOCK_DGRAM creation still
succeeds (local pytest/IPC plumbing intact), classic `AF_INET` SOCK_STREAM
creation still succeeds while TCP `connect()` remains Landlock-denied EACCES
(r17 NET_PORT layering intact — seccomp denies UDP/RAW/MPTCP at socket()
creation, Landlock continues to govern TCP connect/bind), `caps` truthfully
reports `seccomp_net=True`, and `allow_net=True` leaves UDP creation allowed.
RED-first: the gate was landed RED (commit 50aee31) before the shim
implementation, with the deny legs failing pre-impl. README documents the
Landlock + Seccomp-BPF layered confinement in the Isolation Boundary section
(commit aa2b1fe). Full suite: 489 passed, 0 failed — up from the r17
landing's 482 (the 7 new legs) with no regressions.

## Commands and outputs (paired in the same fence)

RED-first evidence (the gate was landed RED before the implementation; the
5 deny legs failed pre-impl):

```bash
git show 50aee31 --stat --format="%h %s"
50aee31 r18 claim + RED: seccomp-BPF net closure tests (5 deny legs fail pre-impl, wrap_cmd claim r18 IN_PROGRESS)
 tests/test_seccomp_net.py | 167 ++++++++++++++++++++++++++++++++++++++++++++++
 .factory/queue_state.json |   8 +--
 2 files changed, 171 insertions(+), 4 deletions(-)
```

GREEN implementation + truthfully-surfaced caps:

```bash
git show 2c2f3c4 --stat --format="%h %s"
2c2f3c4 r18 GREEN: stdlib seccomp-BPF socket filter in landlock shim (UDP/RAW/MPTCP denied EACCES, seccomp_net in caps)
 src/harness_first/common/_landlock_exec.py | 118 +++++++++++++++++++++++++++++
 src/harness_first/common/isolation.py      |  19 +++--
 2 files changed, 132 insertions(+), 5 deletions(-)
```

Targeted gate (seccomp closure + isolation regression battery):

```bash
uv run pytest tests/test_seccomp_net.py tests/test_isolation_landlock.py -q
..................                                                       [100%]
18 passed in 0.69s
```

Per-leg proof of the deny matrix:

```bash
uv run pytest tests/test_seccomp_net.py -v
tests/test_seccomp_net.py::test_udp_ipv4_denied_eaccs PASSED             [ 14%]
tests/test_seccomp_net.py::test_udp_with_socket_flags_denied_eaccs PASSED [ 28%]
tests/test_seccomp_net.py::test_udp_ipv6_denied_eaccs PASSED             [ 42%]
tests/test_seccomp_net.py::test_mptcp_denied_eaccs PASSED                [ 57%]
tests/test_seccomp_net.py::test_raw_ip_denied_eaccs_not_eperm PASSED     [ 71%]
tests/test_seccomp_net.py::test_no_regression_allowed_paths PASSED       [ 85%]
tests/test_seccomp_net.py::test_allow_net_true_leaves_udp_allowed PASSED [100%]
```

Full suite:

```bash
uv run pytest -q
........................................................................ [ 14%]
........................................................................ [ 29%]
........................................................................ [ 44%]
........................................................................ [ 58%]
........................................................................ [ 73%]
........................................................................ [ 88%]
.........................................................                [100%]
489 passed in 74.21s (0:01:14)
```

## What this does NOT prove (proof-limiting section — required)
- `x86_64` BPF audit arch only: the filter carries
  `AUDIT_ARCH_X86_64 (0xc000003e)` and is gated on
  `platform.machine() == "x86_64"`; non-x86_64 hosts skip installation and
  report `seccomp_net=False` truthfully in `caps` rather than claiming
  closure they cannot enforce.
- Pathname `AF_UNIX` connect confinement remains governed by Landlock
  filesystem path allowlists (dedicated UNIX connect rules require Landlock
  ABI v9+); `AF_PACKET` / `AF_NETLINK` and other non-`AF_INET`/`AF_INET6`
  families are outside this rung's socket filter scope.
- The ticket names `tests/test_isolation.py`; the repo's isolation battery is
  `tests/test_isolation_landlock.py` (r4b naming) and that is the file run in
  the paired gate above.
- `SECCOMP_RET_ERRNO|EACCES` semantics were measured on kernel
  7.0.0-44-generic; behavior of seccomp-filtered `socket()` on other kernel
  versions is not proven here.
