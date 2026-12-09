"""Corpus capture: JSONL persistence, 0600 perms, accepted/rejected
split, applied events, env overrides. Capture must never break judging."""
import json
import stat

import pytest

from harness_first.pipeline import corpus
from harness_first.pipeline.corpus import append_record, corpus_paths, mark_applied


@pytest.fixture
def corpus_on(tmp_path, monkeypatch):
    """Opt back in (conftest disables capture globally) with tmp paths."""
    path = tmp_path / "corpus.jsonl"
    monkeypatch.setenv("HFS_CORPUS", "1")
    monkeypatch.setenv("HFS_CORPUS_PATH", str(path))
    return path


def test_disabled_by_default_in_tests():
    assert not corpus.enabled()   # conftest autouse fixture set HFS_CORPUS=0


def test_append_accepted_goes_to_corpus_with_0600(corpus_on):
    path, stamp = append_record({"generator": "hermes", "ok": True},
                                accepted=True)
    assert path == corpus_on
    assert stamp           # timestamp returned for applied-event refs
    mode = stat.S_IMODE(path.stat().st_mode)
    assert mode == 0o600
    record = json.loads(path.read_text().splitlines()[0])
    assert record["generator"] == "hermes"
    assert record["timestamp"] == stamp


def test_append_rejected_goes_to_sibling_rejected_jsonl(corpus_on):
    append_record({"ok": False, "failed_gate": "green"}, accepted=False)
    accepted, rejected = corpus_paths()
    assert rejected.exists()
    assert rejected.name == "rejected.jsonl"
    assert not accepted.exists()                       # nothing accepted yet
    rec = json.loads(rejected.read_text().splitlines()[0])
    assert rec["failed_gate"] == "green"


def test_records_are_valid_jsonl_lines(corpus_on):
    for i in range(3):
        append_record({"n": i}, accepted=(i % 2 == 0))
    accepted, _ = corpus_paths()
    lines = accepted.read_text().strip().splitlines()
    assert [json.loads(l)["n"] for l in lines] == [0, 2]


def test_mark_applied_appends_event_record(corpus_on):
    _, stamp = append_record({"generator": "hermes", "ok": True}, accepted=True)
    mark_applied(stamp)
    accepted, _ = corpus_paths()
    events = [json.loads(l) for l in accepted.read_text().splitlines()]
    assert events[-1] == {"timestamp": events[-1]["timestamp"],
                          "event": "applied", "ref": stamp}


def test_disabled_capture_raises_oserror(monkeypatch, tmp_path):
    monkeypatch.setenv("HFS_CORPUS", "0")
    # never assert against the real ~/.config corpus — a live run may
    # have legitimately created it; point the paths at the tmp dir
    monkeypatch.setenv("HFS_CORPUS_PATH", str(tmp_path / "corpus.jsonl"))
    with pytest.raises(OSError):
        append_record({"x": 1}, accepted=True)
    assert not (tmp_path / "corpus.jsonl").exists()


def test_corpus_paths_default_under_config_home(monkeypatch):
    monkeypatch.delenv("HFS_CORPUS_PATH", raising=False)
    accepted, rejected = corpus_paths()
    assert ".config" in str(accepted)
    assert "harness_first" in str(accepted)
    assert rejected.parent == accepted.parent
