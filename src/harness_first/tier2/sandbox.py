"""Subprocess sandbox (Tier 2) — where synthesized extensions actually run.

Isolation ladder (honest, probed at construction, reported per result):
  1. bwrap    — full namespace confinement (preferred)
  2. unshare  — user+network namespace confinement
  3. plain    — stripped env + rlimits + capability-only host access

Whatever level is ACHIEVED is what the result reports — no pretending.
On hosts where AppArmor blocks unprivileged user namespaces (bwrap and
unshare both fail), the honest wall is `plain`: capability-scoped API
surface, resource limits, timeout kill, and the static egress scan at
staging time. That is containment-by-construction, not a hard security
boundary against actively malicious code — and the result says so.

Host<->child protocol: a Unix socketpair (passed fd). The child's ONLY
host access is JSON {token, method, params} requests served by the parent
against the Tier-1 capability broker. Default deny holds across the
process boundary.
"""
from __future__ import annotations

import json
import os
import selectors
import shutil
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from enum import Enum  # re-exported for backwards compatibility
from pathlib import Path
from typing import Any

from ..common.isolation import IsolationLevel, probe_full as _probe_isolation, wrap_cmd_full as _wrap_cmd
from ..tier1.capabilities import CapabilityBroker, CapabilityDenied

_RUNNER = Path(__file__).with_name("runner_stub.py")

__all__ = ["IsolationLevel", "SandboxResult", "SubprocessSandbox"]


@dataclass
class SandboxResult:
    ok: bool
    isolation: str
    duration_s: float
    value: Any = None
    error: str | None = None
    timed_out: bool = False
    stderr_tail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "isolation": self.isolation,
            "duration_s": round(self.duration_s, 4),
            "value": self.value,
            "error": self.error,
            "timed_out": self.timed_out,
        }


def _probe_isolation() -> IsolationLevel:
    """Best available confinement, honestly probed (cached per process)."""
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
    if shutil.which("unshare"):
        try:
            subprocess.run(
                ["unshare", "-rnf", "/bin/true"],
                capture_output=True, timeout=10, check=True,
            )
            return IsolationLevel.UNSHARE_NET
        except (subprocess.SubprocessError, OSError):
            pass
    return IsolationLevel.PLAIN


def _wrap_cmd(level: IsolationLevel, cmd: list[str]) -> list[str]:
    if level is IsolationLevel.BWRAP:
        return ["bwrap", "--unshare-all", "--die-with-parent",
                "--ro-bind", "/", "/", "--dev", "/dev", "--tmpfs", "/tmp"] + cmd
    if level is IsolationLevel.UNSHARE_NET:
        return ["unshare", "-rnf"] + cmd
    return cmd


