"""ACP (stdio newline-delimited JSON-RPC 2.0) generator transport.

Everything runs against a local stdlib mock ACP server subprocess —
zero network, zero API tokens. Covers: handshake + streamed text
accumulation, throwaway-worktree isolation, cooperative cancel (<2s),
timeout, malformed JSON / non-zero exit error surfaces, the zero-token
connection probe, and SettingsStore persistence of kind="acp".
"""
import json
import os
import sys
import threading
import time
from pathlib import Path

import pytest

from harness_first.pipeline.acp import complete_acp
from harness_first.pipeline.acp import test_acp_connection as acp_probe
from harness_first.pipeline.llm import LLMConfig, LLMError, generator_workdir
from harness_first.gui.settings import PRESETS, SettingsStore

from conftest import GOOD_PROPOSAL

REPLY = "BLOCK-A-ONE and BLOCK-B-TWO"


# -- mock ACP stdio servers ---------------------------------------------------

MOCK_HAPPY = r'''
import json, os, sys

CWD_FILE = os.environ.get("MOCK_ACP_CWD_FILE", "")

def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()

def read():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    return json.loads(line)

if CWD_FILE:
    with open(CWD_FILE, "w") as fh:
        fh.write(os.getcwd())

msg = read()
if msg.get("method") != "initialize":
    sys.stderr.write("expected initialize, got %r\n" % msg.get("method"))
    sys.exit(4)
send({"jsonrpc": "2.0", "id": msg["id"],
      "result": {"protocolVersion": 1, "agentCapabilities": {}}})

msg = read()
if msg.get("method") != "session/new":
    sys.stderr.write("expected session/new, got %r\n" % msg.get("method"))
    sys.exit(4)
send({"jsonrpc": "2.0", "id": msg["id"],
      "result": {"sessionId": "sess-mock-1"}})

msg = read()
if msg.get("method") != "session/prompt":
    sys.stderr.write("expected session/prompt, got %r\n" % msg.get("method"))
    sys.exit(4)
text = os.environ.get("MOCK_ACP_REPLY", "")
mid = len(text) // 2
for part in (text[:mid], text[mid:]):
    send({"jsonrpc": "2.0", "method": "session/update", "params": {
        "sessionId": "sess-mock-1",
        "update": {"sessionUpdate": "agent_message_chunk",
                   "content": {"type": "text", "text": part}}}})
send({"jsonrpc": "2.0", "id": msg["id"],
      "result": {"stopReason": "end_turn"}})
'''

MOCK_STALL = r'''
import json, sys, time

def send(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()

def read():
    line = sys.stdin.readline()
    if not line:
        sys.exit(0)
    return json.loads(line)

msg = read()
send({"jsonrpc": "2.0", "id": msg["id"],
      "result": {"protocolVersion": 1}})
time.sleep(60)
'''

MOCK_MALFORMED = r'''
import sys
sys.stdout.write("this is definitely not json\n")
sys.stdout.flush()
sys.stderr.write("server went crazy\n")
sys.exit(5)
'''

MOCK_RC2 = r'''
import sys
sys.stderr.write("boom reason\n")
sys.exit(2)
'''


@pytest.fixture
def acp_bin(tmp_path, monkeypatch):
    bindir = tmp_path / "acpbin"
    bindir.mkdir()
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    return bindir


def _install(bindir, name, body):
    script = bindir / name
    script.write_text(f"#!{sys.executable}\n{body}")
    script.chmod(0o755)
    return script


def _cfg(command: str) -> LLMConfig:
    return LLMConfig(url="", model="mock-acp", key_present=False,
                     command=command, transport="acp")


# -- transport: handshake, streaming, error surfaces --------------------------

def test_complete_acp_handshake_and_streamed_chunks(acp_bin, monkeypatch):
    _install(acp_bin, "mock-acp", MOCK_HAPPY)
    monkeypatch.setenv("MOCK_ACP_REPLY", REPLY)
    raw = complete_acp(_cfg("mock-acp"), "fix the bug", workdir=".",
                       timeout_s=30)
    # the reply arrives as TWO session/update chunks — only a reader that
    # accumulates every chunk can reassemble the exact original text
    assert raw == REPLY
    assert "BLOCK-A-ONE" in raw and "BLOCK-B-TWO" in raw


