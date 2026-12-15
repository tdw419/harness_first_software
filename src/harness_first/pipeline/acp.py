"""ACP (Agent Client Protocol) stdio generator transport — OPTIONAL.

Talks to installed agents that expose an ACP server over stdio as
newline-delimited JSON-RPC 2.0 (`<agent> acp`): handshake
(`initialize` -> `session/new` -> `session/prompt`), streamed
`session/update` text accumulation, cooperative cancel kill, and an
overall timeout. Stdlib-only: subprocess pipes + select polling, no
third-party ACP SDK.

Same Generator–Gate posture as the CLI transport (pipeline/llm.py):
the agent runs with cwd in a THROWAWAY detached worktree and whatever
it streams back is judged by the same three gates.
"""
from __future__ import annotations

import json
import shlex
import subprocess
import tempfile
import time
from typing import IO

from .llm import CLI_TIMEOUT_S, LLMError, _resolve_executable

ACP_PROTOCOL_VERSION = 1
_POLL_S = 0.1   # cancel/timeout granularity of the stdout read loop


def _send(proc: subprocess.Popen, msg: dict) -> None:
    if proc.stdin is None:
        raise LLMError("ACP agent stdin pipe is not open")
    try:
        proc.stdin.write(json.dumps(msg) + "\n")
        proc.stdin.flush()
    except (BrokenPipeError, OSError) as exc:
        raise LLMError(f"ACP agent closed stdin: {exc}") from None


def _stderr_tail(err_f: IO) -> str:
    try:
        err_f.seek(0)
        return (err_f.read() or "").strip()[-400:]
    except (OSError, ValueError):
        return ""


def _read_message(proc: subprocess.Popen, deadline: float,
                  cancel=None, timeout_s: float = 0.0) -> dict | None:
    """One newline-delimited JSON-RPC message, polling the pipe so a
    cooperative cancel or deadline fires even when the agent is silent.
    Returns None on EOF (agent quit)."""
    assert proc.stdout is not None
    import select
    while True:
        if cancel is not None and cancel.is_set():
            raise LLMError("ACP generator cancelled")
        if time.monotonic() > deadline:
            raise LLMError(f"ACP generator timed out after {timeout_s}s")
        ready, _, _ = select.select([proc.stdout], [], [], _POLL_S)
        if not ready:
            continue
        line = proc.stdout.readline()
        if not line:
            return None   # EOF
        line = line.strip()
        if not line:
            continue
        try:
            return json.loads(line)
        except json.JSONDecodeError as exc:
            raise LLMError(
                f"ACP agent sent malformed JSON: {exc}") from None


def _wait_result(proc: subprocess.Popen, req_id: int, name: str,
                 phase: str, deadline: float, err_f: IO,
                 cancel=None, timeout_s: float = 0.0) -> dict:
    """Read until the response for `req_id` arrives (notifications in
    between are ignored). EOF before the response is a hard error."""
    while True:
        msg = _read_message(proc, deadline, cancel, timeout_s)
        if msg is None:
            # EOF and child-exit notification are separate kernel events.  The
            # pipe can become readable at EOF a few microseconds before Popen
            # can reap the final status, so a single poll() races and can
            # misreport an already-exiting child as "running".  Give that
            # status one normal polling quantum to settle without allowing a
            # child that deliberately closes stdout to stall the handshake.
            try:
                rc = proc.wait(timeout=_POLL_S)
            except subprocess.TimeoutExpired:
                rc = proc.poll()
            tail = _stderr_tail(err_f)
            raise LLMError(
                f"{name}: stream ended during {phase} "
                f"(rc={rc if rc is not None else 'running'}): "
                f"{tail or '(no stderr)'}")
        if msg.get("id") == req_id:
            if "error" in msg:
                raise LLMError(
                    f"{name}: {phase} error: {msg['error']}")
            result = msg.get("result")
            if not isinstance(result, dict):
                raise LLMError(f"{name}: {phase} returned no result object")
            return result


def _extract_chunk(msg: dict) -> str:
    """Text out of a session/update notification. Accepts the single
    contentBlock form and a block list, ignores non-text updates."""
    update = (msg.get("params") or {}).get("update") or {}
    if update.get("sessionUpdate") != "agent_message_chunk":
        return ""
    content = update.get("content")
    blocks = content if isinstance(content, list) else [content]
    parts = []
    for block in blocks:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text", "")))
    return "".join(parts)


def _shutdown(proc: subprocess.Popen) -> None:
    """Close stdin, kill anything still alive, never raise."""
    for closer in (proc.stdin,):
        try:
            if closer is not None:
                closer.close()
        except (OSError, ValueError):
            pass
    if proc.poll() is None:
        proc.kill()
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _split_command(config) -> list[str]:
    """ACP prompts travel inside session/prompt JSON — never as argv —
    so a {prompt} token in the template is a configuration error."""
    if not config.command.strip():
        raise LLMError("no ACP command configured")
    try:
        argv = shlex.split(config.command)
    except ValueError as exc:
        raise LLMError(f"bad ACP command template: {exc}") from None
    if not argv:
        raise LLMError("empty ACP command template")
    if any("{prompt}" in arg for arg in argv):
        raise LLMError(
            "ACP prompts are sent via session/prompt — remove {prompt} "
            "from the ACP command template")
    resolved = _resolve_executable(argv[0])
    if resolved is None:
        raise LLMError(
            f"{argv[0]}: not found on PATH or well-known locations")
    argv[0] = resolved
    return argv


