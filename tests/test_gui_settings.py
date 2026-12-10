"""Connection settings: store persistence, key hygiene, /models probe."""
import json
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from harness_first.gui.settings import (
    DEFAULT_PROVIDER,
    LLMSettings,
    PRESETS,
    SettingsStore,
)
from harness_first.pipeline.llm import LLMConfig
from harness_first.pipeline.llm import test_connection as llm_probe


def test_presets_all_carry_url_and_openai_compatible_shape():
    for name, preset in PRESETS.items():
        assert "url" in preset and "model" in preset, name
    assert DEFAULT_PROVIDER == "Ollama (local)"
    assert PRESETS["Ollama (local)"]["url"].endswith("/v1")
    assert "11434" in PRESETS["Ollama (local)"]["url"]


def test_store_round_trip_without_key(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    store.save(LLMSettings(provider="OpenAI",
                           url="https://api.openai.com/v1",
                           model="gpt-4o-mini",
                           remember_key=False))
    loaded = SettingsStore(tmp_path / "s.json").load()
    assert loaded.provider == "OpenAI"
    assert loaded.model == "gpt-4o-mini"
    # key must NOT be persisted behind a disabled opt-in
    assert loaded.saved_key == ""
    assert "saved_key" not in json.loads((tmp_path / "s.json").read_text()) \
        or json.loads((tmp_path / "s.json").read_text())["saved_key"] == ""


def test_store_saves_key_only_on_opt_in_with_0600(tmp_path):
    path = tmp_path / "s.json"
    store = SettingsStore(path)
    store.save(LLMSettings(provider="Groq", url="https://x/v1",
                           model="m", remember_key=True,
                           saved_key="sk-secret-value"))
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600
    assert "sk-secret-value" in path.read_text()
    loaded = SettingsStore(path).load()
    assert loaded.saved_key == "sk-secret-value"


def test_remember_opt_out_purges_saved_key(tmp_path):
    path = tmp_path / "s.json"
    store = SettingsStore(path)
    store.save(LLMSettings(remember_key=True, saved_key="sk-1"))
    store.save(LLMSettings(remember_key=False, saved_key="sk-1"))
    assert "sk-1" not in path.read_text()
    assert SettingsStore(path).load().saved_key == ""


def test_load_unknown_provider_falls_back_to_custom(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"provider": "BogusAI", "url": "http://x/v1",
                                "model": "m"}))
    assert SettingsStore(path).load().provider == "Custom"


def test_load_missing_file_yields_defaults(tmp_path):
    s = SettingsStore(tmp_path / "absent.json").load()
    assert s.provider == DEFAULT_PROVIDER
    assert s.remember_key is False


# -- named connections (per-project binding) ---------------------------------

def test_named_connections_round_trip(tmp_path):
    path = tmp_path / "s.json"
    store = SettingsStore(path)
    store.upsert_connection("Hermes CLI", kind="cli", url="",
                            model="hermes", command="hermes -z {prompt}")
    store.upsert_connection("OpenRouter paid", kind="http",
                            url="https://openrouter.ai/api/v1",
                            model="qwen/qwen3-coder", command="")
    store.save(LLMSettings())
    reloaded = SettingsStore(path)
    reloaded.load()
    assert sorted(reloaded.connections) == ["Hermes CLI", "OpenRouter paid"]
    snap = reloaded.connection("Hermes CLI")
    assert snap == {"kind": "cli", "url": "", "model": "hermes",
                    "command": "hermes -z {prompt}"}
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600


def test_named_connections_never_carry_keys(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    store.upsert_connection("X", kind="http", url="http://x/v1",
                            model="m", command="")
    stored = store.connections["X"]
    assert set(stored) == {"kind", "url", "model", "command"}
    # even a hand-edited file cannot smuggle a key through
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"connections": {"Evil": {
        "kind": "http", "url": "u", "model": "m", "command": "",
        "saved_key": "sk-should-not-survive", "bogus": 1}}}))
    conn = SettingsStore(path)
    conn.load()
    evil = conn.connection("Evil")
    assert evil is not None
    assert "saved_key" not in evil
    assert "bogus" not in evil


def test_named_connections_backward_compatible(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"provider": "OpenAI", "url": "u",
                                "model": "m"}))
    store = SettingsStore(path)
    store.load()
    assert store.connections == {}
    store.upsert_connection("N", kind="http", url="u", model="m",
                            command="")
    store.save(store.settings)
    assert "connections" in json.loads(path.read_text())
    # old reader shape: top-level settings still parse on their own
    raw = json.loads(path.read_text())
    assert raw["provider"] == "OpenAI"


def test_delete_named_connection(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    store.upsert_connection("Gone", kind="cli", url="", model="m",
                            command="c")
    store.delete_connection("Gone")
    store.delete_connection("NeverExisted")   # idempotent
    assert store.connection("Gone") is None


class _ModelsHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps(
            {"data": [{"id": "qwen2.5-coder:14b"}, {"id": "llama3:8b"}]}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args, **kwargs):  # silence
        pass


@pytest.fixture
def models_server():
    server = HTTPServer(("127.0.0.1", 0), _ModelsHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()


def test_connection_probe_lists_models(models_server):
    ok, detail = llm_probe(LLMConfig(models_server, "qwen2.5-coder:14b",
                                     False))
    assert ok
    assert "2 models" in detail
    assert "qwen2.5-coder:14b" in detail


def test_connection_probe_failure_is_scrubbed():
    ok, detail = llm_probe(
        LLMConfig("http://127.0.0.1:1/v1", "m", False),
        key="sk-sup3rs3cret", timeout_s=1.0)
    assert not ok
    assert "sk-sup3rs3cret" not in detail
