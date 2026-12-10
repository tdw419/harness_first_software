import os

import pytest

from harness_first.gui import controller
from harness_first.pipeline.memory import RuleMemoryStore

# NOTE: imports must stay top-level — a missing module IS the RED state.


@pytest.fixture
def store(tmp_path, monkeypatch):
    """Memory enabled, pointed at a throwaway db."""
    monkeypatch.setenv("HFS_MEMORY_PATH", str(tmp_path / "memory.db"))
    monkeypatch.delenv("HFS_MEMORY", raising=False)
    return RuleMemoryStore()


def _seed_three_topics(s):
    """>=3 distinct topics/modules — the distinct-input gate corpus."""
    s.record(repo_name="proj", suspect_modules=["decoder.py"],
             failed_gate="RED", symptom="segfault inside decoder loop",
             lesson="decoder segfault: check the ring index wrap before "
                    "dereferencing frame pointers")
    s.record(repo_name="proj", suspect_modules=["verifier.py"],
             failed_gate="SUITE", symptom="flaky timeout in CI suite",
             lesson="flaky suite timeout: pacing sleeps between worktree "
                    "test batches fixed the CI timeout")
    s.record(repo_name="proj", suspect_modules=["patchapply.py"],
             failed_gate="APPLY", symptom="patch context mismatch on apply",
             lesson="patch apply fails: normalize a/ b/ prefixes and "
                    "recount hunks before patch --fuzz=3")


# --- 1. two-state capture -> retrieve (distinct-input gate) ---------------

def test_empty_memory_returns_zero_hits(store):
    hits = store.search("segfault decoder")
    assert hits == []


def test_capture_then_ranked_retrieval_across_three_topics(store):
    _seed_three_topics(s=store)
    q_lesson = [
        ("segfault decoder ring", "decoder segfault: check the ring"),
        ("flaky CI timeout pacing", "flaky suite timeout: pacing"),
        ("apply patch fuzz recount", "patch apply fails: normalize"),
    ]
    seen_lessons = []
    for query, needle in q_lesson:
        hits = store.search(query)
        assert len(hits) >= 1, f"no hits for {query!r}"
        assert needle in hits[0]["lesson"], (
            f"top hit for {query!r} is the wrong lesson: "
            f"{hits[0]['lesson']!r}")
        seen_lessons.append(hits[0]["lesson"])
    assert len(set(seen_lessons)) == 3  # distinct inputs -> distinct winners


def test_search_survives_punctuation_and_operators(store):
    """Arbitrary punctuation in a query must never raise
    sqlite3.OperationalError (FTS5 query syntax injection)."""
    _seed_three_topics(s=store)
    for nasty in ["decoder: (segfault) OR", '"flaky" NEAR timeout*',
                  "a-b_c AND (", "---", ""]:
        hits = store.search(nasty)  # must not raise
        assert isinstance(hits, list)


# --- 2. redaction & permissions ------------------------------------------

def test_records_are_scrubbed(store):
    secret_file = os.path.expanduser("~") + "/secret/token.txt"
    store.record(
        repo_name="proj", suspect_modules=["m.py"], failed_gate="RED",
        symptom=f"crash reading {secret_file}",
        lesson="Bearer eyAbCdEf123456 leaked from https://user:hunter2@host/"
               "api and key sk-abcdefghijklmnopqrstuvwx",
        source="gate")
    hits = store.search("leaked api key")
    assert len(hits) == 1
    blob = "".join(str(v) for v in hits[0].values())
    assert secret_file not in blob
    assert "eyAbCdEf123456" not in blob
    assert "hunter2" not in blob
    assert "sk-abcdefghijklmnopqrstuvwx" not in blob
    assert "[REDACTED]" in blob


def test_db_file_is_chmod_0600(store, tmp_path):
    store.record(repo_name="p", suspect_modules=[], failed_gate="RED",
                 symptom="s", lesson="l", source="gate")
    import os
    mode = os.stat(tmp_path / "memory.db").st_mode & 0o777
    assert mode == 0o600


# --- 3. opt-out ----------------------------------------------------------

