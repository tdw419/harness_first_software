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

Host<->child protocol:
  - Unix socketpair (passed fd): carries the init payload (arg, rlimits,
    expected_sha256 — never passed on argv) followed by JSON
    {token, method, params} capability requests served by the parent
    against the Tier-1 capability broker.
  - Dedicated result pipe (passed fd): reserved exclusively for the
    runner's single JSON result line. Extension stdout is redirected to
    stderr inside the runner and never parsed for results.
"""
from __future__ import annotations

import json
import os
import selectors
import signal
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from enum import Enum  # re-exported for backwards compatibility
from pathlib import Path
from typing import Any

from ..common.isolation import (
    IsolationLevel,
    probe_full as _probe_isolation,
    wrap_cmd_full as _wrap_cmd,
)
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


def _format_exit_error(returncode: int | None) -> str:
    if returncode is None:
        return "child process terminated without returning a result"
    if returncode < 0:
        sig_num = -returncode
        try:
            sig_name = signal.Signals(sig_num).name
        except ValueError:
            sig_name = str(sig_num)
        return f"child terminated by signal {sig_name} (exit code {returncode})"
    if returncode != 0:
        return f"child exited with code {returncode}"
    return "child exited with code 0 without returning a result"


def _drain_fd(fd: int, limit: int = 1_048_576) -> bytes:
    chunks: list[bytes] = []
    total = 0
    while total < limit:
        try:
            data = os.read(fd, 65536)
        except (BlockingIOError, InterruptedError, OSError):
            break
        if not data:
            break
        chunks.append(data)
        total += len(data)
    return b"".join(chunks)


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
        timeout_s: float | None = None,
        memory_mb: int | None = None,
        cpu_s: int | None = None,
        expected_sha256: str | None = None,
    ) -> SandboxResult:
        timeout = timeout_s if timeout_s is not None else self.timeout_s
        payload = {
            "arg": arg,
            "memory_mb": memory_mb or self.memory_mb,
            "cpu_s": cpu_s or self.cpu_s,
            "expected_sha256": expected_sha256,
        }
        init_bytes = json.dumps(payload, default=str).encode("utf-8") + b"\n"

        host_sock, child_sock = socket.socketpair()
        result_r, result_w = os.pipe()
        result_w_open = True
        result_r_open = True
        try:
            child_fd = child_sock.fileno()
            cmd = [
                sys.executable,
                str(_RUNNER),
                str(child_fd),
                str(result_w),
                str(ext_path),
                entry,
            ]
            cmd = _wrap_cmd(self.isolation, cmd)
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
                pass_fds=(child_fd, result_w),
                close_fds=True,
            )
            child_sock.close()  # parent's copy; child holds it now
            os.close(result_w)
            result_w_open = False

            result, stderr_tail, timed_out = self._supervise(
                proc, host_sock, result_r, init_bytes, timeout
            )
            duration = time.monotonic() - start

            if timed_out:
                res = SandboxResult(
                    ok=False,
                    isolation=self.isolation.value,
                    duration_s=duration,
                    error="sandbox timeout: extension killed",
                    timed_out=True,
                    stderr_tail=stderr_tail,
                )
            elif result is None:
                res = SandboxResult(
                    ok=False,
                    isolation=self.isolation.value,
                    duration_s=duration,
                    value=None,
                    error=_format_exit_error(proc.returncode),
                    timed_out=False,
                    stderr_tail=stderr_tail,
                )
            else:
                res = SandboxResult(
                    ok=bool(result.get("ok")),
                    isolation=self.isolation.value,
                    duration_s=duration,
                    value=result.get("value"),
                    error=result.get("error"),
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
            if result_w_open:
                os.close(result_w)
            if result_r_open:
                os.close(result_r)

    # -- supervision loop ----------------------------------------------------

    def _supervise(
        self,
        proc: subprocess.Popen,
        host_sock: socket.socket,
        result_r: int,
        init_bytes: bytes,
        timeout: float,
    ) -> tuple[dict | None, str, bool]:
        """Serve capability requests while reading the reserved result pipe.

        Returns (result_dict_or_None, stderr_tail, timed_out).
        """
        host_sock.setblocking(False)
        os.set_blocking(result_r, False)
        assert proc.stdout is not None and proc.stderr is not None
        os.set_blocking(proc.stdout.fileno(), False)
        os.set_blocking(proc.stderr.fileno(), False)

        sel = selectors.DefaultSelector()
        sock_events = selectors.EVENT_READ | (
            selectors.EVENT_WRITE if init_bytes else 0
        )
        sel.register(host_sock, sock_events, "sock")
        sel.register(result_r, selectors.EVENT_READ, "result")
        sel.register(proc.stdout, selectors.EVENT_READ, "stdout")
        sel.register(proc.stderr, selectors.EVENT_READ, "stderr")

        def _unregister(fileobj) -> None:
            try:
                sel.unregister(fileobj)
            except (KeyError, ValueError):
                pass

        deadline = time.monotonic() + timeout
        sock_in_buf = b""
        sock_out_buf = init_bytes
        sock_registered = True
        result_buf = b""
        result_eof = False
        stderr_buf = b""
        timed_out = False

        try:
            while True:
                if not sel.get_map():
                    break
                if result_eof and (b"\n" in result_buf or proc.poll() is not None):
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                events = sel.select(timeout=min(0.05, remaining))
                for key, mask in events:
                    tag = key.data
                    if tag == "sock":
                        if (mask & selectors.EVENT_WRITE) and sock_out_buf:
                            try:
                                sent = host_sock.send(sock_out_buf)
                                sock_out_buf = sock_out_buf[sent:]
                                if not sock_out_buf and sock_registered:
                                    sel.modify(host_sock, selectors.EVENT_READ, "sock")
                            except (BlockingIOError, InterruptedError):
                                pass
                            except OSError:
                                _unregister(host_sock)
                                sock_registered = False
                                continue
                        if mask & selectors.EVENT_READ:
                            try:
                                chunk = host_sock.recv(65536)
                            except (BlockingIOError, InterruptedError):
                                continue
                            except OSError:
                                _unregister(host_sock)
                                sock_registered = False
                                continue
                            if not chunk:
                                _unregister(host_sock)
                                sock_registered = False
                                continue
                            sock_in_buf += chunk
                            while b"\n" in sock_in_buf:
                                line, sock_in_buf = sock_in_buf.split(b"\n", 1)
                                resp = self._serve_request(line)
                                sock_out_buf += (
                                    json.dumps(resp, default=str).encode("utf-8") + b"\n"
                                )
                            if sock_out_buf and sock_registered:
                                try:
                                    sent = host_sock.send(sock_out_buf)
                                    sock_out_buf = sock_out_buf[sent:]
                                except (BlockingIOError, InterruptedError):
                                    pass
                                except OSError:
                                    _unregister(host_sock)
                                    sock_registered = False
                                    continue
                                if sock_out_buf and sock_registered:
                                    sel.modify(
                                        host_sock,
                                        selectors.EVENT_READ | selectors.EVENT_WRITE,
                                        "sock",
                                    )
                    elif tag == "result":
                        try:
                            chunk = os.read(result_r, 65536)
                        except (BlockingIOError, InterruptedError):
                            continue
                        except OSError:
                            _unregister(result_r)
                            result_eof = True
                            continue
                        if not chunk:
                            _unregister(result_r)
                            result_eof = True
                        else:
                            result_buf += chunk
                    elif tag == "stdout":
                        # Extension stdout is drained and discarded; never parsed.
                        try:
                            chunk = os.read(proc.stdout.fileno(), 65536)
                        except (BlockingIOError, InterruptedError):
                            continue
                        except OSError:
                            _unregister(proc.stdout)
                            continue
                        if not chunk:
                            _unregister(proc.stdout)
                    elif tag == "stderr":
                        try:
                            chunk = os.read(proc.stderr.fileno(), 65536)
                        except (BlockingIOError, InterruptedError):
                            continue
                        except OSError:
                            _unregister(proc.stderr)
                            continue
                        if not chunk:
                            _unregister(proc.stderr)
                        else:
                            stderr_buf = (stderr_buf + chunk)[-8192:]

            if not result_eof and proc.poll() is None:
                timed_out = True
                proc.send_signal(signal.SIGKILL)

            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

            # Drain any bytes written right before exit
            result_buf += _drain_fd(result_r)
            stderr_buf = (stderr_buf + _drain_fd(proc.stderr.fileno()))[-8192:]
        finally:
            sel.close()
            try:
                proc.stdout.close()
            except OSError:
                pass
            try:
                proc.stderr.close()
            except OSError:
                pass

        result = self._parse_result_envelope(result_buf)
        stderr_tail = stderr_buf.decode("utf-8", errors="replace")[-2000:]
        return result, stderr_tail, timed_out

    @staticmethod
    def _parse_result_envelope(raw: bytes) -> dict | None:
        """Parse the single JSON envelope delivered over the reserved result fd."""
        text = raw.decode("utf-8", errors="replace").strip()
        if not text:
            return None
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if len(lines) != 1:
            return {
                "ok": False,
                "error": f"malformed runner result envelope ({len(lines)} lines)",
            }
        try:
            parsed = json.loads(lines[0])
        except json.JSONDecodeError as exc:
            return {
                "ok": False,
                "error": f"malformed runner result JSON: {exc}",
            }
        if not isinstance(parsed, dict) or "ok" not in parsed:
            return {
                "ok": False,
                "error": "malformed runner result envelope: missing 'ok' field",
            }
        return parsed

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
