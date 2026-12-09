"""Headless controller tests — the full GUI logic without a display."""
import threading

from harness_first.gui import controller
from harness_first.pipeline.llm import LLMConfig

from conftest import GOOD_PROPOSAL, REGRESSION_PATCH_PROPOSAL

CFG = LLMConfig(url="http://localhost:11434/v1", model="stub", key_present=False)


def stub_llm(text: str):
    captured = []

    def fn(config, prompt, key=None):
        assert config is CFG or config.model == "stub"
        captured.append(prompt)
        return text

    return fn, captured


def test_full_llm_path_produces_verified_card(repo):
    fn, captured = stub_llm(GOOD_PROPOSAL)
    outcome = controller.diagnose_from_symptom(
        repo, "add() subtracts instead of adding",
        llm_config=CFG, complete_fn=fn,
    )
    assert outcome.error is None
    assert outcome.ok
    assert outcome.card.scope.value == "core"
    # the prompt carried the redacted receipt
    assert any("REDACTED BUG RECEIPT" in p for p in captured)


def test_prompt_carries_suspect_module_source(repo):
    fn, captured = stub_llm(GOOD_PROPOSAL)
    controller.diagnose_from_symptom(
        repo, "add() is wrong",
        suspect_modules=["calc.py"],
        llm_config=CFG, complete_fn=fn,
    )
    prompt = captured[0]
    assert "SUSPECT MODULE calc.py" in prompt
    assert "def add" in prompt


def test_module_path_escape_is_silently_dropped(repo):
    fn, captured = stub_llm(GOOD_PROPOSAL)
    controller.diagnose_from_symptom(
        repo, "bug",
        suspect_modules=["../outside.py"],
        llm_config=CFG, complete_fn=fn,
    )
    assert "../outside.py" not in captured[0]
    assert "outside.py" not in captured[0]


def test_llm_garbage_surfaces_as_error(repo):
    outcome = controller.diagnose_from_symptom(
        repo, "bug", llm_config=CFG,
        complete_fn=lambda c, p, k=None: "sorry, I cannot help with that",
    )
    assert not outcome.ok
    assert outcome.error is not None
    assert "fenced" in outcome.error or "ProposalFormatError" in outcome.error
    assert outcome.card is None


def test_failing_gate_keeps_card_but_not_ok(repo):
    outcome = controller.diagnose_from_proposal(repo, REGRESSION_PATCH_PROPOSAL)
    assert outcome.card is not None
    assert not outcome.ok
    assert outcome.card.verification.failed_gate == "suite"


def test_cancel_before_start_never_calls_llm(repo):
    calls = []

    def fn(config, prompt, key=None):
        calls.append(prompt)
        return GOOD_PROPOSAL

    cancel = threading.Event()
    cancel.set()
    outcome = controller.diagnose_from_symptom(
        repo, "bug", llm_config=CFG, complete_fn=fn, cancel=cancel,
    )
    assert outcome.cancelled
    assert calls == []


def test_pasted_proposal_needs_no_llm(repo):
    outcome = controller.diagnose_from_proposal(repo, GOOD_PROPOSAL)
    assert outcome.ok
    assert outcome.llm_raw == ""


def test_llm_key_is_passed_to_transport(repo):
    seen = {}

    def fn(config, prompt, key=None):
        seen["key"] = key
        return GOOD_PROPOSAL

    outcome = controller.diagnose_from_symptom(
        repo, "bug", llm_config=CFG, llm_key="sk-session-1",
        complete_fn=fn,
    )
    assert outcome.ok
    assert seen["key"] == "sk-session-1"


def test_llm_key_none_keeps_env_fallback_alive(repo):
    seen = {}

    def fn(config, prompt, key=None):
        seen["key"] = key
        return GOOD_PROPOSAL

    controller.diagnose_from_symptom(
        repo, "bug", llm_config=CFG, complete_fn=fn,
    )
    assert seen["key"] is None


def test_progress_messages_fire_in_order(repo):
    seen = []
    controller.diagnose_from_proposal(
        repo, GOOD_PROPOSAL, progress=seen.append,
    )
    assert seen == [
        "parsing two-block proposal",
        "verifying in isolated worktree (RED / GREEN / SUITE)",
        "verification PASSED (core scope)",
    ]
