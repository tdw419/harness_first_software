"""Thin dual-mode LLM adapter (Phase-Q Stage 2) — OPTIONAL.

The pipeline is model-agnostic: `diagnose()` accepts a proposal from any
source. This adapter is for callers who want the harness to talk to a
model directly. Kept deliberately thin, per the research checklist:

- OpenAI-compatible HTTP over stdlib urllib, configured ONLY via env vars
  (HFS_LLM_URL / HFS_LLM_KEY / HFS_LLM_MODEL), defaulting to local Ollama
  (http://localhost:11434/v1)
- resolve_config() exposes key_present: bool — never the key itself
- raw key exists exclusively in the outbound Authorization header and is
  scrubbed from every error message (_scrub_secret)
- low temperature, explicit timeout, one retry on transient errors
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from .discovery import find_harness

DEFAULT_URL = "http://localhost:11434/v1"
DEFAULT_MODEL = "qwen2.5-coder:14b-64k"
PROMPT_CAP = 60_000
CLI_TIMEOUT_S = 300.0
# Linux MAX_ARG_STRLEN is 131072 bytes per argv entry; substitute {prompt}
# as an argument only well under it, else fall back to stdin.
ARG_PROMPT_LIMIT = 100_000

SYSTEM_BUGFIX_PROMPT = (
    "You are a bug-fixing agent bound by the Outside-In contract:\n"
    "1. Output EXACTLY two fenced blocks. First ```test: a self-contained\n"
    "pytest reproduction that FAILS on current HEAD. The test block MUST\n"
    "be a complete standalone pytest file — include ALL imports it needs\n"
    "(e.g. `from calc import add`); a repro with missing imports is\n"
    "rejected. No filename comments, no prose. Then ```patch: a minimal\n"
    "unified diff fixing the root cause, with --- a/path / +++ b/path\n"
    "headers and correct context lines (include every blank line).\n"
    "ALTERNATIVE patch format when hunk context is error-prone: per-file\n"
    "sections of `FILE: <path>` then `SEARCH:` then the EXACT existing\n"
    "text (it must occur exactly once in the file) then `REPLACE:` then\n"
    "the new text. Copy SEARCH text verbatim — no abbreviations.\n"
    "If a block itself contains ``` fences, open that block with FOUR\n"
    "backticks (````test) and close it with four as well.\n"
    "2. No shell tools. No free-form instructions. The tests judge you.\n"
    "3. Never include secrets, user content, or absolute home paths."
)


class LLMError(RuntimeError):
    pass


@dataclass(frozen=True)
class LLMConfig:
    url: str
    model: str
    key_present: bool   # NEVER the raw key — existence only
    command: str = ""   # non-empty => stateful generator (CLI or ACP)
    transport: str = ""  # "http" | "cli" | "acp"; "" derives from command
    # ("" keeps legacy behavior for callers that don't set it: a command
    # means the CLI transport, everything else is plain HTTP)

    def describe(self) -> dict:
        return {"url": self.url, "model": self.model,
                "key_present": self.key_present, "is_cli": bool(self.command),
                "transport": self.transport}


def resolve_config(env: dict[str, str] | None = None) -> LLMConfig:
    e = env if env is not None else os.environ
    command = e.get("HFS_LLM_COMMAND", "")
    return LLMConfig(
        url=e.get("HFS_LLM_URL", DEFAULT_URL),
        model=e.get("HFS_LLM_MODEL", DEFAULT_MODEL),
        key_present=bool(e.get("HFS_LLM_KEY")),
        command=command,
        transport=e.get("HFS_LLM_TRANSPORT", "")
        or ("cli" if command else "http"),
    )


def _scrub_secret(text: str, key: str | None) -> str:
    if key:
        text = text.replace(key, "<redacted>")
    return re.sub(r"(Bearer\s+)\S+", r"\1<redacted>", text)


def build_bugfix_prompt(receipt_json: str, modules: dict[str, str]) -> str:
    """Scope enforcement by context selection: receipt + ONLY the named
    suspect modules, bounded at 60k chars."""
    parts = [
        "SYSTEM CONTRACT:\n" + SYSTEM_BUGFIX_PROMPT,
        "REDACTED BUG RECEIPT:\n" + receipt_json,
    ]
    for path, source in modules.items():
        parts.append(f"SUSPECT MODULE {path}:\n```python\n{source}\n```")
    prompt = "\n\n".join(parts)
    if len(prompt) > PROMPT_CAP:
        raise LLMError(
            f"bugfix prompt exceeds {PROMPT_CAP} chars ({len(prompt)}); "
            "scope enforcement failure — refuse to send"
        )
    return prompt


def test_connection(config: LLMConfig, key: str | None = None,
                    timeout_s: float = 6.0) -> tuple[bool, str]:
    """Probe an OpenAI-compatible endpoint via GET /models.

    Returns (ok, detail); detail lists model ids on success and is
    key-scrubbed on failure. The key never appears in the result.
    """
    headers = {}
    if key:
        headers["Authorization"] = f"Bearer {key}"
    try:
        req = urllib.request.Request(
            f"{config.url.rstrip('/')}/models", headers=headers)
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            body = json.loads(resp.read().decode())
        models = body.get("data", [])
        ids = [m.get("id", "?") for m in models[:8]]
        detail = f"{len(models)} models available"
        if ids:
            detail += f": {', '.join(ids)}"
        return True, detail
    except Exception as exc:  # noqa: BLE001 — scrubbed and returned, not raised
        return False, _scrub_secret(str(exc), key)


def complete(config: LLMConfig, prompt: str, key: str | None = None,
             timeout_s: float = 120.0, temperature: float = 0.2,
             env_key: str | None = None) -> str:
    """One chat completion. `env_key` is the raw API key resolved by the
    CALLER from its own environment — it lives only in the Authorization
    header and is scrubbed from errors."""
    if env_key is None:
        env_key = os.environ.get("HFS_LLM_KEY")
    payload = json.dumps({
        "model": config.model,
        "messages": [{"role": "user", "content": prompt}],
        "temperature": temperature,
        "stream": False,
    }).encode()
    headers = {"Content-Type": "application/json"}
    if env_key:
        headers["Authorization"] = f"Bearer {env_key}"
    last_error = ""
    for attempt in (1, 2):  # single retry on transient transport errors
        try:
            req = urllib.request.Request(
                f"{config.url.rstrip('/')}/chat/completions",
                data=payload, headers=headers, method="POST",
            )
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                body = json.loads(resp.read().decode())
            return body["choices"][0]["message"]["content"]
        except (urllib.error.URLError, TimeoutError, ConnectionError,
                KeyError, json.JSONDecodeError) as exc:
            last_error = _scrub_secret(str(exc), env_key)
            if attempt == 1:
                time.sleep(1.0)
    raise LLMError(f"LLM transport failed after retry: {last_error}")


# -- CLI generator transport (installed agents: hermes/codex/claude/…) -------
#
# Generator–Gate: a stateful coding agent is a far smarter proposer than a
# stateless completion, but it is equally untrusted. It runs with cwd in a
# THROWAWAY detached worktree (full read/test powers, zero contact with
# the real repo), and whatever it prints is judged by the same gates.

def _resolve_executable(name: str) -> str | None:
    """PATH first, then the bounded discovery scan (well-known bin dirs,
    nvm shims, HFS_HARNESS_PATHS). Desktop-launched GUIs often lack
    ~/.local/bin on PATH — the discovery layers know where agents live."""
    found = shutil.which(name)
    if found:
        return found
    hit = find_harness(name)
    return str(hit) if hit else None


def apply_command_template(template: str, prompt: str) -> tuple[list[str], str]:
    """Split the template FIRST, then substitute — prompt content must
    never pass through a shell or re-quoting. Returns (argv, stdin_text):
    templates containing a {prompt} token take the prompt as an argument
    (size-bounded), all others receive it on stdin."""
    try:
        argv = shlex.split(template)
    except ValueError as exc:
        raise LLMError(f"bad CLI command template: {exc}") from None
    if not argv:
        raise LLMError("empty CLI command template")
    if any("{prompt}" in arg for arg in argv):
        if len(prompt.encode("utf-8", "replace")) > ARG_PROMPT_LIMIT:
            raise LLMError(
                f"prompt too large for {argv[0]} argument substitution "
                f"(> {ARG_PROMPT_LIMIT} bytes); use a stdin template")
        argv = [arg.replace("{prompt}", prompt) if "{prompt}" in arg else arg
                for arg in argv]
        return argv, ""
    return argv, prompt


@contextmanager
def generator_workdir(repo: str | Path) -> Iterator[str]:
    """Throwaway detached git worktree for a CLI generator. The agent can
    read the tree, run pytest, and dig through git log at HEAD — while the
    real repo stays byte-identical until the human gate. Non-git dirs get
    a plain temp copy of nothing (cwd only)."""
    repo = Path(repo)
    tmp = Path(tempfile.mkdtemp(prefix="hfs_gen_"))
    attached = False
    if (repo / ".git").exists():
        proc = subprocess.run(
            ["git", "-C", str(repo), "worktree", "add", "--detach",
             str(tmp), "HEAD"],
            capture_output=True, text=True, timeout=60)
        if proc.returncode == 0:
            attached = True
        else:
            # a git repo that cannot yield a worktree is a hard error —
            # a silent empty-dir fallback would hand the agent a repo-
            # less cwd and its "exploration" would be fiction
            shutil.rmtree(tmp, ignore_errors=True)
            detail = (proc.stderr or "").strip()[-300:]
            raise LLMError(f"git worktree add failed: {detail}")
    try:
        yield str(tmp)
    finally:
        if attached:
            subprocess.run(
                ["git", "-C", str(repo), "worktree", "remove", "--force",
                 str(tmp)],
                capture_output=True, text=True, timeout=60)
        shutil.rmtree(tmp, ignore_errors=True)


def complete_cli(config: LLMConfig, prompt: str, workdir: str | Path,
                 cancel=None, timeout_s: float = CLI_TIMEOUT_S) -> str:
    """Run the installed agent non-interactively, capture stdout as the
    proposal. Cooperative cancel kills the process, not just the wait."""
    argv, stdin_text = apply_command_template(config.command, prompt)
    resolved = _resolve_executable(argv[0])
    if resolved is None:
        raise LLMError(f"{argv[0]}: not found on PATH or well-known locations")
    argv[0] = resolved
    # stdout/stderr go to temp FILES, not pipes — a chatty agent filling
    # a pipe buffer would otherwise deadlock before our poll loop sees it
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8",
                                errors="replace") as out_f, \
         tempfile.TemporaryFile(mode="w+", encoding="utf-8",
                                errors="replace") as err_f:
        proc = subprocess.Popen(
            argv, cwd=str(workdir),
            stdin=subprocess.PIPE if stdin_text else subprocess.DEVNULL,
            stdout=out_f, stderr=err_f, text=True)
        try:
            if stdin_text and proc.stdin is not None:
                try:
                    proc.stdin.write(stdin_text)
                except BrokenPipeError:
                    pass  # agent closed stdin early; its loss
                try:
                    proc.stdin.close()
                except BrokenPipeError:
                    pass
            deadline = time.monotonic() + timeout_s
            while True:
                rc = proc.poll()
                if rc is not None:
                    break
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    raise LLMError(f"{argv[0]}: generator cancelled")
                if time.monotonic() > deadline:
                    proc.kill()
                    raise LLMError(
                        f"{argv[0]}: generator timed out after {timeout_s}s")
                time.sleep(0.25)
        finally:
            if proc.poll() is None:
                proc.kill()
        out_f.seek(0)
        raw = out_f.read()
        err_f.seek(0)
        err = err_f.read().strip()
    if proc.returncode != 0:
        tail = err[-400:] if err else "(no stderr)"
        raise LLMError(f"{argv[0]} exited rc={proc.returncode}: {tail}")
    if not raw.strip():
        raise LLMError(f"{argv[0]} produced no output")
    return raw


def test_cli_connection(command: str) -> tuple[bool, str]:
    """Zero-token probe for CLI generators: resolve the executable on
    PATH. No HTTP, no tokens, no model call."""
    if not command.strip():
        return False, "no command configured"
    try:
        argv = shlex.split(command)
    except ValueError as exc:
        return False, f"bad command template: {exc}"
    path = _resolve_executable(argv[0])
    if path is None:
        return False, f"{argv[0]}: not found on PATH or well-known locations"
    return True, f"{argv[0]} available ({path})"
