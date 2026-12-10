"""r15 — Factory Tab Organ: .factory/ inspector, human promotion
authority, optional tick runner.

Laws under test:
- read-only .factory/ inspection (mtime/bytes invariance),
- escalation register lands as DRAFT and NEVER auto-promotes,
- promote/demote is strictly DRAFT <-> OPEN (never IN_PROGRESS/LANDED),
- EVERY human-gated action refuses while .factory/tick.lock is held
  (two-state gate: held -> refused, released -> allowed) and spawns
  0 subprocesses while held,
- tick runner is argv-only (shlex, no shell), uses temp FILES (no
  pipe deadlock), enforces timeout_s, cooperatively cancels, and
  scrubs secrets/home paths from output,
- the GUI organ mounts/unmounts cleanly and its Promote button no-ops
  with an inline tick.lock reason while the lock is held.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

import fcntl

import harness_first.gui.factory_tab as ft
from harness_first.gui.app import HarnessGui
from harness_first.gui.factory_tab import (
    FactoryConfig,
    FactoryConfigStore,
    FactoryTabError,
    inspect_lane,
    is_tick_locked,
    register_escalation,
    run_tick,
    set_rung_status,
)

pytestmark = pytest.mark.usefixtures("reap_tk")


# --- fixtures -----------------------------------------------------------------


def make_factory_repo(tmp_path: Path) -> Path:
    """A mocked project repo with a realistic .factory/ lane."""
    repo = tmp_path / "proj"
    fac = repo / ".factory"
    (fac / "tickets").mkdir(parents=True)
    (fac / "asks").mkdir()
    (fac / "receipts").mkdir()
    (repo / ".git").mkdir()
    queue = {
        "lane": "demo",
        "charter": "demo charter",
        "rules": ["never auto-promote"],
        "rungs": {
            "r1": {"status": "LANDED", "title": "one",
                   "ticket": ".factory/tickets/r1_one.md"},
            "r2": {"status": "DRAFT", "title": "two"},
        },
    }
    (fac / "queue_state.json").write_text(json.dumps(queue), encoding="utf-8")
    (fac / "state.json").write_text(
        json.dumps({"ticks_total": 7, "wakes_total": 3}), encoding="utf-8")
    (fac / "decision_log.jsonl").write_text(
        '{"a": 1}\n{"b": 2}\n', encoding="utf-8")
    (fac / "asks" / "ask_1_packages.md").write_text(
        "ASK: additive install\n", encoding="utf-8")
    (fac / "tickets" / "r1_one.md").write_text("# r1 ticket\n", encoding="utf-8")
    (fac / "tickets" / "esc_001_demo.md").write_text(
        "# ESCALATION TICKET\n\nstage_ticket() emitted this.\n",
        encoding="utf-8")
    (fac / "receipts" / "r1_one.md").write_text(
        "# RECEIPT — r1\n", encoding="utf-8")
    return repo


@pytest.fixture()
def repo(tmp_path) -> Path:
    return make_factory_repo(tmp_path)


class LockHolder:
    """Hold .factory/tick.lock with flock(LOCK_EX) from this process."""

    def __init__(self, repo: Path):
        self.lock = Path(repo) / ".factory" / "tick.lock"
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.touch(exist_ok=True)
        self.fd = os.open(str(self.lock), os.O_RDWR)
        fcntl.flock(self.fd, fcntl.LOCK_EX)   # blocking OK: uncontended

    def release(self):
        fcntl.flock(self.fd, fcntl.LOCK_UN)
        os.close(self.fd)


@pytest.fixture()
def popen_spy(monkeypatch):
    """Count subprocess.Popen calls made through factory_tab's Popen."""
    spawns: list[int] = []
    real = ft.Popen

    def spy(*a, **k):
        spawns.append(1)
        return real(*a, **k)

    monkeypatch.setattr(ft, "Popen", spy)
    return spawns


def queue_bytes(repo: Path) -> bytes:
    return (Path(repo) / ".factory" / "queue_state.json").read_bytes()


# --- config store ---------------------------------------------------------------


def test_config_store_roundtrip_and_chmod_0600(tmp_path):
    path = tmp_path / "factory.json"
    store = FactoryConfigStore(path)
    store.save(FactoryConfig(tick_cmd="make tick"))
    assert path.stat().st_mode & 0o777 == 0o600
    loaded = FactoryConfigStore(path).load()
    assert loaded.tick_cmd == "make tick"   # distinct value round-trips