def complete_acp(config, prompt: str, workdir, cancel=None,
                 timeout_s: float = CLI_TIMEOUT_S) -> str:
    """Full ACP session against the agent's stdio server. Returns the
    accumulated streamed assistant text. Cooperative `cancel` and the
    deadline both kill the subprocess, not just the wait."""
    argv = _split_command(config)
    name = argv[0]
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8",
                                errors="replace") as err_f:
        proc = subprocess.Popen(
            argv, cwd=str(workdir),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=err_f, text=True, bufsize=1)
        try:
            deadline = time.monotonic() + timeout_s
            _send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                         "params": {"protocolVersion": ACP_PROTOCOL_VERSION,
                                    "clientCapabilities": {}}})
            _wait_result(proc, 1, name, "initialize", deadline, err_f,
                         cancel, timeout_s)
            _send(proc, {"jsonrpc": "2.0", "id": 2, "method": "session/new",
                         "params": {}})
            result = _wait_result(proc, 2, name, "session/new", deadline,
                                  err_f, cancel, timeout_s)
            session_id = result.get("sessionId")
            if not session_id:
                raise LLMError(f"{name}: session/new returned no sessionId")
            _send(proc, {"jsonrpc": "2.0", "id": 3,
                         "method": "session/prompt",
                         "params": {"sessionId": session_id,
                                    "prompt": [{"type": "text",
                                                "text": prompt}]}})
            chunks: list[str] = []
            answered = False
            while not answered:
                msg = _read_message(proc, deadline, cancel, timeout_s)
                if msg is None:
                    break
                if msg.get("id") == 3:
                    if "error" in msg:
                        raise LLMError(
                            f"{name}: session/prompt error: {msg['error']}")
                    answered = True
                elif msg.get("method") == "session/update":
                    text = _extract_chunk(msg)
                    if text:
                        chunks.append(text)
                elif msg.get("method") and "id" in msg:
                    # an agent->client request we don't implement: deny it
                    # so the agent can't block forever on a permission ask
                    _send(proc, {"jsonrpc": "2.0", "id": msg["id"],
                                 "error": {"code": -32601,
                                           "message": "not supported by "
                                                      "harness client"}})
            rc = proc.poll()
            if rc is not None and rc != 0:
                raise LLMError(
                    f"{name} exited rc={rc}: {_stderr_tail(err_f) or '(no stderr)'}")
            if not answered:
                raise LLMError(
                    f"{name}: stream ended before session/prompt completed")
            text = "".join(chunks)
            if not text.strip():
                raise LLMError(f"{name} produced no assistant text")
            return text
        finally:
            _shutdown(proc)


def probe_acp_handshake(command: str, timeout_s: float = 8.0) -> tuple[bool, str]:
    """Zero-token ACP `initialize` handshake probe: resolve the
    executable, spawn it, speak JSON-RPC 2.0 `initialize`, validate the
    response, and kill + reap the child in `finally:` so nothing leaks.
    NEVER sends session/prompt — no API tokens are spent. Returns
    (ok, detail) with the negotiated protocolVersion / agentInfo or a
    structured diagnostic naming the failure."""
    if not command.strip():
        return False, "no command configured"
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        return False, f"bad command template: {exc}"
    if not argv:
        return False, "empty command template"
    resolved = _resolve_executable(argv[0])
    if resolved is None:
        return False, f"{argv[0]}: not found on PATH or well-known locations"
    argv[0] = resolved
    name = argv[0]
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8",
                                errors="replace") as err_f:
        try:
            proc = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=err_f, text=True, bufsize=1)
        except OSError as exc:
            return False, f"{name}: could not spawn ACP server: {exc}"
        try:
            deadline = time.monotonic() + timeout_s
            _send(proc, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                         "params": {"protocolVersion": ACP_PROTOCOL_VERSION,
                                    "clientCapabilities": {}}})
            result = _wait_result(proc, 1, name, "initialize", deadline,
                                  err_f, timeout_s=timeout_s)
        except LLMError as exc:
            return False, f"{name}: ACP initialize handshake failed: {exc}"
        finally:
            _shutdown(proc)
    if not isinstance(result.get("protocolVersion"), (int, str)):
        return False, (f"{name}: ACP initialize handshake failed: "
                       f"response missing protocolVersion")
    detail = f"ACP initialize handshake ok: protocolVersion={result['protocolVersion']}"
    agent = result.get("agentInfo")
    if isinstance(agent, dict) and agent.get("name"):
        detail += f", agent={agent['name']}"
        if agent.get("version"):
            detail += f" v{agent['version']}"
    return True, detail


def test_acp_connection(command: str, *, handshake: bool = True,
                        timeout_s: float = 8.0) -> tuple[bool, str]:
    """Zero-token probe for ACP generators: resolve the executable on
    PATH / discovery dirs AND (default) verify the live `initialize`
    JSON-RPC 2.0 handshake. handshake=False keeps the instant offline
    PATH-only check. No tokens either way."""
    if not command.strip():
        return False, "no command configured"
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        return False, f"bad command template: {exc}"
    if not argv:
        return False, "empty command template"
    path = _resolve_executable(argv[0])
    if path is None:
        return False, f"{argv[0]}: not found on PATH or well-known locations"
    base = f"{argv[0]} available ({path})"
    if not handshake:
        return True, f"{base} (handshake skipped)"
    ok, detail = probe_acp_handshake(command, timeout_s=timeout_s)
    if ok:
        return True, f"{base} — {detail}"
    return False, f"{base}, but {detail}"