def test_complete_acp_runs_inside_worktree_not_real_repo(
        acp_bin, monkeypatch, repo, tmp_path):
    script = _install(acp_bin, "mock-acp", MOCK_HAPPY)
    monkeypatch.setenv("MOCK_ACP_REPLY", REPLY)
    cwd_file = tmp_path / "mock_cwd.txt"
    monkeypatch.setenv("MOCK_ACP_CWD_FILE", str(cwd_file))
    head_before = subprocess_head(repo)
    with generator_workdir(repo) as gen_dir:
        raw = complete_acp(_cfg("mock-acp"), "hi", workdir=gen_dir,
                           timeout_s=30)
        assert raw == REPLY
        # NON-ZERO activity BEFORE teardown: the mock really ran and
        # reported its cwd — an assertion on a missing file is a tautology
        assert cwd_file.exists(), "mock server never reported its cwd"
        served_cwd = Path(cwd_file.read_text())
        assert served_cwd != repo.resolve()
        assert str(served_cwd).startswith(str(Path(gen_dir).resolve()))
        # it really is a linked worktree of the repo (a .git FILE, not dir)
        assert (served_cwd / ".git").is_file()
    assert subprocess_head(repo) == head_before      # real repo untouched
    worktrees = subprocess_worktrees(repo)
    assert "hfs_gen_" not in worktrees               # no residue


def test_diagnose_from_symptom_with_acp_generator(
        acp_bin, monkeypatch, repo):
    _install(acp_bin, "mock-acp", MOCK_HAPPY)
    monkeypatch.setenv("MOCK_ACP_REPLY", GOOD_PROPOSAL)
    from harness_first.gui import controller
    cfg = _cfg("mock-acp")
    outcome = controller.diagnose_from_symptom(
        repo, "add() subtracts instead of adding",
        suspect_modules=["calc.py"], llm_config=cfg, timeout_s=120)
    assert outcome.error is None
    assert outcome.llm_raw == GOOD_PROPOSAL
    assert outcome.ok, f"gates rejected the streamed proposal: " \
        f"{outcome.card.verification.proof_summary() if outcome.card else outcome.error}"
    assert "hfs_gen_" not in subprocess_worktrees(repo)


def test_complete_acp_cancel_kills_subprocess_promptly(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_STALL)
    cancel = threading.Event()
    timer = threading.Timer(0.4, cancel.set)
    timer.start()
    start = time.monotonic()
    try:
        with pytest.raises(LLMError, match="cancelled"):
            complete_acp(_cfg("mock-acp"), "hi", workdir=".",
                         cancel=cancel, timeout_s=60)
    finally:
        timer.cancel()
    assert time.monotonic() - start < 2.0, "cancel must kill promptly"


def test_complete_acp_timeout_kills_stalled_agent(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_STALL)
    start = time.monotonic()
    with pytest.raises(LLMError, match="timed out"):
        complete_acp(_cfg("mock-acp"), "hi", workdir=".", timeout_s=1.0)
    assert time.monotonic() - start < 3.0


def test_complete_acp_malformed_json_raises(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_MALFORMED)
    with pytest.raises(LLMError, match="malformed JSON"):
        complete_acp(_cfg("mock-acp"), "hi", workdir=".", timeout_s=10)


def test_complete_acp_nonzero_exit_surfaces_stderr(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_RC2)
    with pytest.raises(LLMError, match=r"rc=2.*boom reason"):
        complete_acp(_cfg("mock-acp"), "hi", workdir=".", timeout_s=10)


def test_complete_acp_unknown_binary_raises(acp_bin):
    with pytest.raises(LLMError, match="not found on PATH"):
        complete_acp(_cfg("no-such-acp-agent-xyz"), "hi", workdir=".")


def test_complete_acp_refuses_prompt_token_template(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_HAPPY)
    with pytest.raises(LLMError, match="session/prompt"):
        complete_acp(_cfg("mock-acp {prompt}"), "hi", workdir=".")


def test_complete_acp_empty_command_raises():
    with pytest.raises(LLMError, match="no ACP command"):
        complete_acp(_cfg("   "), "hi", workdir=".")


# -- zero-token probe ----------------------------------------------------------

def test_test_acp_connection_reports_missing_binary():
    ok, detail = acp_probe("no-such-acp-agent-xyz")
    assert not ok
    assert "not found on PATH" in detail


def test_test_acp_connection_empty_command():
    ok, detail = acp_probe("  ")
    assert not ok
    assert "no command" in detail


def test_test_acp_connection_finds_binary(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_HAPPY)
    ok, detail = acp_probe("mock-acp")
    assert ok
    assert "mock-acp available" in detail


def test_test_acp_connection_uses_discovery_fallback(
        acp_bin, monkeypatch):
    tools = acp_bin / "tools"
    tools.mkdir()
    script = tools / "fakedisc-acp"
    script.write_text(f"#!{sys.executable}\n{MOCK_HAPPY}")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")            # not on PATH
    monkeypatch.setenv("HFS_HARNESS_PATHS", str(tools))
    ok, detail = acp_probe("fakedisc-acp")
    assert ok
    assert "fakedisc-acp available" in detail