class SubprocessSandbox:
    def __init__(
        self,
        broker: CapabilityBroker,
        scratch_dir: str | Path,
        timeout_s: float = 10.0,
        memory_mb: int = 256,
        cpu_s: int = 5,
        log=None,
    ):
        self.broker = broker
        self.scratch = Path(scratch_dir)
        self.scratch.mkdir(parents=True, exist_ok=True)
        self.timeout_s = timeout_s
        self.memory_mb = memory_mb
        self.cpu_s = cpu_s
        self.log = log
        self.isolation = _probe_isolation()

    # -- public API --------------------------------------------------------

    def run(
        self,
        ext_path: str | Path,
        entry: str = "run",
        arg: Any = None,
        tokens: list[str] | None = None,
        timeout_s: float | None = None,
        memory_mb: int | None = None,
        cpu_s: int | None = None,
    ) -> SandboxResult:
        timeout = timeout_s if timeout_s is not None else self.timeout_s
        payload = {
            "arg": arg,
            "memory_mb": memory_mb or self.memory_mb,
            "cpu_s": cpu_s or self.cpu_s,
        }
        cmd = [
            sys.executable, str(_RUNNER),
            "SOCKFD", str(ext_path), entry, json.dumps(payload, default=str),
        ]
        cmd = _wrap_cmd(self.isolation, cmd)

        host_sock, child_sock = socket.socketpair()
        try:
            child_fd = child_sock.fileno()
            cmd[cmd.index("SOCKFD")] = str(child_fd)
            env = {
                "PATH": "/usr/bin:/bin",
                "PYTHONDONTWRITEBYTECODE": "1",
                "HOME": str(self.scratch),
            }
            start = time.monotonic()
            proc = subprocess.Popen(
                cmd,
                cwd=str(self.scratch),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                pass_fds=(child_fd,),
                close_fds=True,
            )
            child_sock.close()  # parent's copy; child holds it now

            result, stdout_text, timed_out = self._supervise(
                proc, host_sock, timeout
            )
            duration = time.monotonic() - start
            try:
                _rest = proc.communicate(timeout=5)
                stderr_tail = (_rest[1] or b"").decode(errors="replace")[-2000:]
            except subprocess.TimeoutExpired:
                proc.kill()
                _rest = proc.communicate()
                stderr_tail = (_rest[1] or b"").decode(errors="replace")[-2000:]

            if timed_out:
                res = SandboxResult(
                    ok=False, isolation=self.isolation.value,
                    duration_s=duration, error="sandbox timeout: extension killed",
                    timed_out=True, stderr_tail=stderr_tail,
                )
            else:
                res = SandboxResult(
                    ok=result is not None and bool(result.get("ok")),
                    isolation=self.isolation.value,
                    duration_s=duration,
                    value=result.get("value") if result else None,
                    error=result.get("error") if result else None,
                    stderr_tail=stderr_tail,
                )
            if self.log is not None:
                self.log.emit(
                    "sandbox.run",
                    ext=str(ext_path),
                    entry=entry,
                    **res.to_dict(),
                )
            return res
        finally:
            host_sock.close()
            child_sock.close()

    # -- supervision loop ----------------------------------------------------

    def _supervise(self, proc, host_sock, timeout: float):
        """Serve capability requests while watching for the result line.

        Returns (result_dict_or_None, full_stdout, timed_out).
        """
        host_sock.settimeout(0.0)
        sel = selectors.DefaultSelector()
        sel.register(host_sock, selectors.EVENT_READ, "sock")
        sel.register(proc.stdout, selectors.EVENT_READ, "stdout")

        deadline = time.monotonic() + timeout
        sock_buf = b""
        out_buf = b""
        result: dict | None = None
        timed_out = False

        while time.monotonic() < deadline:
            remaining = deadline - time.monotonic()
            events = sel.select(timeout=max(0.01, remaining))
            for key, _ in events:
                if key.data == "sock":
                    try:
                        chunk = host_sock.recv(65536)
                    except (BlockingIOError, InterruptedError):
                        continue
                    if not chunk:
                        continue
                    sock_buf += chunk
                    while b"\n" in sock_buf:
                        line, sock_buf = sock_buf.split(b"\n", 1)
                        resp = self._serve_request(line)
                        try:
                            host_sock.sendall(
                                json.dumps(resp, default=str).encode() + b"\n"
                            )
                        except OSError:
                            pass
                else:
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        continue
                    out_buf += chunk
                    for line in out_buf.split(b"\n"):
                        candidate = self._parse_result_line(line)
                        if candidate is not None:
                            result = candidate
                    # keep only the trailing partial line
                    out_buf = out_buf.rsplit(b"\n", 1)[-1]
                if result is not None:
                    break
            if result is not None:
                break

        if result is None and proc.poll() is None:
            timed_out = True
            proc.send_signal(signal.SIGKILL)

        full_stdout = out_buf.decode(errors="replace")
        sel.close()
        return result, full_stdout, timed_out

    @staticmethod
    def _parse_result_line(line: bytes) -> dict | None:
        """The protocol result is the last stdout line that parses as an
        envelope with an 'ok' key — junk prints from the extension are
        tolerated but ignored."""
        text = line.decode(errors="replace").strip()
        if not text:
            return None
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            return None
        if isinstance(parsed, dict) and "ok" in parsed:
            return parsed
        return None

    def _serve_request(self, line: bytes) -> dict:
        try:
            request = json.loads(line.decode(errors="replace"))
            token = request["token"]
            method = request["method"]
            params = request.get("params", {})
            value = self.broker.invoke(token, method, **params)
            return {"ok": True, "value": value}
        except CapabilityDenied as exc:
            return {"ok": False, "error": f"capability denied: {exc}"}
        except Exception as exc:
            return {"ok": False, "error": f"broker error: {type(exc).__name__}: {exc}"}
