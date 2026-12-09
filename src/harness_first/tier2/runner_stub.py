#!/usr/bin/env python3
"""Standalone Tier-2 extension runner (child process).

Deliberately self-contained (no package imports) so the parent can launch
it by absolute path in a stripped environment. Responsibilities:

1. Apply resource limits (RLIMIT_AS / RLIMIT_CPU / RLIMIT_NPROC /
   RLIMIT_FSIZE / RLIMIT_NOFILE) — an extension cannot allocate, compute,
   fork or write its way out of trouble.
2. Load the extension module from the pinned path.
3. Expose `ctx`, whose ONLY power is invoking broker capabilities over the
   socketpair inherited from the parent. No ambient authority: if the
   broker didn't grant it, the extension cannot do it.
4. Emit exactly one JSON result line on stdout.
"""
from __future__ import annotations

import importlib.util
import json
import resource
import socket
import sys
import traceback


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

    def invoke(self, token: str, method: str, **params):
        request = json.dumps(
            {"token": token, "method": method, "params": params},
            default=str,
        ).encode("utf-8") + b"\n"
        self._sock.sendall(request)
        while b"\n" not in self._buf:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise RuntimeError("host closed capability channel")
            self._buf += chunk
        line, self._buf = self._buf.split(b"\n", 1)
        response = json.loads(line)
        if not response.get("ok"):
            raise CapabilityDeniedError(str(response.get("error")))
        return response.get("value")


def _load_extension(ext_path: str):
    spec = importlib.util.spec_from_file_location("hfs_extension", ext_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load extension at {ext_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    sock_fd = int(sys.argv[1])
    ext_path = sys.argv[2]
    entry_name = sys.argv[3]
    payload = json.loads(sys.argv[4])
    try:
        _apply_limits(
            int(payload.get("memory_mb", 256)),
            int(payload.get("cpu_s", 5)),
        )
        module = _load_extension(ext_path)
        entry = getattr(module, entry_name)
        ctx = HostContext(sock_fd)
        value = entry(ctx, payload.get("arg"))
        sys.stdout.write(
            json.dumps({"ok": True, "value": value}, default=str) + "\n"
        )
        sys.stdout.flush()
        return 0
    except Exception as exc:
        sys.stdout.write(
            json.dumps(
                {
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc(limit=6),
                }
            )
            + "\n"
        )
        sys.stdout.flush()
        return 1


if __name__ == "__main__":
    sys.exit(main())