def test_config_store_drops_secret_fields(tmp_path):
    path = tmp_path / "factory.json"
    path.write_text(json.dumps({
        "tick_cmd": "make tick",
        "api_key": "sk-abcdefgh1234",
        "token": "sup3rsecret",
        "password": "hunter2",
    }), encoding="utf-8")
    store = FactoryConfigStore(path)
    cfg = store.load()
    d = cfg.to_dict()
    assert d["tick_cmd"] == "make tick"
    blob = json.dumps(d)
    assert "sk-abcdefgh1234" not in blob
    assert "sup3rsecret" not in blob
    assert "hunter2" not in blob
    assert "api_key" not in d and "token" not in d and "password" not in d


def test_config_store_missing_and_corrupt_json_defaults(tmp_path):
    missing = FactoryConfigStore(tmp_path / "nope.json").load()
    assert missing.tick_cmd == ""
    bad = tmp_path / "corrupt.json"
    bad.write_text("{not json at all", encoding="utf-8")
    corrupt = FactoryConfigStore(bad).load()
    assert corrupt.tick_cmd == ""           # clean default, no crash


def test_default_config_path_env_override(tmp_path, monkeypatch):
    monkeypatch.delenv(ft.HFS_FACTORY_PATH, raising=False)
    assert FactoryConfigStore(None).path == \
        Path.home() / ".config" / "harness_first" / "factory.json"
    env_path = tmp_path / "env_factory.json"
    monkeypatch.setenv(ft.HFS_FACTORY_PATH, str(env_path))
    store = FactoryConfigStore(None)
    store.save(FactoryConfig(tick_cmd="echo ticked"))
    assert env_path.exists()                # env path wins, home untouched
    assert env_path.stat().st_mode & 0o777 == 0o600


# --- read-only inspection ---------------------------------------------------------


def test_inspect_lane_snapshot_fields(repo):
    snap = inspect_lane(repo)
    assert set(snap.rungs) == {"r1", "r2"}
    assert snap.rungs["r1"]["status"] == "LANDED"
    assert snap.tick_stats.get("ticks_total") == 7
    assert snap.pending_asks == ["ask_1_packages.md"]
    assert snap.unstaged == ["esc_001_demo.md"]   # esc_*.md not in any rung
    assert snap.lock_held is False
    assert len(snap.decision_tail) >= 1 and "a" in snap.decision_tail[0]


def test_inspect_lane_is_read_only(repo):
    """Two-state gate: files exist and differ from each other BEFORE the
    probe (distinct hashes), then every mtime/bytes is invariant across
    inspect_lane — zero mutation on disk."""
    root = Path(repo) / ".factory"
    before = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            before[p] = (p.stat().st_mtime_ns, p.read_bytes())
    assert len(before) >= 6                        # fixture is real
    assert len({h for _, h in before.values()}) >= 5   # distinct inputs
    inspect_lane(repo)
    inspect_lane(repo)
    for p, (mt, data) in before.items():
        assert p.stat().st_mtime_ns == mt
        assert p.read_bytes() == data


def test_inspect_lane_reports_lock_held_two_state(repo):
    holder = LockHolder(repo)
    try:
        assert is_tick_locked(repo) is True
        assert inspect_lane(repo).lock_held is True
    finally:
        holder.release()
    assert is_tick_locked(repo) is False           # released -> allowed
    assert inspect_lane(repo).lock_held is False


def test_inspect_lane_handles_missing_factory(tmp_path):
    bare = tmp_path / "bare"
    bare.mkdir()
    (bare / ".git").mkdir()
    snap = inspect_lane(bare)
    assert snap.rungs == {} and snap.unstaged == []
    assert snap.pending_asks == [] and snap.lock_held is False


# --- promotion state machine -------------------------------------------------------


