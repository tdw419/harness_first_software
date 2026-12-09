import time

import pytest

from harness_first.gui.app import HarnessGui
from types import SimpleNamespace

from conftest import GOOD_PROPOSAL

pytestmark = pytest.mark.usefixtures("reap_tk")


def make_app(tk_root, complete_fn=None):
    app = HarnessGui(master=tk_root, complete_fn=complete_fn)
    return app


def test_construction_widgets_and_gate_disabled(tk_root):
    app = make_app(tk_root)
    try:
        assert app.diagnose_btn is not None
        assert str(app.apply_btn["state"]) == "disabled"
        assert str(app.discard_btn["state"]) == "disabled"
        assert app.status_var.get() == "ready"
        assert "HFS_LLM" in str(app.llm_banner["text"])
        assert app._after_jobs  # polling is live
    finally:
        app.close()


def test_status_event_drains_to_label_and_log(tk_root):
    app = make_app(tk_root)
    try:
        app._events.put(("status", "hello from the worker"))
        app._drain_events()
        assert app.status_var.get() == "hello from the worker"
        assert "hello from the worker" in app.log.get("1.0", "end")
    finally:
        app.close()


def fake_outcome(ok=True, failed_gate="red"):
    verification = SimpleNamespace(ok=ok, failed_gate=failed_gate)
    proposal = SimpleNamespace(patch_diff="--- a/x\n+++ b/x\n")
    card = SimpleNamespace(
        verification=verification,
        proposal=proposal,
        scope=SimpleNamespace(value="core"),
        summary=lambda: "=== DIFF CARD (inert — nothing landed) ===",
    )
    return SimpleNamespace(repo="r", card=card, error=None, cancelled=False)


def test_done_ok_enables_human_gate(tk_root):
    app = make_app(tk_root)
    try:
        assert str(app.apply_btn["state"]) == "disabled"  # live before
        app._events.put(("done", fake_outcome(ok=True)))
        app._drain_events()
        assert str(app.apply_btn["state"]) == "normal"
        assert str(app.discard_btn["state"]) == "normal"
        assert "DIFF CARD" in app.proof.get("1.0", "end")
    finally:
        app.close()


def test_done_failed_keeps_gate_locked(tk_root):
    app = make_app(tk_root)
    try:
        app._events.put(("done", fake_outcome(ok=False, failed_gate="red")))
        app._drain_events()
        assert str(app.apply_btn["state"]) == "disabled"
        assert "red" in app.status_var.get()
        assert "nothing is landable" in app.diff.get("1.0", "end")
    finally:
        app.close()


def test_error_surfaces_inline_not_dialog(tk_root):
    app = make_app(tk_root)
    try:
        outcome = SimpleNamespace(repo="r", card=None, error="ValueError: bad",
                                  cancelled=False)
        app._events.put(("done", outcome))
        app._drain_events()
        assert "ValueError: bad" in app.status_var.get()
        assert str(app.apply_btn["state"]) == "disabled"
    finally:
        app.close()


def test_cancelled_outcome_lands_nothing(tk_root):
    app = make_app(tk_root)
    try:
        outcome = SimpleNamespace(repo="r", card=None, error=None, cancelled=True)
        app._events.put(("done", outcome))
        app._drain_events()
        assert "nothing" in app.status_var.get()
        assert str(app.apply_btn["state"]) == "disabled"
    finally:
        app.close()


def test_close_is_idempotent_and_cancels_polling(tk_root):
    app = make_app(tk_root)
    assert app._after_jobs  # non-zero activity before teardown (anti-tautology)
    app.close()
    assert not app._after_jobs
    app.close()  # second close must be a no-op, not an error
    assert app._closed


def test_repo_validation_blocks_diagnose_without_worker(tk_root):
    app = make_app(tk_root)
    try:
        import tempfile, pathlib
        app.repo_var.set(str(pathlib.Path(tempfile.mkdtemp())))  # no .git
        app.symptom.insert("1.0", "a bug")
        app._on_diagnose()
        assert "not a git repository" in app.status_var.get()
        assert app._worker is None
    finally:
        app.close()


def test_real_thread_worker_end_to_end(tk_root, repo):
    app = make_app(tk_root, complete_fn=lambda cfg, prompt: GOOD_PROPOSAL)
    try:
        app.repo_var.set(str(repo))
        app.symptom.insert("1.0", "add() subtracts instead of adding")
        app._on_diagnose()
        assert app._worker is not None and app._worker.is_alive()
        deadline = time.time() + 120
        while time.time() < deadline:
            app.root.update()
            time.sleep(0.02)
            if str(app.apply_btn["state"]) == "normal":
                break
        assert str(app.apply_btn["state"]) == "normal"
        assert app._card is not None and app._card.verification.ok
    finally:
        app.close()


def test_idle_event_releases_buttons(tk_root):
    app = make_app(tk_root)
    try:
        app._set_running(True)
        assert str(app.diagnose_btn["state"]) == "disabled"
        app._events.put(("idle", None))
        app._drain_events()
        assert str(app.diagnose_btn["state"]) == "normal"
        assert str(app.cancel_btn["state"]) == "disabled"
    finally:
        app.close()
