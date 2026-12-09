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
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

DEFAULT_URL = "http://localhost:11434/v1"
DEFAULT_MODEL = "qwen2.5-coder:14b-64k"
PROMPT_CAP = 60_000

SYSTEM_BUGFIX_PROMPT = (
    "You are a bug-fixing agent bound by the Outside-In contract:\n"
    "1. Output EXACTLY two fenced blocks. First ```test: a self-contained\n"
    "pytest reproduction that FAILS on current HEAD. The test block MUST\n"
    "be a complete standalone pytest file — include ALL imports it needs\n"
    "(e.g. `from calc import add`); a repro with missing imports is\n"
    "rejected. No filename comments, no prose. Then ```patch: a minimal\n"
    "unified diff fixing the root cause, with --- a/path / +++ b/path\n"
    "headers and correct context lines (include every blank line).\n"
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

    def describe(self) -> dict:
        return {"url": self.url, "model": self.model, "key_present": self.key_present}


def resolve_config(env: dict[str, str] | None = None) -> LLMConfig:
    e = env if env is not None else os.environ
    return LLMConfig(
        url=e.get("HFS_LLM_URL", DEFAULT_URL),
        model=e.get("HFS_LLM_MODEL", DEFAULT_MODEL),
        key_present=bool(e.get("HFS_LLM_KEY")),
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
