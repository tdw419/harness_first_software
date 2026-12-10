"""r10 — Rule Memory UI in the Diagnose tab.

Three gates:
  1. two-state prior-failures panel: empty DB -> "no matching prior
     failures"; seeded DB -> matching top hits for >=3 DISTINCT symptoms
     (distinct-input gate: identical-output-for-all-inputs is a broken
     reader, not a pass).
  2. discard recording: Discard with a reason round-trips through
     controller.record_discard into FTS5 with source == "discard",
     while the card is still discarded with nothing landed.
  3. opt-out: HFS_MEMORY=0 shows "memory: off" and both buttons
     succeed WITHOUT creating the database file (anti-tautology: the
     absence of the file is the measured state).

The memory store is env-configured at call time, so monkeypatching
HFS_MEMORY_PATH / HFS_MEMORY before constructing the app is enough —
no user config files are touched.
"""
from types import SimpleNamespace

import pytest

from harness_first.gui.app import HarnessGui
from harness_first.pipeline.memory import RuleMemoryStore

pytestmark = pytest.mark.usefixtures("reap_tk")


@pytest.fixture
def memory_db(tmp_path, monkeypatch):
    """Memory enabled, pointed at a throwaway db."""
    db = tmp_path / "memory.db"
    monkeypatch.setenv("HFS_MEMORY_PATH", str(db))
    monkeypatch.delenv("HFS_MEMORY", raising=False)
    return db


def make_app(tk_root):
    return HarnessGui(master=tk_root)


def _seed_three_topics(store):
    """>=3 distinct topics — the distinct-input gate corpus."""
    store.record(failed_gate="RED", symptom="segfault inside decoder loop",
                 lesson="decoder segfault: check the ring index wrap "
                        "before dereferencing frame pointers", source="gate")
    store.record(failed_gate="SUITE", symptom="flaky timeout in CI suite",
                 lesson="flaky suite timeout: pacing sleeps between "
                        "worktree test batches fixed the CI timeout",
                 source="gate")
    store.record(failed_gate="APPLY",
                 symptom="patch context mismatch on apply",
                 lesson="patch apply fails: normalize a/ b/ prefixes and "
                        "recount hunks before patch --fuzz=3", source="gate")


def fake_verified_outcome():
    """A verified DiffCard riding the normal event path — the same
    shape test_gui_app.py uses; nothing real is verified here."""
    verification = SimpleNamespace(ok=True, failed_gate="")
    proposal = SimpleNamespace(patch_diff="--- a/x\n+++ b/x\n")
    card = SimpleNamespace(
        verification=verification,
        proposal=proposal,
        scope=SimpleNamespace(value="core"),
        summary=lambda: "=== DIFF CARD (inert — nothing landed) ===",
    )
    return SimpleNamespace(repo="r", card=card, error=None, cancelled=False)


def load_verified_card(app):
    app._events.put(("done", fake_verified_outcome()))
    app._drain_events()


# --- 1. two-state prior-failures panel -------------------------------------


def test_empty_memory_check_shows_no_matches(tk_root, memory_db):
    app = make_app(tk_root)
    try:
        app.memory_check_btn.invoke()          # the button itself is wired
        preview = app.memory_preview.get("1.0", "end")
        assert "no matching prior failures" in preview
        assert app.memory_status_var.get() == "memory: on (0 lessons)"
        assert app._memory_hits == []          # zero hits is measured, not assumed
    finally:
        app.close()


def test_seeded_memory_populates_preview_for_three_distinct_symptoms(
        tk_root, memory_db):
    _seed_three_topics(RuleMemoryStore())
    app = make_app(tk_root)
    try:
        probes = [
            ("segfault decoder ring",
             "decoder segfault: check the ring"),
            ("flaky CI timeout pacing",
             "flaky suite timeout: pacing"),
            ("apply patch fuzz recount",
             "patch apply fails: normalize"),
        ]
        top_lessons = []
        for query, needle in probes:
            app.symptom.delete("1.0", "end")
            app.symptom.insert("1.0", query)
            app.memory_check_btn.invoke()
            hits = app._memory_hits
            assert hits, f"no memory hits for {query!r}"
            assert needle in hits[0]["lesson"], (
                f"top hit for {query!r} is the wrong lesson: "
                f"{hits[0]['lesson']!r}")
            assert needle in app.memory_preview.get("1.0", "end"), (
                f"preview does not render the top hit for {query!r}")
            top_lessons.append(hits[0]["lesson"])
        assert len(set(top_lessons)) == 3  # distinct inputs -> distinct winners
    finally:
        app.close()


# --- 2. discard recording ---------------------------------------------------


def test_discard_with_reason_records_lesson(tk_root, memory_db):
    app = make_app(tk_root)
    try:
        load_verified_card(app)
        assert app._card is not None           # non-zero activity before teardown
        app.discard_reason_var.set("wrong abstraction layer")
        app.discard_btn.invoke()
        # the card is still discarded, nothing landed
        assert app._card is None
        assert str(app.apply_btn["state"]) == "disabled"
        # ...and the lesson is queryable with the recorded source
        hits = RuleMemoryStore().search("wrong abstraction layer")
        assert hits, "discard lesson was not recorded"
        discard_hits = [h for h in hits
                        if h["source"] == "discard"
                        and "wrong abstraction layer" in h["lesson"]]
        assert discard_hits, f"no source='discard' lesson in {hits!r}"
    finally:
        app.close()


def test_discard_without_reason_still_records_default_note(
        tk_root, memory_db):
    app = make_app(tk_root)
    try:
        load_verified_card(app)
        app.discard_reason_var.set("")
        app.discard_btn.invoke()
        hits = RuleMemoryStore().search("discarded by operator")
        assert any(h["source"] == "discard" for h in hits)
    finally:
        app.close()


# --- 3. opt-out resilience ---------------------------------------------------


def test_memory_off_shows_off_and_creates_no_db(tk_root, tmp_path,
                                                monkeypatch):
    db = tmp_path / "never_created.db"
    monkeypatch.setenv("HFS_MEMORY_PATH", str(db))
    monkeypatch.setenv("HFS_MEMORY", "0")
    app = make_app(tk_root)
    try:
        assert "memory: off" in app.memory_status_var.get()
        app.memory_check_btn.invoke()          # must not raise
        preview = app.memory_preview.get("1.0", "end")
        assert "memory" in preview.lower()
        load_verified_card(app)
        app.discard_reason_var.set("wrong abstraction layer")
        app.discard_btn.invoke()               # must not raise
        assert app._card is None
        assert str(app.discard_btn["state"]) == "disabled"
        assert not db.exists(), "opted-out GUI created a memory db file"
    finally:
        app.close()
