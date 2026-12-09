#!/usr/bin/env python3
"""Standalone Tier-2 extension runner (child process).

Deliberately self-contained (no package imports) so the parent can launch
it by absolute path in a stripped environment. Responsibilities:

1. Redirect sys.stdout to sys.stderr before loading/running the extension
   so extension prints can never corrupt or spoof the result envelope.
2. Receive the init payload (arg, rlimits, optional expected_sha256) over
   the inherited socketpair rather than argv (no secret leakage via cmdline).
3. Apply resource limits (RLIMIT_AS / RLIMIT_CPU / RLIMIT_NPROC /
   RLIMIT_FSIZE / RLIMIT_NOFILE) — an extension cannot allocate, compute,
   fork or write its way out of trouble.
4. Load the extension bytes from the pinned path, verifying expected_sha256
   when provided before compiling and executing those exact bytes.
5. Expose `ctx`, whose ONLY power is invoking broker capabilities over the
   socketpair inherited from the parent. No ambient authority: if the
   broker didn't grant it, the extension cannot do it.
6. Emit exactly one JSON result line on the dedicated result fd.
"""
from __future__ import annotations

import hashlib
import json
import os
import resource
import socket
import sys
import traceback
import types


def _apply_limits(memory_mb: int, cpu_s: int) -> None:
    mem = memory_mb * 1024 * 1024
    resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_s, cpu_s + 1))
    resource.setrlimit(resource.RLIMIT_NPROC, (16, 16))
    resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))


class CapabilityDeniedError(RuntimeError):
    pass


class HostContext:
    """The extension's ONLY interface to the host: broker-mediated calls."""

    def __init__(self, sock_fd: int):
        self._sock = socket.socket(fileno=sock_fd)
        self._buf = b""

    def _recv_line(self) -> dict:
        while b"\n" not in self._buf:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise RuntimeError("host closed capability channel")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        return json.loads(line)

    def invoke(self, token: str, method: str, **params):
        request = json.dumps(
            {"token": token, "method": method, "params": params},
            default=str,
        ).encode("utf-8") + b"\n"
        self._sock.sendall(request)
        response = self._recv_line()
        if not response.get("ok"):
            raise CapabilityDeniedError(str(response.get("error")))
        return response.get("value")


def _load_extension(ext_path: str, expected_sha256: str | None = None):
    with open(ext_path, "rb") as f:
        raw = f.read()
    if expected_sha256 is not None:
        actual = hashlib.sha256(raw).hexdigest()
        if actual != expected_sha256:
            raise RuntimeError(
                f"sha256 mismatch for {ext_path}: expected {expected_sha256}, got {actual}"
            )
    code = compile(raw, ext_path, "exec")
    module = types.ModuleType("hfs_extension")
    module.__file__ = ext_path
    exec(code, module.__dict__)
    return module


def main() -> int:
    sock_fd = int(sys.argv[1])
    result_fd = int(sys.argv[2])
    ext_path = sys.argv[3]
    entry_name = sys.argv[4]

    # Reserve result_fd exclusively for the single JSON envelope and send all
    # extension stdout output to stderr so prints cannot spoof/corrupt results.
    result_stream = os.fdopen(result_fd, "w", encoding="utf-8")
    sys.stdout = sys.stderr

    try:
        ctx = HostContext(sock_fd)
        payload = ctx._recv_line()
        _apply_limits(
            int(payload.get("memory_mb", 256)),
            int(payload.get("cpu_s", 5)),
        )
        module = _load_extension(
            ext_path,
            expected_sha256=payload.get("expected_sha256"),
        )
        entry = getattr(module, entry_name)
        value = entry(ctx, payload.get("arg"))
        result_stream.write(
            json.dumps({"ok": True, "value": value}, default=str) + "\n"
        )
        result_stream.flush()
        return 0
    except Exception as exc:
        result_stream.write(
            json.dumps(
                {
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc(limit=6),
                }
            )
            + "\n"
        )
        result_stream.flush()
        return 1
    finally:
        try:
            result_stream.close()
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main())