# -- settings persistence --------------------------------------------------------

def test_settings_store_roundtrips_acp_kind(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    store.settings.kind = "acp"
    store.settings.url = ""
    store.settings.model = "agy"
    store.settings.command = "agy acp"
    store.upsert_connection("Antigravity named", kind="acp", url="",
                            model="agy", command="agy acp")
    store.save(store.settings)
    loaded = SettingsStore(path)
    s = loaded.load()
    assert s.kind == "acp"
    assert s.command == "agy acp"
    snap = loaded.connection("Antigravity named")
    assert snap == {"kind": "acp", "url": "", "model": "agy",
                    "command": "agy acp"}


def test_settings_store_backward_compatible_with_http_cli(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({
        "provider": "Ollama (local)", "kind": "http",
        "url": "http://localhost:11434/v1", "model": "qwen",
        "command": "",
        "connections": {
            "Hermes CLI": {"kind": "cli", "url": "", "model": "hermes",
                           "command": "hermes -z {prompt}"},
            "Ollama": {"kind": "http", "url": "http://localhost:11434/v1",
                       "model": "qwen", "command": ""},
        }}))
    store = SettingsStore(path)
    s = store.load()
    assert s.kind == "http"
    assert store.connection("Hermes CLI")["kind"] == "cli"
    assert store.connection("Ollama")["kind"] == "http"


def test_settings_store_clamps_unknown_kind(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({
        "kind": "grpc",
        "connections": {"Bad": {"kind": "grpc", "url": "u", "model": "m",
                                "command": "c"}}}))
    store = SettingsStore(path)
    s = store.load()
    assert s.kind == "http"
    assert store.connection("Bad")["kind"] == "http"


def test_acp_presets_exist():
    assert PRESETS["Antigravity (ACP)"]["kind"] == "acp"
    assert PRESETS["Antigravity (ACP)"]["command"] == "agy acp"
    assert PRESETS["OpenCode (ACP)"]["kind"] == "acp"
    assert PRESETS["OpenCode (ACP)"]["command"] == "opencode acp"
    assert PRESETS["Custom ACP"]["kind"] == "acp"


# -- GUI wiring: Connection tab speaks the acp kind ----------------------------

def test_acp_preset_toggles_form_config_and_banner(tk_root, tmp_path):
    pytest.importorskip("tkinter")
    from harness_first.gui.app import HarnessGui
    app = HarnessGui(master=tk_root,
                     settings_path=tmp_path / "llm_settings.json",
                     projects_path=tmp_path / "projects.json")
    try:
        app.provider_combo.set("Antigravity (ACP)")
        app._on_preset()
        assert app.command_var.get() == "agy acp"
        assert str(app.url_entry.cget("state")) == "disabled"
        assert str(app.key_entry.cget("state")) == "disabled"
        assert str(app.command_entry.cget("state")) == "normal"
        cfg = app._current_config()
        assert cfg.command == "agy acp"
        assert cfg.transport == "acp"
        app._set_llm_banner()
        assert "ACP generator" in app.llm_banner.cget("text")
        # back to an HTTP preset: command field disables again
        app.provider_combo.set("Ollama (local)")
        app._on_preset()
        assert str(app.command_entry.cget("state")) == "disabled"
        assert str(app.url_entry.cget("state")) == "normal"
    finally:
        app.close()


def test_acp_named_connection_applies_as_custom_acp(tk_root, tmp_path):
    pytest.importorskip("tkinter")
    from harness_first.gui.app import HarnessGui
    app = HarnessGui(master=tk_root,
                     settings_path=tmp_path / "llm_settings.json",
                     projects_path=tmp_path / "projects.json")
    try:
        app.store.upsert_connection("AGY acp", kind="acp", url="",
                                    model="agy", command="opencode acp")
        app._refresh_connection_combo()
        app.conn_combo.set("AGY acp")
        app._on_connection_apply()
        assert app.provider_combo.get() == "Custom ACP"
        assert app.command_var.get() == "opencode acp"
        assert "ACP generator" in app.llm_banner.cget("text")
        assert "[named: AGY acp]" in app.llm_banner.cget("text")
        # saving the form back persists the acp kind round-trip
        app._on_save_settings()
        loaded = app.store.load()
        assert loaded.kind == "acp"
        assert loaded.command == "opencode acp"
    finally:
        app.close()


# -- helpers --------------------------------------------------------------------

def subprocess_head(repo) -> str:
    import subprocess
    return subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout


def subprocess_worktrees(repo) -> str:
    import subprocess
    return subprocess.run(["git", "-C", str(repo), "worktree", "list"],
                          capture_output=True, text=True).stdout
