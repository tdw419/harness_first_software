"""Wire-conformance gate for the zero-token ACP initialize handshake probe.

Everything except the live-server leg runs against local stdlib mock ACP
servers — zero network, zero API tokens (the probe NEVER sends
session/prompt). The live leg auto-skips when no ACP binary (agy /
opencode) is installed via discovery.find_harness.
"""
import json
import os
import sys
import time
from pathlib import Path

import pytest

from harness_first.pipeline.acp import probe_acp_handshake
from harness_first.pipeline.acp import test_acp_connection as acp_probe
from harness_first.pipeline.discovery import find_harness


# -- mock ACP stdio servers ----------------------------------------------------

MOCK_INIT_OK = r'''
import json, os, sys

PID_FILE = os.environ.get("MOCK_ACP_PID_FILE", "")
if PID_FILE:
    with open(PID_FILE, "w") as fh:
        fh.write(str(os.getpid()))

line = sys.stdin.readline()
if not line:
    sys.exit(0)
msg = json.loads(line)
sys.stdout.write(json.dumps({
    "jsonrpc": "2.0", "id": msg["id"],
    "result": {"protocolVersion": 1,
               "agentInfo": {"name": "Mock ACP Agent", "version": "0.2"},
               "agentCapabilities": {}}}) + "\n")
sys.stdout.flush()
sys.stdin.readline()   # block until the client tears us down
'''

# wire quirk: some servers negotiate the protocol version as a STRING
MOCK_STR_VERSION = r'''
import json, sys
msg = json.loads(sys.stdin.readline())
sys.stdout.write(json.dumps({
    "jsonrpc": "2.0", "id": msg["id"],
    "result": {"protocolVersion": "1",
               "agentInfo": {"name": "StringVersion Server"}}}) + "\n")
'''

# wire quirk: servers may emit notifications before the initialize response
MOCK_NOTIFY_FIRST = r'''
import json, sys
msg = json.loads(sys.stdin.readline())
sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "agent/up",
                             "params": {"hello": True}}) + "\n")
sys.stdout.write(json.dumps({
    "jsonrpc": "2.0", "id": msg["id"],
    "result": {"protocolVersion": 1,
               "agentInfo": {"name": "Noisy Server"}}}) + "\n")
sys.stdout.flush()
'''

# failure shape (a): plain text on stdout, not JSON-RPC at all
MOCK_PLAINTEXT = r'''
import sys
sys.stdout.write("hello, I am definitely not an ACP server\n")
sys.stdout.flush()
sys.exit(0)
'''

# failure shape (b): immediate non-zero exit with stderr
MOCK_RC2 = r'''
import sys
sys.stderr.write("boom reason\n")
sys.exit(3)
'''

# failure shape (c): accepts the connection then never answers
MOCK_STALL = r'''
import time
time.sleep(120)
'''

