import hashlib

import pytest

from harness_first import (
    CapabilityBroker,
    EventLog,
    ExtensionError,
    ExtensionStatus,
    Journal,
    SubprocessSandbox,
    ExtensionRegistry,
)

GOOD = "def run(ctx, arg):\n    return {'echo': arg}\n"
BAD = "import socket\nsocket.socket()\n"
ZERO_WIDTH = "def run(ctx, arg):\n    return 'x\u200b'\n"


@pytest.fixture
def registry(tmp_path):
    broker = CapabilityBroker(log=EventLog())
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch")
    journal = Journal()
    return ExtensionRegistry(sandbox, journal=journal, log=EventLog())


def test_stage_writes_and_pins_sha(registry):
    ext = registry.stage("good", GOOD)
    assert ext.status is ExtensionStatus.STAGED
    on_disk = ext.path.read_bytes()
    assert ext.sha256 == hashlib.sha256(on_disk).hexdigest()


def test_stage_rejects_egress_violations(registry):
    with pytest.raises(ExtensionError, match="egress scan rejected"):
        registry.stage("bad", BAD)
    ext = registry.get("bad")
    assert ext.status is ExtensionStatus.BLOCKED
    assert "socket" in ext.meta["violations"][0]


def test_stage_rejects_invisible_characters(registry):
    with pytest.raises(ExtensionError, match="invisible control"):
        registry.stage("sneaky", ZERO_WIDTH)


def test_staged_extensions_are_inert(registry):
    registry.stage("good", GOOD)
    with pytest.raises(ExtensionError, match="staged"):
        registry.invoke("good", arg="hi")


def test_activation_and_invocation(registry):
    registry.stage("good", GOOD)
    registry.activate("good")
    res = registry.invoke("good", arg="hello")
    assert res.ok and res.value == {"echo": "hello"}


def test_double_stage_rejected(registry):
    registry.stage("good", GOOD)
    with pytest.raises(ExtensionError, match="already staged"):
        registry.stage("good", GOOD)


def test_sha_mismatch_blocks_activation(registry):
    ext = registry.stage("good", GOOD)
    ext.path.write_text("def run(ctx, arg):\n    return 'tampered'\n")
    with pytest.raises(ExtensionError, match="sha mismatch"):
        registry.activate("good")


def test_journal_undo_deactivates(registry):
    registry.stage("good", GOOD)
    registry.activate("good")
    assert registry.get("good").status is ExtensionStatus.ACTIVE
    entry = registry.journal.undo_last()
    assert entry.action == "extension.activate"
    assert registry.get("good").status is ExtensionStatus.REVOKED
    with pytest.raises(ExtensionError, match="revoked"):
        registry.invoke("good")


def test_revoke_then_restage_allowed(registry):
    registry.stage("good", GOOD)
    registry.revoke("good")
    ext = registry.stage("good", GOOD)
    assert ext.status is ExtensionStatus.STAGED


def test_invalid_name_rejected(registry):
    with pytest.raises(ExtensionError, match="invalid extension name"):
        registry.stage("../evil", GOOD)


def test_list_reports_all_states(registry):
    registry.stage("good", GOOD)
    try:
        registry.stage("bad", BAD)
    except ExtensionError:
        pass
    listed = {e["name"]: e["status"] for e in registry.list()}
    assert listed == {"good": "staged", "bad": "blocked"}