def test_register_escalation_adds_draft_never_open(repo):
    fac = Path(repo) / ".factory"
    before = json.loads(queue_bytes(repo).decode("utf-8"))
    rung = register_escalation(repo, ".factory/tickets/esc_001_demo.md")
    assert rung["status"] == "DRAFT"               # never OPEN automatically
    after = json.loads(queue_bytes(repo).decode("utf-8"))
    assert after["rungs"]["esc_001_demo"]["status"] == "DRAFT"
    assert after["rungs"]["esc_001_demo"]["ticket"] == \
        ".factory/tickets/esc_001_demo.md"
    # atomic write preserves every pre-existing rung + rule untouched
    for rid, old in before["rungs"].items():
        assert after["rungs"][rid] == old
    assert after["rules"] == before["rules"]
    assert (fac / "tickets" / "esc_001_demo.md").exists()   # file untouched


def test_register_escalation_custom_rung_id(repo):
    rung = register_escalation(repo, ".factory/tickets/esc_001_demo.md",
                               rung_id="esc_001_demo")
    assert rung["status"] == "DRAFT"


def test_promote_demote_round_trip(repo):
    register_escalation(repo, ".factory/tickets/esc_001_demo.md")
    assert set_rung_status(repo, "esc_001_demo", "OPEN")["status"] == "OPEN"
    q = json.loads(queue_bytes(repo).decode("utf-8"))
    assert q["rungs"]["esc_001_demo"]["status"] == "OPEN"
    assert set_rung_status(repo, "esc_001_demo", "DRAFT")["status"] == "DRAFT"
    q = json.loads(queue_bytes(repo).decode("utf-8"))
    assert q["rungs"]["esc_001_demo"]["status"] == "DRAFT"
    assert q["rungs"]["r1"]["status"] == "LANDED"  # neighbours untouched
    assert q["rungs"]["r2"]["status"] == "DRAFT"


def test_set_rung_status_refuses_invalid(repo):
    with pytest.raises(FactoryTabError):
        set_rung_status(repo, "r1", "OPEN")          # LANDED -> OPEN banned
    with pytest.raises(FactoryTabError):
        set_rung_status(repo, "r1", "IN_PROGRESS")   # not a legal target
    with pytest.raises(FactoryTabError):
        set_rung_status(repo, "nope", "OPEN")        # unknown rung
    set_rung_status(repo, "r2", "OPEN")              # DRAFT -> OPEN is legal
    # ...so the three refusals above are real gates, not a broken reader
    q = json.loads(queue_bytes(repo).decode("utf-8"))
    assert q["rungs"]["r1"]["status"] == "LANDED"    # never mutated
    assert q["rungs"]["r2"]["status"] == "OPEN"      # legal transition landed


def test_register_escalation_confines_ticket_path(repo, tmp_path):
    with pytest.raises(FactoryTabError):
        register_escalation(repo, "../outside.md")
    with pytest.raises(FactoryTabError):
        register_escalation(repo, ".factory/tickets/../../escape.md")
    with pytest.raises(FactoryTabError):
        register_escalation(repo, "/etc/passwd")
    escaped = tmp_path / "outside.md"
    assert not escaped.exists()
    with pytest.raises(FactoryTabError):
        register_escalation(repo, ".factory/tickets/missing_file.md")


# --- tick.lock two-state gate across ALL actions -------------------------------------


def test_lock_refuses_all_actions_zero_subprocesses(repo, popen_spy):
    actions = [
        lambda: register_escalation(repo, ".factory/tickets/esc_001_demo.md"),
        lambda: set_rung_status(repo, "r2", "OPEN"),
        lambda: set_rung_status(repo, "r2", "DRAFT"),
        lambda: run_tick("echo ticked", repo),
        lambda: run_tick("echo ticked", repo, dry_run=True),
    ]
    before = queue_bytes(repo)
    holder = LockHolder(repo)
    try:
        assert inspect_lane(repo).lock_held is True    # gate is really closed
        for act in actions:
            with pytest.raises(FactoryTabError, match="tick.lock"):
                act()
    finally:
        holder.release()
    assert popen_spy == []                             # 0 subprocesses while held
    assert queue_bytes(repo) == before                 # byte-identical queue
    # released -> the same actions are allowed again (non-zero activity leg)
    register_escalation(repo, ".factory/tickets/esc_001_demo.md")
    assert set_rung_status(repo, "esc_001_demo", "OPEN")["status"] == "OPEN"
    assert set_rung_status(repo, "esc_001_demo", "DRAFT")["status"] == "DRAFT"
    out = run_tick("echo ticked", repo, dry_run=True)
    assert out["rc"] == 0 and out["argv"] == ["echo", "ticked"]


