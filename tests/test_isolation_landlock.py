"""r4 — Landlock isolation tier: live-probed enforcement, honest caps.

All enforcement tests skip cleanly on hosts where the live probe
refuses landlock — a skip is honest, a false claim is not.
"""
from __future__ import annotations

import socket
import subprocess

import pytest

from harness_first.common.isolation import (
    IsolationLevel,
    _landlock_enforces,
    landlock_caps,
    landlock_shim_cmd,
    probe,
    wrap_cmd,
    _landlock_spec,
)

HAS_LANDLOCK = _landlock_enforces()
LL = pytest.mark.skipif(not HAS_LANDLOCK, reason="landlock not enforceable")


def _run(cmd, timeout=30):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def test_probe_advertises_only_proven_levels():
    level = probe(allow_net=False)
    assert isinstance(level, IsolationLevel)
    if HAS_LANDLOCK:
        assert level is IsolationLevel.LANDLOCK
    else:
        assert level in (IsolationLevel.BWRAP, IsolationLevel.UNSHARE_NET,
                         IsolationLevel.PLAIN)


def test_caps_honest_shape():
    caps = landlock_caps()
    assert caps["mode"] in ("full", "read_only", "none")
    if HAS_LANDLOCK:
        assert caps["mode"] in ("full", "read_only")
        assert isinstance(caps["net"], bool)
        assert isinstance(caps["scopes"], bool)
        assert caps["abi"] >= 1


@LL
def test_tcp_connect_and_bind_denied(tmp_path):
    child = (
        "import socket\n"
        "for op in ('connect', 'bind'):\n"
        "    s = socket.socket()\n"
        "    try:\n"
        "        if op == 'connect':\n"
        "            s.connect(('127.0.0.1', 9))\n"
        "        else:\n"
        "            s.bind(('127.0.0.1', 9099))\n"
        "        print(op.upper() + '_ALLOWED')\n"
        "    except PermissionError:\n"
        "        print(op.upper() + '_DENIED')\n"
    )
    cmd = wrap_cmd(IsolationLevel.LANDLOCK, ["python3", "-c", child],
                   allow_net=False, ro_paths=["/"], rw_paths=[])
    proc = _run(cmd)
    assert proc.returncode == 0, proc.stderr[-300:]
    assert "CONNECT_DENIED" in proc.stdout
    assert "BIND_DENIED" in proc.stdout


@LL
def test_ro_allowlist_readable_writes_not_confirmed(tmp_path):
    """Reads under the ro allowlist work; the caps report — not an
    assumption — decides whether writes are claimed as confined."""
    canary = tmp_path / "ok.txt"
    canary.write_text("hello")
    child = (
        "import sys\n"
        "data = open(sys.argv[1]).read()\n"
        "print('READ_OK' if data == 'hello' else 'READ_BAD')\n"
    )
    cmd = wrap_cmd(IsolationLevel.LANDLOCK, ["python3", "-c", child,
                                             str(canary)],
                   allow_net=False, ro_paths=["/", str(tmp_path)], rw_paths=[])
    proc = _run(cmd)
    assert proc.returncode == 0, proc.stderr[-300:]
    assert "READ_OK" in proc.stdout
    # read_only tier: shim must have told the truth about writes
    if landlock_caps()["mode"] == "read_only":
        assert "writes NOT confined" in _honest_label()


@LL
def test_full_tier_allows_devnull_bit_bucket(tmp_path):
    """/dev/null is the POSIX bit bucket: pytest >= 9 opens it O_WRONLY
    at configure time (LoggingPlugin's default log-file handler), so a
    full-tier sandbox that cannot write it breaks every confined
    pytest run. Writes to /dev/null leak nothing — the kernel must
    allow them even with an empty rw allowlist."""
    spec = _landlock_spec(ro=["/"], rw=[], net=False,
                          scopes=False, tier="full")
    child = (
        "with open('/dev/null', 'w') as fh:\n"
        "    fh.write('bit bucket')\n"
        "print('DEVNULL_WRITE_OK')\n"
    )
    proc = _run(landlock_shim_cmd(spec, ["python3", "-c", child]))
    assert proc.returncode == 0, proc.stderr[-300:]
    assert "DEVNULL_WRITE_OK" in proc.stdout


