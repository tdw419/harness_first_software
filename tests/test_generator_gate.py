"""Generator–Gate integration: CLI agents route through the throwaway
worktree, corpus records land on every gate verdict, the Connection tab
toggles kinds and binds discovered binaries."""
import json
import os
import stat

from harness_first.gui import controller
from harness_first.gui.settings import (
    DEFAULT_PROVIDER,
    LLMSettings,
    PRESETS,
    SettingsStore,
)
from harness_first.pipeline.llm import LLMConfig
from harness_first.pipeline.discovery import scan_installed

from conftest import GOOD_PROPOSAL
from fixture_repo import VACUOUS_PROPOSAL

CFG_HTTP = LLMConfig(url="http://x/v1", model="m", key_present=False)


def test_cli_diagnosis_routes_generator_through_worktree(repo, monkeypatch):
    """Injected complete_fn must receive a workdir that is a DETACHED
    worktree at HEAD — never the real repo."""
    seen = {}

    def stub(config, prompt, key=None, workdir=None):
        seen["workdir"] = workdir
        seen["prompt_has_note"] = "GENERATOR ENVIRONMENT" in prompt
        # checked INSIDE the generator window — the worktree is removed
        # by the time diagnose returns
        seen["workdir_has_calc"] = os.path.exists(
            os.path.join(workdir or "", "calc.py"))
        return GOOD_PROPOSAL

    cfg = LLMConfig(url="", model="hermes", key_present=False,
                    command="fake-agent -z {prompt}")
    outcome = controller.diagnose_from_symptom(
        repo, "add() subtracts", suspect_modules=["calc.py"],
        llm_config=cfg, complete_fn=stub)
    assert outcome.ok, outcome.error
    wd = seen["workdir"]
    assert wd is not None and wd != str(repo)
    assert seen["workdir_has_calc"]
    assert seen["prompt_has_note"]
    assert outcome.generator == "fake-agent"
    assert outcome.receipt_json and outcome.prompt
    assert not os.path.exists(wd)                      # cleaned up after


def test_http_diagnosis_gets_no_workdir(repo):
    def stub(config, prompt, key=None, workdir=None):
        assert workdir is None
        return GOOD_PROPOSAL

    outcome = controller.diagnose_from_symptom(
        repo, "add() subtracts", llm_config=CFG_HTTP, complete_fn=stub)
    assert outcome.ok, outcome.error


def test_corpus_records_gate_passed_run(repo, tmp_path, monkeypatch):
    corpus_file = tmp_path / "corpus.jsonl"
    monkeypatch.setenv("HFS_CORPUS", "1")
    monkeypatch.setenv("HFS_CORPUS_PATH", str(corpus_file))
    outcome = controller.diagnose_from_symptom(
        repo, "add() subtracts", suspect_modules=["calc.py"],
        llm_config=CFG_HTTP,
        complete_fn=lambda c, p, k=None: GOOD_PROPOSAL)
    assert outcome.ok
    assert outcome.corpus_ref
    record = json.loads(corpus_file.read_text().splitlines()[0])
    assert record["ok"] is True
    assert record["generator"] == "m @ http://x/v1"
    assert record["receipt"]
    assert record["prompt"]
    assert record["test_code"] == outcome.card.proposal.test_code
    assert record["patch_diff"]
    assert record["scope"] == "core"
    mode = stat.S_IMODE(corpus_file.stat().st_mode)
    assert mode == 0o600


def test_corpus_records_gate_failed_run_to_rejected(repo, tmp_path,
                                                    monkeypatch):
    corpus_file = tmp_path / "corpus.jsonl"
    monkeypatch.setenv("HFS_CORPUS", "1")
    monkeypatch.setenv("HFS_CORPUS_PATH", str(corpus_file))
    outcome = controller.diagnose_from_symptom(
        repo, "add() subtracts", llm_config=CFG_HTTP,
        complete_fn=lambda c, p, k=None: VACUOUS_PROPOSAL)
    assert not outcome.ok
    rejected = corpus_file.with_name("rejected.jsonl")
    assert rejected.exists()
    record = json.loads(rejected.read_text().splitlines()[0])
    assert record["ok"] is False
    assert record["failed_gate"]
    assert "gate RED: FAIL" in record["proof_summary"]  # retry/DPO signal
    assert not corpus_file.exists()                    # nothing accepted yet


