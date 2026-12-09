"""Shared isolation ladder — the single source of truth for "how confined
is an untrusted subprocess, honestly?"

Levels (probed at runtime, never assumed):
  bwrap        — bubblewrap, full namespace confinement
  unshare_net  — unshare -rn (user + network namespace)
  plain        — stripped env + rlimits; honest wall on hosts where
                 AppArmor blocks unprivileged user namespaces

Whatever level ACHIEVES its probe is what callers must report. Degraded
isolation is a fact to surface to the human decision card, never to
silently swallow.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from enum import Enum


class IsolationLevel(str, Enum):
    BWRAP = "bwrap"
    UNSHARE_NET = "unshare_net"
    PLAIN = "plain"


def probe(allow_net: bool = False) -> IsolationLevel:
    """Best available confinement. With allow_net=True the ladder only
    offers bwrap/unshare WITHOUT network unsharing (for workloads like
    pip that legitimately need net); default is network-disabled."""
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


def wrap_cmd(level: IsolationLevel, cmd: list[str], allow_net: bool = False) -> list[str]:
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