# failure shape (d): initialize response missing protocolVersion
MOCK_NO_PV = r'''
import json, sys
msg = json.loads(sys.stdin.readline())
sys.stdout.write(json.dumps({
    "jsonrpc": "2.0", "id": msg["id"],
    "result": {"agentCapabilities": {}}}) + "\n")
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


def _pids_running(binary_path: Path) -> list[int]:
    """PIDs of live processes whose argv[0] matches binary_path (stdlib
    /proc scan — the direct child the probe spawned, or none)."""
    hits = []
    target = str(binary_path)
    for pid_dir in Path("/proc").iterdir():
        if not pid_dir.name.isdigit():
            continue
        try:
            argv0 = (pid_dir / "cmdline").read_bytes().split(b"\0")[0]
        except OSError:
            continue
        if argv0.decode(errors="replace") == target:
            hits.append(int(pid_dir.name))
    return hits


# -- positive: mock ACP handshake ----------------------------------------------

def test_probe_handshake_mock_pass(acp_bin, tmp_path, monkeypatch):
    _install(acp_bin, "mock-acp", MOCK_INIT_OK)
    pid_file = tmp_path / "mock_pid.txt"
    monkeypatch.setenv("MOCK_ACP_PID_FILE", str(pid_file))
    start = time.monotonic()
    ok, detail = probe_acp_handshake("mock-acp", timeout_s=8.0)
    elapsed = time.monotonic() - start
    assert ok, f"expected clean handshake, got: {detail}"
    # detail reports the negotiated protocol version AND the agent name
    assert "protocolVersion=1" in detail
    assert "Mock ACP Agent" in detail
    # NON-ZERO activity BEFORE teardown: the mock really ran and reported
    # its pid — an assertion on a missing file is a tautology
    assert pid_file.exists(), "mock server never ran"
    pid = int(pid_file.read_text())
    # no zombie / live child left behind
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert not _pids_running(acp_bin / "mock-acp"), \
        "probe must not leave a live child process behind"
    assert elapsed < 8.0


def test_probe_handshake_accepts_string_protocol_version(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_STR_VERSION)
    ok, detail = probe_acp_handshake("mock-acp", timeout_s=8.0)
    assert ok, f"string protocolVersion must not fail the handshake: {detail}"
    assert "StringVersion Server" in detail


def test_probe_handshake_tolerates_notifications_before_response(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_NOTIFY_FIRST)
    ok, detail = probe_acp_handshake("mock-acp", timeout_s=8.0)
    assert ok, f"notification interleaving must not break initialize: {detail}"
    assert "Noisy Server" in detail


# -- failure shapes (distinct-input gate: >=3 DISTINCT outputs) ------------------

def test_probe_plain_text_binary_is_not_acp(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_PLAINTEXT)
    ok, detail = probe_acp_handshake("mock-acp", timeout_s=8.0)
    assert not ok
    assert "malformed JSON" in detail, \
        f"must name invalid JSON/ACP response, got: {detail}"


def test_probe_nonzero_exit_reports_stderr_tail(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_RC2)
    ok, detail = probe_acp_handshake("mock-acp", timeout_s=8.0)
    assert not ok
    assert "rc=3" in detail, f"must report the exit code, got: {detail}"
    assert "boom reason" in detail, f"must include stderr tail, got: {detail}"


def test_probe_stalled_server_killed_within_timeout(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_STALL)
    start = time.monotonic()
    ok, detail = probe_acp_handshake("mock-acp", timeout_s=1.0)
    elapsed = time.monotonic() - start
    assert not ok
    assert "timed out" in detail, f"must name the timeout, got: {detail}"
    assert elapsed < 5.0, "stalled server must be killed promptly"
    assert not _pids_running(acp_bin / "mock-acp"), \
        "timeout path must kill + reap the child"


def test_probe_missing_protocol_version_fails(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_NO_PV)
    ok, detail = probe_acp_handshake("mock-acp", timeout_s=8.0)
    assert not ok
    assert "protocolVersion" in detail, \
        f"must name the missing field, got: {detail}"


def test_probe_failure_shapes_yield_distinct_diagnostics(acp_bin):
    """Distinct-input gate: three failure shapes must produce three
    DISTINCT diagnostics (identical-output-for-all-inputs is a broken
    reader, not a pass)."""
    details = []
    for body in (MOCK_PLAINTEXT, MOCK_RC2, MOCK_STALL):
        _install(acp_bin, "mock-acp", body)
        details.append(probe_acp_handshake("mock-acp", timeout_s=1.0)[1])
    assert len(set(details)) == 3, \
        f"failure shapes must be distinguishable, got: {details}"


def test_probe_rejects_unresolvable_binary():
    ok, detail = probe_acp_handshake("no-such-acp-agent-xyz")
    assert not ok
    assert "not found on PATH" in detail


# -- test_acp_connection: binary resolution + live handshake ---------------------

def test_test_acp_connection_full_handshake_reports_server(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_INIT_OK)
    ok, detail = acp_probe("mock-acp")
    assert ok
    assert "mock-acp available" in detail       # binary resolution leg
    assert "protocolVersion=1" in detail        # live handshake leg
    assert "Mock ACP Agent" in detail


def test_test_acp_connection_handshake_false_skips_spawn(acp_bin):
    """handshake=False stays an instant offline PATH-only check: a binary
    that is NOT a valid ACP server still resolves."""
    _install(acp_bin, "mock-acp", MOCK_PLAINTEXT)
    ok, detail = acp_probe("mock-acp", handshake=False)
    assert ok
    assert "handshake skipped" in detail
    # TWO-STATE proof the handshake leg has teeth: same binary with
    # handshake=True must FAIL (a pass here would be a tautology)
    ok2, detail2 = acp_probe("mock-acp", handshake=True)
    assert not ok2, f"non-ACP binary must fail the full probe: {detail2}"


def test_test_acp_connection_binary_but_broken_acp_fails(acp_bin):
    _install(acp_bin, "mock-acp", MOCK_RC2)
    ok, detail = acp_probe("mock-acp")
    assert not ok
    assert "mock-acp available" in detail       # resolved, but...
    assert "boom reason" in detail              # ...handshake failed loudly


def test_test_acp_connection_still_reports_missing_binary():
    ok, detail = acp_probe("no-such-acp-agent-xyz")
    assert not ok
    assert "not found on PATH" in detail


# -- live-server gate (auto-skip when no ACP binary installed) -------------------

def _live_acp_servers():
    found = []
    for name in ("agy", "opencode"):
        path = find_harness(name)
        if path is not None:
            found.append((name, path))
    return found


@pytest.mark.skipif(not _live_acp_servers(),
                    reason="no installed ACP binary found via discovery")
def test_live_acp_server_handshake_zero_token():
    for name, path in _live_acp_servers():
        command = f"{path} acp"
        ok, detail = probe_acp_handshake(command, timeout_s=20.0)
        if ok:
            # negotiated protocol + agent info actually reported
            assert "protocolVersion=" in detail, detail
            assert "agent=" in detail, detail
        else:
            # structured diagnostic, never a hang or an empty shrug
            assert detail.strip(), f"{name}: handshake failed with no detail"
            assert "handshake failed" in detail or "timed out" in detail, \
                f"{name}: unstructured failure: {detail}"
        # never leave a live child behind
        assert not _pids_running(path), \
            f"{name}: probe leaked a live child process"