def test_hfs_memory_0_disables_writes_and_reads(tmp_path, monkeypatch):
    monkeypatch.setenv("HFS_MEMORY", "0")
    monkeypatch.setenv("HFS_MEMORY_PATH", str(tmp_path / "memory.db"))
    s = RuleMemoryStore()
    s.record(repo_name="p", suspect_modules=[], failed_gate="RED",
             symptom="s", lesson="l", source="gate")  # no-op, must not raise
    assert s.search("s") == []
    assert not (tmp_path / "memory.db").exists()


# --- 4. controller injection ---------------------------------------------

def test_diagnose_prompt_carries_fenced_memory(store, tmp_path, monkeypatch):
    """The lesson must appear inside a prior-failures fence, capped at 4k."""
    monkeypatch.setenv("HFS_MEMORY_PATH", str(tmp_path / "memory.db"))
    long_tail = (" pointer arithmetic regression reproduces only under "
                 "paced batches") * 100  # ~6.7k chars: record-time cap bites
    store.record(repo_name="calcproj", suspect_modules=["calc.py"],
                 failed_gate="RED",
                 symptom="add() subtracts instead of adding",
                 lesson="add() bug: previous fix flipped the operator "
                        "again — assert add(2,3)==5 first. " + long_tail,
                 source="gate")
    cap = controller.FEEDBACK_CAP
    hits = store.search("add subtract operator")
    assert len(hits) == 1
    assert len(hits[0]["lesson"]) <= cap  # record-time LESSON_CAP
    assert len(hits[0]["lesson"]) > cap - 100  # the lesson fills the cap

    outcome = controller.diagnose_from_symptom(
        tmp_path / "calcproj", "add() subtracts instead of adding",
        suspect_modules=["calc.py"],
        llm_config=controller.LLMConfig(url="http://localhost:1", model="m",
                                        key_present=False),
        complete_fn=lambda cfg, prompt, key=None, workdir=None: "unused",
    )
    assert outcome.prompt.count("<<<UNTRUSTED source=prior-failures") == 1
    fenced = outcome.prompt.split(
        "<<<UNTRUSTED source=prior-failures", 1)[1]
    body = fenced.split(">>>", 1)[1].split("<<<END UNTRUSTED", 1)[0]
    assert len(body.strip()) <= cap  # fence newlines don't count
    assert "previous fix flipped the operator" in body


def test_gate_failure_recorded_into_memory(store, tmp_path, monkeypatch, repo):
    """TWO-STATE gate: a RED verdict must land a row in the store."""
    monkeypatch.setenv("HFS_MEMORY_PATH", str(tmp_path / "memory.db"))
    assert store.search("calc") == []  # non-zero-activity check: starts empty
    proposal = (
        "```test\nfrom calc import add\n\n\n"
        "def test_add_must_add():\n"
        "    assert add(2, 3) == 5, 'add() subtracts instead of adding'\n"
        "```\n```patch\n--- a/calc.py\n+++ b/calc.py\n"
        "@@ -1,5 +1,5 @@\n def add(a, b):\n-    return a - b\n"
        "+    return a - b  # still wrong\n\n\n def sub(a, b):\n```")
    outcome = controller.diagnose_from_symptom(
        repo, "add() subtracts instead of adding",
        suspect_modules=["calc.py"],
        llm_config=controller.LLMConfig(url="http://localhost:1", model="m",
                                        key_present=False),
        complete_fn=lambda cfg, prompt, key=None, workdir=None: proposal,
    )
    assert outcome.card is not None and not outcome.card.verification.ok
    hits = store.search("subtract calc")
    assert len(hits) == 1
    assert hits[0]["failed_gate"] == outcome.card.verification.failed_gate


def test_record_discard_helper(store):
    controller.record_discard(symptom="segfault inside decoder loop",
                              suspect_modules=["decoder.py"],
                              reason="wrong approach: needs ring wrap check",
                              repo_name="proj", store=store)
    hits = store.search("decoder segfault approach")
    assert len(hits) == 1
    assert hits[0]["source"] == "discard"
