"""LLM connection settings — provider presets + JSON persistence.

Design (stdlib-only, per the research checklist):
- every preset speaks the OpenAI-compatible /chat/completions protocol,
  which the thin `pipeline.llm` client already handles — no LiteLLM.
- the API key is persisted ONLY when the user opts in ("remember key on
  disk"), and the settings file is chmod 0600. The key is never echoed
  back into the UI.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, asdict
from pathlib import Path

# HTTP presets speak OpenAI-compatible chat completions; CLI presets
# shell out to an INSTALLED coding agent (Generator–Gate: the agent is
# an untrusted generator — the gates judge whatever it emits).
PRESETS: dict[str, dict[str, str]] = {
    "Ollama (local)": {
        "kind": "http", "url": "http://localhost:11434/v1",
        "model": "qwen2.5-coder:14b-64k", "command": ""},
    "LM Studio (local)": {
        "kind": "http", "url": "http://localhost:1234/v1",
        "model": "local-model", "command": ""},
    "llama.cpp server (local)": {
        "kind": "http", "url": "http://localhost:8080/v1",
        "model": "local", "command": ""},
    "vLLM (local)": {
        "kind": "http", "url": "http://localhost:8000/v1",
        "model": "meta-llama/Llama-3.1-8B-Instruct", "command": ""},
    "OpenRouter": {"kind": "http", "url": "https://openrouter.ai/api/v1",
                   "model": "", "command": ""},
    "OpenAI": {"kind": "http", "url": "https://api.openai.com/v1",
               "model": "gpt-4o-mini", "command": ""},
    "Groq": {"kind": "http", "url": "https://api.groq.com/openai/v1",
             "model": "", "command": ""},
    "DeepSeek": {"kind": "http", "url": "https://api.deepseek.com/v1",
                 "model": "deepseek-coder", "command": ""},
    "Mistral": {"kind": "http", "url": "https://api.mistral.ai/v1",
                "model": "", "command": ""},
    "Together": {"kind": "http", "url": "https://api.together.xyz/v1",
                 "model": "", "command": ""},
    "Hermes (CLI)": {"kind": "cli", "url": "", "model": "hermes",
                     "command": "hermes -z {prompt}"},
    "Codex (CLI)": {"kind": "cli", "url": "", "model": "codex",
                    "command": "codex exec {prompt}"},
    "Claude Code (CLI)": {"kind": "cli", "url": "", "model": "claude",
                          "command": "claude -p {prompt}"},
    "Gemini (CLI)": {"kind": "cli", "url": "", "model": "gemini",
                     "command": "gemini -p {prompt}"},
    "agy-ask (CLI)": {"kind": "cli", "url": "", "model": "agy-ask",
                      "command": "agy-ask"},
    # ACP presets: installed agents exposing an Agent Client Protocol
    # stdio server (`<agent> acp`) — newline-delimited JSON-RPC 2.0,
    # handled by the stdlib `pipeline.acp` client. Prompts travel inside
    # session/prompt, never as a {prompt} argv token.
    "Antigravity (ACP)": {"kind": "acp", "url": "", "model": "agy",
                          "command": "agy acp"},
    "OpenCode (ACP)": {"kind": "acp", "url": "", "model": "opencode",
                       "command": "opencode acp"},
    "Custom ACP": {"kind": "acp", "url": "", "model": "acp", "command": ""},
    "Custom": {"kind": "http", "url": "", "model": "", "command": ""},
    "Custom CLI": {"kind": "cli", "url": "", "model": "cli", "command": ""},
}

DEFAULT_PROVIDER = "Ollama (local)"


@dataclass
class LLMSettings:
    provider: str = DEFAULT_PROVIDER
    url: str = PRESETS[DEFAULT_PROVIDER]["url"]
    model: str = PRESETS[DEFAULT_PROVIDER]["model"]
    remember_key: bool = False
    saved_key: str = ""   # only ever persisted when remember_key is True
    kind: str = "http"    # "http" (OpenAI-compatible), "cli" (installed
                          # agent) or "acp" (stdio JSON-RPC 2.0 server)
    command: str = ""     # cli/acp kinds: command template; {prompt}
                          # token for CLI stdin-substitution, never for ACP


def default_settings_path() -> Path:
    env = os.environ.get("HFS_SETTINGS_PATH")
    if env:
        return Path(env)
    return Path.home() / ".config" / "harness_first" / "llm_settings.json"


class SettingsStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_settings_path()
        self.settings = LLMSettings()
        # Named connections (per-project binding). Keys are NEVER part of
        # a named connection — only routing fields (kind/url/model/
        # command); key opt-in stays on the active settings alone.
        self.connections: dict[str, dict[str, str]] = {}

    def load(self) -> LLMSettings:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.settings = LLMSettings()
            self.connections = {}
            return self.settings
        known = {f for f in LLMSettings.__dataclass_fields__}
        data = {k: v for k, v in raw.items() if k in known}
        s = LLMSettings(**data)
        if s.provider not in PRESETS:
            s.provider = "Custom"
        if s.kind not in ("http", "cli", "acp"):
            s.kind = "http"
        if not s.remember_key:
            s.saved_key = ""   # a stale key behind a disabled opt-in is dead
        self.settings = s
        self.connections = self._sanitize_connections(
            raw.get("connections", {}))
        return s

    @staticmethod
    def _sanitize_connections(raw: object) -> dict[str, dict[str, str]]:
        fields = ("kind", "url", "model", "command")
        out: dict[str, dict[str, str]] = {}
        if not isinstance(raw, dict):
            return out
        for name, snap in raw.items():
            if not isinstance(name, str) or not name.strip() \
                    or not isinstance(snap, dict):
                continue   # deny-by-default: malformed entries are dropped
            out[name] = {f: str(snap.get(f, "")) for f in fields}
            if out[name]["kind"] not in ("http", "cli", "acp"):
                out[name]["kind"] = "http"   # clamp invalid kinds
        return out

    def upsert_connection(self, name: str, *, kind: str, url: str,
                          model: str, command: str) -> None:
        self.connections[name] = {"kind": kind, "url": url,
                                  "model": model, "command": command}

    def delete_connection(self, name: str) -> None:
        self.connections.pop(name, None)

    def connection(self, name: str) -> dict[str, str] | None:
        return self.connections.get(name)

    def save(self, settings: LLMSettings) -> None:
        s = settings
        if not s.remember_key:
            s.saved_key = ""   # opt-out must actually purge the key
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = asdict(s)
        payload["connections"] = self.connections
        self.path.write_text(
            json.dumps(payload, indent=2), encoding="utf-8")
        os.chmod(self.path, 0o600)   # key lives here only when opted in
        self.settings = s
