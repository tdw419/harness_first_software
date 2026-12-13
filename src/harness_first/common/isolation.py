"""Shared isolation ladder — the single source of truth for "how confined
is an untrusted subprocess, honestly?"

Levels (probed at runtime, never assumed):
  landlock_fs_tcp — kernel Landlock (pure stdlib ctypes child shim):
                    default-deny FS with ro/rw allowlists, TCP
                    connect/bind denied at the kernel (ABI >= 4),
                    abstract-unix-socket + signal scopes handled
                    (ABI >= 6). On x86_64 hosts a classic-BPF seccomp
                    filter is installed alongside the ruleset so UDP
                    (SOCK_DGRAM), raw IP sockets and Multipath TCP
                    (IPPROTO_MPTCP — Landlock ABI v8 ignores all three,
                    landlock-lsm/linux#54) are denied EACCES at socket()
                    creation: udp/raw/mptcp denied via seccomp-bpf,
                    reported truthfully as caps["seccomp_net"]. NOT
                    netns — the name is the contract.
  bwrap        — bubblewrap, full namespace confinement
  unshare_net  — unshare -rn (user + network namespace)
  plain        — stripped env + rlimits; honest wall on hosts where
                 AppArmor blocks unprivileged user namespaces

Whatever level ACHIEVES its probe is what callers must report. Degraded
isolation is a fact to surface to the human decision card, never to
silently swallow.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from enum import Enum

_LANDLOCK_CACHE: bool | None = None
_LANDLOCK_CAPS: dict | None = None
_LANDLOCK_TIER: str = "read_only"


class IsolationLevel(str, Enum):
    LANDLOCK = "landlock_fs_tcp"
    BWRAP = "bwrap"
    UNSHARE_NET = "unshare_net"
    PLAIN = "plain"


def _landlock_spec(ro: list[str], rw: list[str], net: bool = True,
                   scopes: bool = True, caps_file: str = "",
                   tier: str = "read_only",
                   allow_tcp_ports: tuple[int, ...] = ()) -> str:
    fd, path = tempfile.mkstemp(prefix="hfs_landlock_", suffix=".json")
    with os.fdopen(fd, "w") as fh:
        json.dump({"ro": ro, "rw": rw, "net": net, "scopes": scopes,
                   "caps_file": caps_file, "tier": tier,
                   "allow_tcp_ports": sorted(allow_tcp_ports)}, fh)
    return path


_LANDLOCK_TIERS = ("full", "read_only_net", "read_only")


def landlock_caps() -> dict:
    """What the kernel ACTUALLY enforced in the live probe — never a
    guess. {"mode": "full"|"read_only", "net": bool, "abi": int}.
    ``read_only`` means only the degraded fallback tier enforced: reads
    are confined to the allowlist but writes are NOT confined —
    reported, never hidden."""
    _landlock_enforces()      # ensure probed
    return dict(_LANDLOCK_CAPS or {"mode": "none", "net": False, "abi": 0,
                                   "seccomp_net": False})


def landlock_shim_cmd(spec_path: str, cmd: list[str]) -> list[str]:
    """Prefix CMD with the child-side enforcement shim. The shim runs
    under THIS interpreter (harness_first is importable there); the
    sandboxed command may use any interpreter — it comes after ``--``."""
    return [sys.executable, "-m", "harness_first.common._landlock_exec",
            spec_path, "--"] + cmd


def _probe_landlock_tier(tier: str) -> dict | None:
    """Spawn the shim in a FRESH process with the given tier over a
    throwaway spec (ro=/, rw=tmpdir) running /bin/true. Returns the
    caps the shim reported (mode/net/scopes/abi) on success, else
    None. Fresh processes keep tiers independent: restrict_self is
    irreversible, so a refused candidate must not contaminate the next."""
    rw = tempfile.mkdtemp(prefix="hfs_llprobe_")
    caps_fd, caps_path = tempfile.mkstemp(prefix="hfs_llcaps_")
    os.close(caps_fd)
    spec = _landlock_spec(ro=["/"], rw=[rw], net=True, scopes=True,
                          caps_file=caps_path, tier=tier)
    try:
        proc = subprocess.run(
            landlock_shim_cmd(spec, ["/bin/true"]),
            capture_output=True, timeout=15,
        )
        if proc.returncode == 0 and os.path.exists(caps_path):
            with open(caps_path) as fh:
                caps = json.load(fh)
            if caps.get("mode") in ("full", "read_only"):
                return caps
        else:
            detail = proc.stderr.decode("utf-8", "replace").strip()[:200]
            print(f"[isolation] landlock tier {tier} refused: {detail}",
                  file=sys.stderr)
    except (subprocess.SubprocessError, OSError):
        pass
    finally:
        try:
            os.unlink(caps_path)
        except OSError:
            pass
    return None


def _landlock_enforces() -> bool:
    """Live probe: find the strongest enforcement tier the kernel
    actually honors (never just check the ABI number). Enforcement
    that succeeds is the only advertisement; the chosen tier is cached
    and wrap_cmd embeds it in every spec."""
    global _LANDLOCK_CACHE, _LANDLOCK_CAPS, _LANDLOCK_TIER
    if _LANDLOCK_CACHE is not None:
        return _LANDLOCK_CACHE
    _LANDLOCK_CACHE = False
    _LANDLOCK_CAPS = {"mode": "none", "net": False, "abi": 0,
                      "seccomp_net": False}
    for tier in _LANDLOCK_TIERS:
        caps = _probe_landlock_tier(tier)
        if caps is not None:
            _LANDLOCK_CACHE = True
            _LANDLOCK_CAPS = caps
            _LANDLOCK_TIER = tier
            break
    return _LANDLOCK_CACHE


def probe(allow_net: bool = False) -> IsolationLevel:
    """Best available confinement. With allow_net=True the ladder only
    offers bwrap/unshare WITHOUT network unsharing (for workloads like
    pip that legitimately need net); default is network-disabled. The
    landlock level is only offered when its live probe enforces fs+tcp
    together — the honest name is landlock_fs_tcp, not netns."""
    if not allow_net and _landlock_enforces():
        return IsolationLevel.LANDLOCK
    if shutil.which("bwrap"):
        args = [] if allow_net else ["--unshare-net"]
        try:
            subprocess.run(
                ["bwrap", "--dev", "/dev", "--proc", "/proc",
                 "--ro-bind", "/", "/", "--tmpfs", "/tmp"] + args
                + ["/bin/true"],
                capture_output=True, timeout=10, check=True,
            )
            return IsolationLevel.BWRAP
        except (subprocess.SubprocessError, OSError):
            pass
    if not allow_net and shutil.which("unshare"):
        try:
            subprocess.run(
                ["unshare", "-rnf", "/bin/true"],
                capture_output=True, timeout=10, check=True,
            )
            return IsolationLevel.UNSHARE_NET
        except (subprocess.SubprocessError, OSError):
            pass
    return IsolationLevel.PLAIN


def wrap_cmd(level: IsolationLevel, cmd: list[str], allow_net: bool = False,
             ro_paths: list[str] | None = None,
             rw_paths: list[str] | None = None,
             scopes: bool = True,
             allow_tcp_ports: tuple[int, ...] = ()) -> list[str]:
    """``allow_tcp_ports`` (r17) is the Tier-2 egress escape hatch: TCP
    CONNECT to exactly these ports stays kernel-allowed while every
    other destination is Landlock-denied. Default () = strictly
    zero-TCP — all existing callers (WorktreeVerifier gates, etc.)
    keep blanket network denial. Only meaningful with the LANDLOCK
    level on kernels with Landlock ABI >= 4; bind() is NEVER granted."""
    if level is IsolationLevel.LANDLOCK and not allow_net:
        _landlock_enforces()      # ensure tier probed
        spec = _landlock_spec(
            ro=ro_paths if ro_paths is not None else ["/"],
            rw=rw_paths if rw_paths is not None else [tempfile.gettempdir()],
            net=not allow_net, scopes=scopes, tier=_LANDLOCK_TIER,
            allow_tcp_ports=allow_tcp_ports)
        return landlock_shim_cmd(spec, cmd)
    if level is IsolationLevel.BWRAP:
        args = [] if allow_net else ["--unshare-net"]
        return ["bwrap", "--die-with-parent",
                "--ro-bind", "/", "/", "--dev", "/dev",
                "--proc", "/proc", "--tmpfs", "/tmp"] + args + cmd
    if level is IsolationLevel.UNSHARE_NET and not allow_net:
        return ["unshare", "-rnf"] + cmd
    return cmd


def probe_full(allow_net: bool = False) -> IsolationLevel:
    """Full-confinement probe (used by the extension sandbox): unshare
    everything, not just net. Kept as a distinct entry point so the two
    use cases stay explicit."""
    if shutil.which("bwrap"):
        try:
            subprocess.run(
                ["bwrap", "--unshare-all", "--ro-bind", "/", "/", "--dev", "/dev",
                 "/bin/true"],
                capture_output=True, timeout=10, check=True,
            )
            return IsolationLevel.BWRAP
        except (subprocess.SubprocessError, OSError):
            pass
    if not allow_net and shutil.which("unshare"):
        try:
            subprocess.run(
                ["unshare", "-rnf", "/bin/true"],
                capture_output=True, timeout=10, check=True,
            )
            return IsolationLevel.UNSHARE_NET
        except (subprocess.SubprocessError, OSError):
            pass
    return IsolationLevel.PLAIN


def wrap_cmd_full(level: IsolationLevel, cmd: list[str]) -> list[str]:
    if level is IsolationLevel.BWRAP:
        return ["bwrap", "--unshare-all", "--die-with-parent",
                "--ro-bind", "/", "/", "--dev", "/dev", "--tmpfs", "/tmp"] + cmd
    if level is IsolationLevel.UNSHARE_NET:
        return ["unshare", "-rnf"] + cmd
    return cmd


def python_cmd() -> str:
    return sys.executable
