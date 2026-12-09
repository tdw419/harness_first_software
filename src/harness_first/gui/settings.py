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

# All of these speak OpenAI-compatible chat completions.
PRESETS: dict[str, dict[str, str]] = {
    "Ollama (local)": {
        "url": "http://localhost:11434/v1", "model": "qwen2.5-coder:14b-64k"},
    "LM Studio (local)": {
        "url": "http://localhost:1234/v1", "model": "local-model"},
    "llama.cpp server (local)": {
        "url": "http://localhost:8080/v1", "model": "local"},
    "vLLM (local)": {
        "url": "http://localhost:8000/v1",
        "model": "meta-llama/Llama-3.1-8B-Instruct"},
    "OpenRouter": {"url": "https://openrouter.ai/api/v1", "model": ""},
    "OpenAI": {"url": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
    "Groq": {"url": "https://api.groq.com/openai/v1", "model": ""},
    "DeepSeek": {"url": "https://api.deepseek.com/v1",
                 "model": "deepseek-coder"},
    "Mistral": {"url": "https://api.mistral.ai/v1", "model": ""},
    "Together": {"url": "https://api.together.xyz/v1", "model": ""},
    "Custom": {"url": "", "model": ""},
}

DEFAULT_PROVIDER = "Ollama (local)"


@dataclass
class LLMSettings:
    provider: str = DEFAULT_PROVIDER
    url: str = PRESETS[DEFAULT_PROVIDER]["url"]
    model: str = PRESETS[DEFAULT_PROVIDER]["model"]
    remember_key: bool = False
    saved_key: str = ""   # only ever persisted when remember_key is True


def default_settings_path() -> Path:
    env = os.environ.get("HFS_SETTINGS_PATH")
    if env:
        return Path(env)
    return Path.home() / ".config" / "harness_first" / "llm_settings.json"


class SettingsStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_settings_path()
        self.settings = LLMSettings()

    def load(self) -> LLMSettings:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.settings = LLMSettings()
            return self.settings
        known = {f for f in LLMSettings.__dataclass_fields__}
        data = {k: v for k, v in raw.items() if k in known}
        s = LLMSettings(**data)
        if s.provider not in PRESETS:
            s.provider = "Custom"
        if not s.remember_key:
            s.saved_key = ""   # a stale key behind a disabled opt-in is dead
        self.settings = s
        return s

    def save(self, settings: LLMSettings) -> None:
        s = settings
        if not s.remember_key:
            s.saved_key = ""   # opt-out must actually purge the key
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(asdict(s), indent=2), encoding="utf-8")
        os.chmod(self.path, 0o600)   # key lives here only when opted in
        self.settings = s
