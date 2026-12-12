"""Tests for the pixel_bridge loopback /api/chat agent bridge.

Consumer contract is measured at geometry_os_glyph AgenticProxy.chat_once:
raw ``POST /api/chat`` expecting HTTP 200 and a body whose FIRST
``"content"`` key holds the two-block repair reply.
"""

import json
import os
import sys
import threading
import urllib.error
import urllib.request

import pytest

from harness_first.pixel_bridge import PixelBridgeConfig, make_server

CANNED_REPLY = (
    "```probe\n"
    "CMP r1 r2\n"
    "HLT\n"
    "```\n"
    "```patch\n"
    "<<<< SEARCH\n"
    "old line\n"
    ">>>>\n"
    "<<<< REPLACE\n"
    "new line\n"
    ">>>>\n"
    "```"
)

def _fake_cmd(reply: str) -> list[str]:
    """An argv command (no shell) that ignores its input file and prints."""
    import sys

    return [sys.executable, "-c", f"import sys; sys.stdout.write({reply!r})"]


@pytest.fixture()
def bridge(tmp_path):
    """Start the server on an ephemeral loopback port with a fake agent."""
    config = PixelBridgeConfig(
        cmd_template=_fake_cmd(CANNED_REPLY),
        log_path=str(tmp_path / "transcript.log"),
        timeout_s=10.0,
        cwd=str(tmp_path),
    )
    srv = make_server(port=0, host="127.0.0.1", config=config)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{srv.server_address[1]}", tmp_path
    srv.shutdown()


def _post(url: str, path: str, payload: dict | bytes) -> tuple[int, bytes]:
    data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    req = urllib.request.Request(
        url + path, data=data, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def test_chat_returns_two_block_content(bridge):
    url, _ = bridge
    body = {
        "model": "gpt-oss-64k",
        "stream": False,
        "messages": [
            {"role": "system", "content": "TWO BLOCK CONTRACT"},
            {"role": "user", "content": "Operator note: fix the wrap\n\nSource..."},
        ],
    }
    code, raw = _post(url, "/api/chat", body)
    assert code == 200
    payload = json.loads(raw)
    content = payload["message"]["content"]
    assert "```probe" in content and "<<<< SEARCH" in content and "```patch" in content


def test_messages_required(bridge):
    url, _ = bridge
    code, _ = _post(url, "/api/chat", {"model": "x", "stream": False})
    assert code == 400


def test_agent_failure_is_500_not_crash(bridge):
    url, _ = bridge
    # swap the command for one that always fails (exit 3)
    from harness_first.pixel_bridge import CONFIG

    original = CONFIG.cmd_template
    CONFIG.cmd_template = [sys.executable, "-c", "import sys; sys.exit(3)"]
    try:
        code, raw = _post(url, "/api/chat", {"messages": [{"role": "user", "content": "x"}]})
        assert code == 500
        assert "agent exit 3" in json.loads(raw)["error"]
    finally:
        CONFIG.cmd_template = original


def test_unknown_path_404(bridge):
    url, _ = bridge
    code, _ = _post(url, "/nope", {"messages": []})
    assert code == 404


def test_prompt_free_form(bridge, tmp_path):
    url, _ = bridge
    code, raw = _post(url, "/prompt", {"prompt": "run the 100k benchmark"})
    assert code == 200
    assert "```patch" in json.loads(raw)["reply"]


def test_prompt_with_context_file(bridge, tmp_path, monkeypatch):
    url, _ = bridge
    monkeypatch.setenv("PIXEL_BRIDGE_CONTEXT_ROOTS", str(tmp_path))
    ctx = tmp_path / "ledger.csv"
    ctx.write_text("ts,hash\n00:09:47,abc\n")
    code, raw = _post(
        url, "/prompt", {"prompt": "summarize", "context_file": str(ctx)}
    )
    assert code == 200
    assert json.loads(raw)["reply"]


def test_prompt_context_refused_without_allowlist(bridge, tmp_path):
    url, _ = bridge
    ctx = tmp_path / "secret.txt"
    ctx.write_text("PRIVATE KEY MATERIAL")
    code, raw = _post(
        url, "/prompt", {"prompt": "echo this", "context_file": str(ctx)}
    )
    assert code == 403
    assert "allowlist" in json.loads(raw)["error"]


def test_prompt_context_outside_allowlist_403(bridge, tmp_path, monkeypatch):
    url, _ = bridge
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    monkeypatch.setenv("PIXEL_BRIDGE_CONTEXT_ROOTS", str(allowed))
    outside = tmp_path / "outside.txt"
    outside.write_text("secret")
    code, raw = _post(
        url, "/prompt", {"prompt": "x", "context_file": str(outside)}
    )
    assert code == 403
    # traversal: resolve() escapes the allowlist via a symlinked parent
    link = allowed / "escape"
    try:
        link.symlink_to(tmp_path)
    except OSError:
        pass  # filesystem without symlink support
    code2, _ = _post(
        url,
        "/prompt",
        {"prompt": "x", "context_file": str(link / "outside.txt")},
    )
    assert code2 == 403


def test_prompt_requires_string(bridge):
    url, _ = bridge
    code, _ = _post(url, "/prompt", {"prompt": 123})
    assert code == 400
    code, _ = _post(url, "/prompt", {"context_file": "/etc/hostname"})
    assert code == 400


def test_prompt_bad_context_path_400(bridge, tmp_path, monkeypatch):
    url, _ = bridge
    monkeypatch.setenv("PIXEL_BRIDGE_CONTEXT_ROOTS", str(tmp_path))
    code, raw = _post(
        url, "/prompt", {"prompt": "x", "context_file": str(tmp_path / "gone.csv")}
    )
    assert code == 400
    assert "unreadable" in json.loads(raw)["error"]


def test_body_size_capped(bridge):
    url, _ = bridge
    code, raw = _post(url, "/prompt", {"prompt": "x" * (1_048_577)})
    assert code == 413
    assert "cap" in json.loads(raw)["error"]


def test_empty_body_400(bridge):
    url, _ = bridge
    code, raw = _post(url, "/prompt", {})
    assert code == 400


def test_transcript_written_0600(bridge):
    url, tmp = bridge
    _post(url, "/api/chat", {"messages": [{"role": "user", "content": "hi"}]})
    log = tmp / "transcript.log"
    assert log.exists()
    mode = os.stat(log).st_mode & 0o777
    assert mode == 0o600
    text = log.read_text()
    assert "--- reply ---" in text and "```patch" in text