@LL
def test_full_tier_confines_writes_two_state(tmp_path):
    """r4b TWO-STATE gate on the ``full`` tier: writes INSIDE the rw
    allowlist succeed (non-zero activity), writes OUTSIDE it (a ro-only
    tree) are denied EACCES by the kernel — not by a fallback shim."""
    rw = tmp_path / "rw"
    rw.mkdir()
    vault = tmp_path / "vault"          # ro-only sibling: the target to protect
    vault.mkdir()
    (vault / "outside.txt").write_text("target")
    spec = _landlock_spec(ro=["/"], rw=[str(rw)], net=False,
                          scopes=False, tier="full")
    inside = (
        f"open({str(rw / 'inside.txt')!r}, 'w').write('ok')\n"
        "print('INSIDE_WRITE_OK')\n"
    )
    proc = _run(landlock_shim_cmd(spec, ["python3", "-c", inside]))
    assert proc.returncode == 0, proc.stderr[-300:]
    assert "INSIDE_WRITE_OK" in proc.stdout
    assert (rw / "inside.txt").read_text() == "ok"

    spec = _landlock_spec(ro=["/"], rw=[str(rw)], net=False,
                          scopes=False, tier="full")
    outside = (
        "try:\n"
        f"    open({str(vault / 'outside.txt')!r}, 'a').write('x')\n"
        "    print('OUTSIDE_WRITE_ALLOWED')\n"
        "except PermissionError:\n"
        "    print('OUTSIDE_WRITE_DENIED')\n"
    )
    proc = _run(landlock_shim_cmd(spec, ["python3", "-c", outside]))
    assert proc.returncode == 0, proc.stderr[-300:]
    assert "OUTSIDE_WRITE_DENIED" in proc.stdout


@LL
def test_caps_report_real_abi_full_mode_with_net():
    """r4b: the probe must land on the full tier, report the REAL
    Landlock ABI version (not the errata bitmask 0xf), and keep TCP
    denial enabled when the caller did not allow net."""
    caps = landlock_caps()
    assert caps["mode"] == "full"
    assert caps["abi"] != 15        # 15 = CREATE_RULESET_ERRATA, not ABI
    assert caps["abi"] >= 1
    if caps["abi"] >= 4:
        assert caps["net"] is True


def _honest_label() -> str:
    from harness_first.pipeline.verifier import _net_isolation_label
    return _net_isolation_label(IsolationLevel.LANDLOCK)


@LL
def test_honest_label_names_the_level_and_kernel_limits():
    label = _honest_label()
    assert label.startswith("landlock_fs_tcp")
    if landlock_caps()["mode"] == "read_only":
        assert "writes NOT confined" in label
        assert f"abi {landlock_caps()['abi']}" in label
    else:
        assert "full fs rw/ro allowlists" in label


def test_shim_refuses_spec_without_tier(tmp_path):
    """A spec without a tier must exit 126 (ladder falls through), not
    crash with a traceback."""
    fd, spec = _mk(tmp_path, tier="")
    proc = _run(landlock_shim_cmd(spec, ["/bin/true"]), timeout=15)
    assert proc.returncode == 126
    assert "no valid tier" in proc.stderr


def _mk(tmp_path, tier):
    import json
    import os
    path = tmp_path / "spec.json"
    path.write_text(json.dumps({"ro": ["/"], "rw": [], "net": True,
                                "scopes": False, "caps_file": "",
                                "tier": tier}))
    return None, str(path)


def test_shim_refuses_stale_spec(tmp_path):
    """Single-use spec (shim unlinks it): re-running the same wrapped
    cmd must exit 126, not raise."""
    spec = _landlock_spec(ro=["/"], rw=[], net=False, scopes=False,
                          tier="read_only")
    first = _run(landlock_shim_cmd(spec, ["/bin/true"]), timeout=15)
    assert first.returncode == 0
    second = _run(landlock_shim_cmd(spec, ["/bin/true"]), timeout=15)
    assert second.returncode == 126


def test_plain_passthrough():
    cmd = ["echo", "hi"]
    assert wrap_cmd(IsolationLevel.PLAIN, cmd) is cmd
