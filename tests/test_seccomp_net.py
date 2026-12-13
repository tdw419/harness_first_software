"""r18 — stdlib seccomp-BPF network closure: UDP / RAW / MPTCP denied.

Landlock ABI v8 confines classic TCP (ABI >= 4) and abstract UNIX
socket / signal scopes (ABI >= 6) but does NOT restrict UDP, raw IP
sockets, or Multipath TCP (landlock-lsm/linux#54). This rung closes
those gaps with a classic-BPF seccomp filter installed next to the
Landlock ruleset — no root, no user namespaces.

All enforcement tests skip cleanly on hosts where the live probe
refuses Landlock or the architecture is not x86_64 — a skip is honest,
a false claim is not.
"""
from __future__ import annotations

import errno
import platform
import socket
import subprocess
import sys

import pytest

from harness_first.common.isolation import (
    IsolationLevel,
    _landlock_enforces,
    landlock_caps,
    wrap_cmd,
)

HAS_LANDLOCK = (
    sys.platform.startswith("linux")
    and platform.machine() == "x86_64"
    and _landlock_enforces()
)
LL = pytest.mark.skipif(not HAS_LANDLOCK, reason="landlock not enforceable")

IPPROTO_MPTCP = 262

_PROBE_CHILD = (
    "import errno, socket, sys\n"
    "cases = [\n"
    "    ('UDP_V4', lambda: socket.socket(socket.AF_INET, socket.SOCK_DGRAM)),\n"
    "    ('UDP_V4_FLAGS', lambda: socket.socket(\n"
    "        socket.AF_INET,\n"
    "        socket.SOCK_DGRAM | socket.SOCK_NONBLOCK | socket.SOCK_CLOEXEC)),\n"
    "    ('UDP_V6', lambda: socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)),\n"
    f"    ('MPTCP_V4', lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM, {IPPROTO_MPTCP})),\n"
    "    ('RAW_V4_ICMP', lambda: socket.socket(\n"
    "        socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)),\n"
    "    ('UNIX_DGRAM', lambda: socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)),\n"
    "    ('TCP_V4', lambda: socket.socket(socket.AF_INET, socket.SOCK_STREAM)),\n"
    "]\n"
    "for name, factory in cases:\n"
    "    try:\n"
    "        s = factory()\n"
    "        print(name + ':OK')\n"
    "        s.close()\n"
    "    except OSError as exc:\n"
    "        print(name + ':DENIED:' + str(exc.errno))\n"
)


def _run_wrapped(child: str, **kwargs) -> subprocess.CompletedProcess:
    cmd = wrap_cmd(IsolationLevel.LANDLOCK, [sys.executable, "-c", child],
                   allow_net=False, ro_paths=["/"], rw_paths=[], **kwargs)
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


def _results(proc: subprocess.CompletedProcess) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in proc.stdout.splitlines():
        if ":" in line:
            key, _, rest = line.partition(":")
            out[key] = rest
    return out


def _assert_eaccs_denied(res: dict[str, str], name: str) -> None:
    """Denied specifically with EACCES (13) — the seccomp ERRNO|13
    signature. EPERM would mean the host capability check answered, not
    our filter, and the rung is not landed."""
    assert res.get(name) == f"DENIED:{errno.EACCES}", (
        f"{name}: expected DENIED:{errno.EACCES}, got {res.get(name)!r}"
    )


@LL
def test_udp_ipv4_denied_eaccs():
    proc = _run_wrapped(_PROBE_CHILD)
    assert proc.returncode == 0, proc.stderr[-300:]
    _assert_eaccs_denied(_results(proc), "UDP_V4")


@LL
def test_udp_with_socket_flags_denied_eaccs():
    """The BPF mask compares type & 0xf, so flag-ORed creation paths
    (SOCK_NONBLOCK | SOCK_CLOEXEC — what CPython's internals and most
    runtime plumbing actually issue) must be caught too."""
    proc = _run_wrapped(_PROBE_CHILD)
    assert proc.returncode == 0, proc.stderr[-300:]
    _assert_eaccs_denied(_results(proc), "UDP_V4_FLAGS")


@LL
def test_udp_ipv6_denied_eaccs():
    proc = _run_wrapped(_PROBE_CHILD)
    assert proc.returncode == 0, proc.stderr[-300:]
    _assert_eaccs_denied(_results(proc), "UDP_V6")


@LL
def test_mptcp_denied_eaccs():
    """IPPROTO_MPTCP (262) — Landlock ABI v8 ignores it entirely
    (landlock-lsm/linux#54); seccomp must close it."""
    proc = _run_wrapped(_PROBE_CHILD)
    assert proc.returncode == 0, proc.stderr[-300:]
    _assert_eaccs_denied(_results(proc), "MPTCP_V4")


@LL
def test_raw_ip_denied_eaccs_not_eperm():
    """RAW IP must be denied with EACCES from the seccomp filter, NOT
    solely EPERM from a missing CAP_NET_RAW — otherwise a host that
    grants CAP_NET_RAW would silently leak raw sockets."""
    proc = _run_wrapped(_PROBE_CHILD)
    assert proc.returncode == 0, proc.stderr[-300:]
    _assert_eaccs_denied(_results(proc), "RAW_V4_ICMP")


@LL
def test_no_regression_allowed_paths():
    """AF_UNIX DGRAM stays open (local IPC plumbing), classic TCP
    socket() creation succeeds while connect() remains Landlock-denied
    (EACCES), and caps truthfully report seccomp_net=True."""
    proc = _run_wrapped(_PROBE_CHILD)
    assert proc.returncode == 0, proc.stderr[-300:]
    res = _results(proc)
    assert res.get("UNIX_DGRAM") == "OK", res
    assert res.get("TCP_V4") == "OK", res

    connect_child = (
        "import socket\n"
        "s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)\n"
        "try:\n"
        "    s.connect(('127.0.0.1', 9))\n"
        "    print('CONNECT_ALLOWED')\n"
        "except PermissionError:\n"
        "    print('CONNECT_DENIED')\n"
    )
    proc = _run_wrapped(connect_child)
    assert proc.returncode == 0, proc.stderr[-300:]
    assert "CONNECT_DENIED" in proc.stdout

    caps = landlock_caps()
    assert caps.get("seccomp_net") is True, caps


@LL
def test_allow_net_true_leaves_udp_allowed():
    """allow_net=True bypasses the shim entirely (parent contract since
    r17) — UDP creation must stay untouched there."""
    cmd = wrap_cmd(IsolationLevel.LANDLOCK,
                   [sys.executable, "-c", _PROBE_CHILD], allow_net=True)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, proc.stderr[-300:]
    res = _results(proc)
    assert res.get("UDP_V4") == "OK", res
