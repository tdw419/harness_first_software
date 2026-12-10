"""r12 — Training Corpus Export section in the GUI (Projects tab).

Gates (driven through the real GUI controls — var set + button invoke,
the same code path an operator's click runs):
  1. Two-state export flow: seeded accepted + rejected corpus
     (corpus.jsonl + rejected.jsonl, an `applied` event, a planted
     secret) -> GUI export on the background worker writes sft.jsonl /
     dpo.jsonl / summary.json (all chmod 0600), scrubs the planted
     secret, and updates the GUI summary readout + status line with the
     exact counts. TWO-STATE: the output files must NOT exist before
     the button fires.
  2. `applied only` toggle: the applied-only SFT export is strictly the
     human-applied subset — a DISTINCT record count vs the
     applied_only=False export of the same corpus.
  3. Empty / whitespace output directory: inline error in the status
     line, no worker thread spawned, no traceback dialog, the Tk
     mainloop keeps running.
"""
import json
import stat
import time

import pytest

from harness_first.gui.app import HarnessGui
from harness_first.pipeline.corpus import CORPUS_ENV

pytestmark = pytest.mark.usefixtures("reap_tk")

SECRET = "Bearer sk-SUPERSECRETTOKEN123"
APPLIED_PROMPT = "fix the off-by-one in count_up"
PLAIN_PROMPT = "rename helper_var to total"
DPO_PROMPT = "guard divide_by against zero"
CHOSEN_DIFF = "--- a/div.py\n+++ b/div.py\n@@\n-    return a / b\n+    return a // b\n"
FAILED_DIFF = "--- a/div.py\n+++ b/div.py\n@@\n-    return a / b\n"


def _seed_corpus(tmp_path):
    """Accepted corpus with two applied-flagged proposals, one plain
    proposal, one `applied` event, and a planted secret; rejected
    corpus with a gate-failed attempt sharing the DPO prompt."""
    acc = tmp_path / "corpus.jsonl"
    rej = tmp_path / "rejected.jsonl"
    applied_ts = "2026-12-10T00:00:01+00:00"
    plain_ts = "2026-12-10T00:00:02+00:00"
    dpo_ts = "2026-12-10T00:00:03+00:00"
    rows = [
        {"timestamp": applied_ts,
         "prompt": f"{APPLIED_PROMPT} (context carries {SECRET})",
         "patch_diff": "--- a/c.py\n+++ b/c.py\n@@\n-    n + 1\n+    n - 1\n",
         "generator": "codex", "scope": "tests"},
        {"timestamp": plain_ts, "prompt": PLAIN_PROMPT,
         "patch_diff": "--- a/r.py\n+++ b/r.py\n@@\n-    helper_var\n+    total\n",
         "generator": "codex", "scope": "src"},
        {"timestamp": dpo_ts, "prompt": DPO_PROMPT,
         "patch_diff": CHOSEN_DIFF, "generator": "codex", "scope": "src"},
        {"event": "applied", "ref": applied_ts},
    ]
    acc.write_text("".join(json.dumps(r) + "\n" for r in rows),
                   encoding="utf-8")
    rej.write_text(json.dumps({
        "timestamp": "2026-12-10T00:00:04+00:00", "prompt": DPO_PROMPT,
        "patch_diff": FAILED_DIFF, "generator": "codex", "scope": "src",
        "failed_gate": "SUITE"}) + "\n", encoding="utf-8")
    return acc, rej


def make_app(tk_root, tmp_path):
    return HarnessGui(master=tk_root,
                      settings_path=tmp_path / "settings.json",
                      rag_path=tmp_path / "rag.json")


