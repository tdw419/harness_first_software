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
    assert registry.get("good").status is ExtensionStatus.STAGED
    with pytest.raises(ExtensionError, match="staged"):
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


# --- P0-1, P0-4, P0-6, P1-1 regression tests -------------------------------


def test_p0_1_empty_journal_identity_preserved(tmp_path):
    broker = CapabilityBroker(log=EventLog())
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch")
    my_journal = Journal()
    assert len(my_journal) == 0
    reg = ExtensionRegistry(sandbox, journal=my_journal, log=EventLog())
    assert reg.journal is my_journal
    reg.stage("good", GOOD)
    reg.activate("good")
    assert len(my_journal) >= 1


def test_p0_4_journal_persists_replays_and_undoes_across_restart(tmp_path):
    broker = CapabilityBroker(log=EventLog())
    scratch = tmp_path / "scratch"
    sandbox = SubprocessSandbox(broker, scratch_dir=scratch)
    ext_root = scratch / "extensions"
    journal_path = tmp_path / "journal.jsonl"

    j1 = Journal(path=journal_path)
    log1 = EventLog()
    reg1 = ExtensionRegistry(sandbox, journal=j1, root_dir=ext_root, log=log1)
    ext = reg1.stage("good", GOOD)
    reg1.activate("good")
    assert ext.path.exists()
    assert len(j1) == 2  # extension.stage + extension.activate

    # Simulate process restart: new Journal + new ExtensionRegistry + new EventLog
    j2 = Journal(path=journal_path)
    log2 = EventLog()
    reg2 = ExtensionRegistry(sandbox, journal=j2, root_dir=ext_root, log=log2)
    assert reg2.get("good").status is ExtensionStatus.ACTIVE

    # Undo activation -> restores prior STAGED state + emits audit event
    e_act = reg2.journal.undo_last()
    assert e_act is not None and e_act.action == "extension.activate"
    assert reg2.get("good").status is ExtensionStatus.STAGED
    with pytest.raises(ExtensionError, match="staged"):
        reg2.invoke("good")
    assert any(e.type == "extension.undo" for e in log2.events())

    # Undo staging -> removes staged file + removes extension + emits audit event
    e_stage = reg2.journal.undo_last()
    assert e_stage is not None and e_stage.action == "extension.stage"
    assert not ext.path.exists()
    with pytest.raises(ExtensionError, match="unknown extension"):
        reg2.get("good")
    assert len(log2.events("extension.undo")) == 2

    # Third reopen sees empty journal and no extensions
    j3 = Journal(path=journal_path)
    reg3 = ExtensionRegistry(sandbox, journal=j3, root_dir=ext_root, log=EventLog())
    assert len(j3) == 0
    assert reg3.list() == []


def test_p0_6_post_activate_tamper_refused_at_invoke(registry):
    ext = registry.stage("good", GOOD)
    registry.activate("good")
    # 1-byte flip after activation
    raw = bytearray(ext.path.read_bytes())
    raw[-2] = ord("X") if raw[-2] != ord("X") else ord("Y")
    ext.path.write_bytes(bytes(raw))
    with pytest.raises(ExtensionError, match="sha mismatch"):
        registry.invoke("good", arg="hello")


def test_p1_1_homoglyphs_surfaced_at_stage(tmp_path):
    broker = CapabilityBroker(log=EventLog())
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch")
    log = EventLog()
    reg = ExtensionRegistry(sandbox, journal=Journal(), log=log)
    code = "def run(ctx, arg):\n    return '\u0430bc'\n"  # Cyrillic а
    ext = reg.stage("homog", code)
    assert "homoglyphs" in ext.meta and len(ext.meta["homoglyphs"]) == 1
    assert any(e.type == "extension.homoglyphs" for e in log.events())


def test_p0_5_bypass_rejected_before_disk_at_stage(registry):
    with pytest.raises(ExtensionError, match="egress scan rejected"):
        registry.stage("bypass_os", "import math, os\ndef run(ctx, arg): return os.getcwd()\n")
    assert not (registry.root / "bypass_os.py").exists()
    assert registry.get("bypass_os").status is ExtensionStatus.BLOCKED