# -- model-agnostic retry loop (execution feedback > one-shot) ----------------

def test_retry_loop_feeds_gate_proof_back_into_prompt(repo):
    """The Databricks finding: attempt 2 with the gate's own proof as
    feedback beats one-shot. Generator-agnostic — lives in the harness."""
    calls = []

    def flaky_generator(config, prompt, key=None, workdir=None):
        calls.append(prompt)
        return VACUOUS_PROPOSAL if len(calls) == 1 else GOOD_PROPOSAL

    outcome = controller.diagnose_with_retry(
        repo, "add() subtracts", llm_config=CFG_HTTP,
        complete_fn=flaky_generator, max_attempts=3)
    assert outcome.ok, outcome.error
    assert outcome.attempts == 2
    assert len(calls) == 2
    assert "PREVIOUS ATTEMPT REJECTED" not in calls[0]
    assert "PREVIOUS ATTEMPT REJECTED" in calls[1]
    assert "gate RED: FAIL" in calls[1]              # the proof itself


def test_retry_loop_stops_on_success(repo):
    outcome = controller.diagnose_with_retry(
        repo, "add() subtracts", llm_config=CFG_HTTP,
        complete_fn=lambda c, p, k=None: GOOD_PROPOSAL, max_attempts=3)
    assert outcome.ok
    assert outcome.attempts == 1


def test_retry_loop_gives_up_after_budget(repo):
    outcome = controller.diagnose_with_retry(
        repo, "add() subtracts", llm_config=CFG_HTTP,
        complete_fn=lambda c, p, k=None: VACUOUS_PROPOSAL, max_attempts=2)
    assert not outcome.ok
    assert outcome.attempts == 2


def test_cancelled_run_writes_no_corpus(repo, tmp_path, monkeypatch):
    import threading
    corpus_file = tmp_path / "corpus.jsonl"
    monkeypatch.setenv("HFS_CORPUS", "1")
    monkeypatch.setenv("HFS_CORPUS_PATH", str(corpus_file))
    cancel = threading.Event()
    cancel.set()
    outcome = controller.diagnose_from_symptom(
        repo, "bug", llm_config=CFG_HTTP,
        complete_fn=lambda c, p, k=None: GOOD_PROPOSAL, cancel=cancel)
    assert outcome.cancelled
    assert not corpus_file.exists()
    assert not corpus_file.with_name("rejected.jsonl").exists()


# -- settings: kind + command persistence -------------------------------------

def test_cli_presets_carry_kind_and_command():
    for name in ("Hermes (CLI)", "Codex (CLI)", "Claude Code (CLI)",
                 "Gemini (CLI)", "agy-ask (CLI)", "Custom CLI"):
        preset = PRESETS[name]
        assert preset["kind"] == "cli", name
        assert "command" in preset, name
    assert PRESETS["Ollama (local)"]["kind"] == "http"
    assert DEFAULT_PROVIDER == "Ollama (local)"


def test_settings_round_trip_kind_and_command(tmp_path):
    store = SettingsStore(tmp_path / "s.json")
    store.save(LLMSettings(provider="Hermes (CLI)", url="", model="hermes",
                           kind="cli", command="hermes -z {prompt}"))
    loaded = SettingsStore(tmp_path / "s.json").load()
    assert loaded.kind == "cli"
    assert loaded.command == "hermes -z {prompt}"


def test_settings_load_coerces_bad_kind(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"provider": "Custom", "kind": "carrier-pigeon"}))
    assert SettingsStore(path).load().kind == "http"


def test_legacy_settings_without_kind_load_as_http(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"provider": "OpenAI",
                                "url": "https://api.openai.com/v1",
                                "model": "gpt-4o-mini"}))
    s = SettingsStore(path).load()
    assert s.kind == "http"
    assert s.command == ""


# -- discovery → absolute-path binding -----------------------------------------

def test_scan_installed_finds_real_harnesses_on_this_machine():
    results = scan_installed()
    names = {r["name"] for r in results}
    assert "hermes" in names
    entry = next(r for r in results if r["name"] == "hermes")
    assert entry["path"].startswith("/")