# --- safe tick runner -----------------------------------------------------------------


def test_run_tick_argv_not_shell_and_scrubs_output(repo):
    out = run_tick("printf '%s-%s' hello ticked", repo)
    assert out["rc"] == 0
    assert "hello-ticked" in out["stdout"]      # argv split worked (no shell)
    out = run_tick("echo Bearer abcsecret123 sk-abcdefgh1234", repo)
    assert "abcsecret123" not in out["stdout"]
    assert "sk-abcdefgh1234" not in out["stdout"]
    assert "[REDACTED]" in out["stdout"]        # scrubbed before returning


def test_run_tick_empty_cmd_refused(repo):
    with pytest.raises(FactoryTabError):
        run_tick("   ", repo)


def test_run_tick_dry_run_spawns_nothing(repo, popen_spy):
    out = run_tick("echo ticked", repo, dry_run=True)
    assert out["rc"] == 0 and popen_spy == []
    assert out["dry_run"] is True


def test_run_tick_timeout_enforced(repo):
    t0 = time.monotonic()
    with pytest.raises(FactoryTabError):
        run_tick("sleep 30", repo, timeout_s=1.0)
    assert time.monotonic() - t0 < 10.0


def test_run_tick_cooperative_cancel(repo):
    cancel = ft.threading.Event()
    cancel.set()
    with pytest.raises(FactoryTabError):
        run_tick("sleep 30", repo, cancel=cancel)


# --- GUI organ integration --------------------------------------------------------------


def make_app(tmp_path):
    return HarnessGui(master=None,
                      settings_path=tmp_path / "llm_settings.json",
                      projects_path=tmp_path / "projects.json")


def test_factory_tab_mounted(tmp_path):
    app = make_app(tmp_path)
    try:
        assert "factory" in app._mounted_tabs
        assert "rag" in app._mounted_tabs
        assert len(app.notebook.tabs()) == 5
        assert app.notebook.tab(4, "text") == "Factory"
        assert app.factory_promote_btn is not None
    finally:
        app.close()


def test_factory_tab_preview_on_select(tmp_path):
    repo = make_factory_repo(tmp_path)
    app = make_app(tmp_path)
    try:
        app.repo_var.set(str(repo))
        app._on_factory_refresh()
        assert app.factory_rung_list.size() == 2   # rungs rendered
        app.factory_rung_list.selection_set(0)
        app._on_factory_rung_selected()
        preview = app.factory_preview.get("1.0", "end")
        assert "# RECEIPT" in preview or "# r1 ticket" in preview
    finally:
        app.close()


def test_factory_promote_updates_queue(tmp_path):
    repo = make_factory_repo(tmp_path)
    app = make_app(tmp_path)
    try:
        app.repo_var.set(str(repo))
        app._on_factory_refresh()
        # select the DRAFT rung by scanning items
        for i, item in enumerate(app.factory_rung_list.get(0, "end")):
            if item.startswith("r2"):
                app.factory_rung_list.selection_set(i)
                break
        app.factory_promote_btn.invoke()
        q = json.loads(queue_bytes(repo).decode("utf-8"))
        assert q["rungs"]["r2"]["status"] == "OPEN"    # human click landed it
    finally:
        app.close()


def test_factory_promote_refused_while_locked_inline(tmp_path):
    repo = make_factory_repo(tmp_path)
    app = make_app(tmp_path)
    holder = LockHolder(repo)
    try:
        app.repo_var.set(str(repo))
        app._on_factory_refresh()
        for i, item in enumerate(app.factory_rung_list.get(0, "end")):
            if item.startswith("r2"):
                app.factory_rung_list.selection_set(i)
                break
        before = queue_bytes(repo)
        app.factory_promote_btn.invoke()
        assert "tick.lock" in app.factory_status_var.get()   # inline reason
        assert queue_bytes(repo) == before                   # no-op on disk
    finally:
        holder.release()
        app.close()


def test_factory_unmount_destroys_widgets(tmp_path):
    app = make_app(tmp_path)
    try:
        frame = app._mounted_tabs["factory"]["frame"]
        app.unmount_tab("factory")
        assert "factory" not in app._mounted_tabs
        assert len(app.notebook.tabs()) == 4
        assert int(frame.winfo_exists()) == 0        # widgets really destroyed
    finally:
        app.close()
