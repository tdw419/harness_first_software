"""Pixel-to-Harness bridge: an Ollama ``/api/chat``-compatible endpoint that
backs the GeOS agentic console (``AGENTIC_ENDPOINT``) with a real local
coding agent.

Consumer contract (measured at the caller, geometry_os_glyph
``systems/infinite_map_rs/src/agentic_console.rs``):

* ``AgenticProxy.chat_once`` opens a raw TCP connection and sends
  ``POST /api/chat HTTP/1.1`` (``Connection: close``, 120 s read timeout)
  with a JSON body ``{"model": ..., "stream": false, "messages":
  [{"role": "system", ...}, {"role": "user", ...}]}``.  The system message
  is the TWO-BLOCK repair contract; the user message is the redacted
  operator note plus the current tenant source.
* The HTTP status must contain ``200``; the body is scanned for the FIRST
  ``"content"`` key and its JSON string is used verbatim as the model
  reply, which the caller parses as ```` ```probe ```` + ```` ```patch ````
  fenced blocks and applies through its own snapshot/patch/assemble
  transaction (restore-on-RED is the caller's law, not ours).

Safety laws:

* Binds ``127.0.0.1`` ONLY (local-loopback; never exposed off-host).
* The agent command comes from ``PIXEL_BRIDGE_CMD`` (a shell template with
  an optional ``{file}`` placeholder for the prompt file).  Default is
  ``hermes chat --query-file {file} --oneshot`` which is deliberately
  NON-autonomous; add agent autonomy flags in your own env if you accept
  that, never in this file.
* No credentials pass through this module (the agent brings its own env).
* Full transcripts land in ``PIXEL_BRIDGE_LOG`` (default
  ``~/.local/state/pixel_bridge/transcript.log``), created ``0600``.

CLI::

    python -m pixel_bridge --port 11435
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import tempfile
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from harness_first.tier2.hygiene import fence_untrusted, scan_text

DEFAULT_CMD = "hermes chat --query-file {file} --oneshot"
DEFAULT_LOG = os.path.join(
    os.path.expanduser("~"), ".local", "state", "pixel_bridge", "transcript.log"
)
DEFAULT_TIMEOUT_S = 110.0  # caller's read timeout is 120 s; stay under it
MAX_REPLY_CHARS = 20_000  # tenant panes are tiny; refuse to ship megabytes
MAX_BODY_BYTES = 1_048_576  # 1 MiB request cap — refuse oversized bodies (413)


def _configured_context_roots() -> list[str]:
    """``PIXEL_BRIDGE_CONTEXT_ROOTS`` (os.pathsep or comma separated).

    DEFAULT IS EMPTY = ``context_file`` is refused until the operator
    explicitly allowlists directories.  Defense against arbitrary host-file
    reads once the bridge is reachable from inside a VM (rung324 SLIRP:
    10.0.2.2 reaches this bridge from the guest).
    """
    raw = os.environ.get("PIXEL_BRIDGE_CONTEXT_ROOTS", "")
    if not raw.strip():
        return []
    roots = []
    for part in raw.replace(",", os.pathsep).split(os.pathsep):
        part = part.strip()
        if part:
            roots.append(os.path.realpath(os.path.expanduser(part)))
    return roots


def _resolve_context(ctx_path: str, roots: list[str]) -> str | None:
    """Expand ~, resolve, and confine to the allowlist; None = refused."""
    expanded = Path(os.path.realpath(os.path.expanduser(ctx_path)))
    for root in roots:
        root_path = Path(root)
        if expanded == root_path or root_path in expanded.parents:
            return str(expanded)
    return None


class PixelBridgeConfig:
    """Handler configuration (dependency-injected for tests)."""

    def __init__(
        self,
        cmd_template: str | list[str] | None = None,
        log_path: str | None = None,
        timeout_s: float = DEFAULT_TIMEOUT_S,
        cwd: str | None = None,
    ) -> None:
        self.cmd_template = cmd_template or os.environ.get("PIXEL_BRIDGE_CMD", DEFAULT_CMD)
        self.log_path = log_path or os.environ.get("PIXEL_BRIDGE_LOG", DEFAULT_LOG)
        self.timeout_s = timeout_s
        self.cwd = cwd

    def run_agent(self, prompt_path: str) -> str:
        """Run the configured agent command on ``prompt_path``; return stdout.

        ``cmd_template`` may be a list argv (``{file}`` substituted
        positionally) or a shell string — ALWAYS executed ``shell=False``
        (string templates are ``shlex.split`` first, matching every other
        transport in this repo).  No shell interpretation, ever.
        """
        if isinstance(self.cmd_template, list):
            argv = [
                prompt_path if part == "{file}" else part for part in self.cmd_template
            ]
        else:
            argv = shlex.split(os.path.expanduser(self.cmd_template))
            argv = [prompt_path if part == "{file}" else part for part in argv]
        proc = subprocess.run(
            argv,
            shell=False,
            capture_output=True,
            text=True,
            timeout=self.timeout_s,
            cwd=self.cwd,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"agent exit {proc.returncode}: {proc.stderr.strip()[-400:] or 'no stderr'}"
            )
        return proc.stdout.strip()


CONFIG: PixelBridgeConfig = PixelBridgeConfig()


def _transcript(prompt: str, reply: str) -> None:
    """Append one full transcript entry; file created 0600, never world-read."""
    os.makedirs(os.path.dirname(CONFIG.log_path), exist_ok=True)
    if not os.path.exists(CONFIG.log_path):
        with open(CONFIG.log_path, "w", encoding="utf-8") as fh:
            os.chmod(CONFIG.log_path, 0o600)
    with open(CONFIG.log_path, "a", encoding="utf-8") as fh:
        fh.write(f"=== {datetime.now(timezone.utc).isoformat()} ===\n")
        fh.write("--- prompt ---\n")
        fh.write(prompt[-8000:] + "\n")
        fh.write("--- reply ---\n")
        fh.write(reply[-8000:] + "\n\n")


def _write_prompt(prompt: str, context: str = "") -> str:
    """Write the composed prompt to a 0600 temp file; return its path."""
    fd, path = tempfile.mkstemp(suffix=".bridgeprompt")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        os.chmod(path, 0o600)
        fh.write(prompt + context)
    return path


class PixelBridgeHandler(BaseHTTPRequestHandler):
    server_version = "PixelBridge/1.0"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 — http.server API
        pass

    def do_POST(self) -> None:  # noqa: N802 (http.server API)
        if self.path == "/prompt":
            self._do_prompt()
            return
        if self.path != "/api/chat":
            self._send_json(404, {"error": f"unknown path {self.path}"})
            return
        status, error, body = self._read_json_body()
        if status is not None:
            self._send_json(status, error or {})
            return
        messages = body.get("messages")
        if not isinstance(messages, list) or not messages:
            self._send_json(400, {"error": "messages[] required"})
            return
        prompt = "\n\n".join(
            f"[{m.get('role', 'user')}]\n{m.get('content', '')}" for m in messages
        )
        prompt_path = _write_prompt(prompt)
        try:
            reply = CONFIG.run_agent(prompt_path)
        except subprocess.TimeoutExpired:
            self._send_json(500, {"error": f"agent timeout after {CONFIG.timeout_s}s"})
            return
        except Exception as exc:  # noqa: BLE001 — must become a 500, never a crash
            self._send_json(500, {"error": str(exc)[:400]})
            return
        finally:
            try:
                os.unlink(prompt_path)
            except OSError:
                pass
        if not reply:
            self._send_json(500, {"error": "agent produced empty reply"})
            return
        reply = reply[:MAX_REPLY_CHARS]
        _transcript(prompt, reply)
        self._send_json(
            200,
            {
                "model": body.get("model", "pixel-bridge"),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "message": {"role": "assistant", "content": reply},
                "done": True,
            },
        )

    def _read_json_body(self) -> tuple[int | None, dict | None, dict]:
        """Parse + bound the request body.  (status, error, body); ok = (None, None, body)."""
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return 400, {"error": "bad Content-Length"}, {}
        if length <= 0:
            return 400, {"error": "empty request body"}, {}
        if length > MAX_BODY_BYTES:
            return (
                413,
                {"error": f"request body exceeds {MAX_BODY_BYTES} byte cap"},
                {},
            )
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, json.JSONDecodeError) as exc:
            return 400, {"error": f"bad request body: {exc}"}, {}
        return None, None, body

    def _do_prompt(self) -> None:
        """Free-form prompting surface (NOT the two-block contract pipe).

        Body: ``{"prompt": str, "context_file"?: str}`` — ``context_file``
        must resolve inside a ``PIXEL_BRIDGE_CONTEXT_ROOTS`` allowlist
        directory (DEFAULT: none configured → refused, 403).  Attached
        content is hygiene-scanned and fence-wrapped before it touches the
        agent.  Returns ``{"reply": str}`` with the agent's full stdout.
        This route exists for terminals (host shell, or a guest terminal
        once rung324 lands SLIRP — the SLIRP gateway 10.0.2.2 reaches this
        bridge); ``/api/chat`` remains the two-block-contract consumer
        surface for the GeOS agentic console.
        """
        status, error, body = self._read_json_body()
        if status is not None:
            self._send_json(status, error or {})
            return
        prompt = body.get("prompt")
        if not prompt or not isinstance(prompt, str):
            self._send_json(400, {"error": "prompt (string) required"})
            return
        context = ""
        ctx_path = body.get("context_file")
        if ctx_path:
            roots = _configured_context_roots()
            if not roots:
                self._send_json(
                    403,
                    {
                        "error": "context_file refused: no PIXEL_BRIDGE_CONTEXT_ROOTS "
                        "allowlist configured"
                    },
                )
                return
            resolved = _resolve_context(str(ctx_path), roots)
            if resolved is None:
                self._send_json(
                    403,
                    {"error": f"context_file refused: {ctx_path} outside allowlist"},
                )
                return
            try:
                with open(resolved, encoding="utf-8") as fh:
                    raw_context = fh.read()[-8000:]
            except OSError as exc:
                self._send_json(400, {"error": f"context_file unreadable: {exc}"})
                return
            _, cleaned_context = scan_text(raw_context)
            context = "\n\n" + fence_untrusted(cleaned_context, "context-file")
        prompt_path = _write_prompt(prompt, context)
        try:
            reply = CONFIG.run_agent(prompt_path)
        except subprocess.TimeoutExpired:
            self._send_json(500, {"error": f"agent timeout after {CONFIG.timeout_s}s"})
            return
        except Exception as exc:  # noqa: BLE001 — must become a 500, never a crash
            self._send_json(500, {"error": str(exc)[:400]})
            return
        finally:
            try:
                os.unlink(prompt_path)
            except OSError:
                pass
        if not reply:
            self._send_json(500, {"error": "agent produced empty reply"})
            return
        reply = reply[:MAX_REPLY_CHARS]
        _transcript(prompt[:2000], reply)
        self._send_json(200, {"reply": reply})

    def _send_json(self, code: int, payload: dict) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def make_server(
    port: int = 11435,
    host: str = "127.0.0.1",
    config: PixelBridgeConfig | None = None,
) -> ThreadingHTTPServer:
    """Build the loopback-only server (tests inject ``config``)."""
    global CONFIG  # noqa: PLW0603 — handler reads the module singleton
    if config is not None:
        CONFIG = config
    return ThreadingHTTPServer((host, port), PixelBridgeHandler)


def main() -> None:
    ap = argparse.ArgumentParser(description="GeOS pixel-console agent bridge")
    ap.add_argument("--port", type=int, default=11435)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    srv = make_server(port=args.port, host=args.host)
    print(
        f"pixel_bridge: {args.host}:{args.port} cmd={CONFIG.cmd_template!r} "
        f"log={CONFIG.log_path}",
        flush=True,
    )
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