def _drain_until(app, predicate, timeout=5.0):
    """Pump the event queue (the poller's job) until predicate() holds."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app._drain_events()
        if predicate():
            return True
        time.sleep(0.02)
    return False


def _wait_idle(app):
    """Let the worker thread fully exit so the next export can start."""
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if app._worker is None or not app._worker.is_alive():
            app._drain_events()
            return
        time.sleep(0.02)


# --- 1. two-state export flow ------------------------------------------------


def test_gui_export_writes_0600_splits_and_updates_readout(
        tk_root, tmp_path, monkeypatch):
    acc, _rej = _seed_corpus(tmp_path)
    monkeypatch.setenv(CORPUS_ENV, str(acc))
    app = make_app(tk_root, tmp_path)
    out_dir = tmp_path / "export"

    # two-state pre-condition: nothing exported yet, readout virgin
    assert not (out_dir / "sft.jsonl").exists()
    assert not (out_dir / "dpo.jsonl").exists()
    initial = app.export_summary_var.get()

    app.export_out_var.set(str(out_dir))
    app.export_btn.invoke()          # operator click path

    assert _drain_until(
        app, lambda: app.export_summary_var.get() != initial), \
        "export finished but the summary readout never updated"

    for name in ("sft.jsonl", "dpo.jsonl", "summary.json"):
        path = out_dir / name
        assert path.exists(), f"{name} missing after GUI export"
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, \
            f"{name} is not chmod 0600"

    sft = [json.loads(line)
           for line in (out_dir / "sft.jsonl").read_text().splitlines()]
    assert len(sft) == 3
    blob = json.dumps(sft)
    assert SECRET not in blob, "planted secret survived the export"
    assert "Bearer [REDACTED]" in blob, "expected scrubbed marker"
    assert sum(1 for r in sft if r["applied"]) == 1

    dpo = [json.loads(line)
           for line in (out_dir / "dpo.jsonl").read_text().splitlines()]
    assert len(dpo) == 1 and dpo[0]["failed_gate"] == "SUITE"

    on_disk = json.loads((out_dir / "summary.json").read_text())
    assert on_disk["sft_records"] == 3
    assert on_disk["dpo_pairs"] == 1
    assert on_disk["scrubbed_count"] >= 1

    readout = app.export_summary_var.get()
    for token in (f"sft_records={on_disk['sft_records']}",
                  f"dpo_pairs={on_disk['dpo_pairs']}",
                  f"scrubbed_count={on_disk['scrubbed_count']}",
                  f"parse_warnings={on_disk['parse_warnings']}",
                  "sft.jsonl", "dpo.jsonl", "summary.json"):
        assert token in readout, f"readout missing {token!r}: {readout}"
    assert "export" in app.status_var.get().lower()


# --- 2. applied-only toggle --------------------------------------------------


def test_applied_only_filters_sft_to_human_applied(
        tk_root, tmp_path, monkeypatch):
    acc, _rej = _seed_corpus(tmp_path)
    monkeypatch.setenv(CORPUS_ENV, str(acc))
    app = make_app(tk_root, tmp_path)

    full_dir = tmp_path / "export_full"
    app.export_out_var.set(str(full_dir))
    app.export_btn.invoke()
    assert _drain_until(app, lambda: (full_dir / "sft.jsonl").exists())
    _wait_idle(app)

    only_dir = tmp_path / "export_applied_only"
    app.export_out_var.set(str(only_dir))
    app.export_applied_var.set(True)
    app.export_btn.invoke()
    assert _drain_until(app, lambda: (only_dir / "sft.jsonl").exists())

    full = [json.loads(line)
            for line in (full_dir / "sft.jsonl").read_text().splitlines()]
    only = [json.loads(line)
            for line in (only_dir / "sft.jsonl").read_text().splitlines()]
    assert len(full) == 3                      # distinct-input sanity
    assert len(only) != len(full)              # distinct output count
    assert len(only) == 1 and only[0]["applied"] is True
    assert only[0]["prompt"].startswith(APPLIED_PROMPT)


# --- 3. empty output directory: inline error, no crash -----------------------


def test_empty_out_dir_surfaces_inline_error_without_worker(
        tk_root, tmp_path, monkeypatch):
    acc, _rej = _seed_corpus(tmp_path)
    monkeypatch.setenv(CORPUS_ENV, str(acc))
    app = make_app(tk_root, tmp_path)

    app.export_out_var.set("   ")              # whitespace-only
    before = app.status_var.get()
    app.export_btn.invoke()                    # must not raise
    app._drain_events()

    assert app.status_var.get() != before
    assert "output directory" in app.status_var.get()
    assert app._worker is None or not app._worker.is_alive(), \
        "validation failure must not spawn a worker thread"
