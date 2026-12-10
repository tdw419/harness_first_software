"""r7 — stage_ticket() escalation + max-3 bounded retry lock.

RED-first gate: everything here fails before
src/harness_first/pipeline/escalation.py and the controller/GUI wiring
exist.
"""
import pytest

from harness_first.gui import controller
from harness_first.pipeline.llm import LLMConfig

from conftest import GOOD_PROPOSAL

CFG = LLMConfig(url="http://localhost:11434/v1", model="stub", key_present=False)

# Valid new-file diff that also fixes the buggy calc.py, so the tier1
# file survives RED and the gates pass — the ONLY rejection must come
# from the protected-path check, not the verifier.
TIER1_PROPOSAL = '''```test
from calc import add


def test_add_must_add():
    assert add(2, 3) == 5, "add() subtracts instead of adding"
```
```patch
--- a/calc.py
+++ b/calc.py
@@ -1,5 +1,5 @@
 def add(a, b):
-    return a - b
+    return a + b
 
 
 def sub(a, b):
--- a/src/harness_first/tier1/core.py
+++ b/src/harness_first/tier1/core.py
@@ -0,0 +1 @@
+VALUE = 1
```'''

SECRET_SYMPTOM = (
    "billing hook raises on /home/jericho/secrets/ledger.csv — "
    "auth header was 'Bearer sk-live-abc123def456ghi789', "
    "callback url https://user:hunter2@api.example.invalid/v1, "
    "fallback token ghp_AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA, "
    "and the AWS key AKIAIOSFODNN7EXAMPLE"
)


def failing_llm():
    calls = []

    def fn(config, prompt, key=None):
        calls.append(prompt)
        return "not a two-block proposal at all"

    return fn, calls


# -- 1. retry lock: 3 strikes -> attempt 4 refused with ZERO LLM calls ------


def test_three_strikes_lock_attempt_four_with_zero_llm_calls(repo):
    from harness_first.pipeline.escalation import RetryGuard, symptom_key

    guard = RetryGuard(max_strikes=3)
    fn, calls = failing_llm()
    kw = dict(llm_config=CFG, complete_fn=fn, retry_guard=guard)

    first = controller.diagnose_with_retry(
        repo, "add() subtracts instead of adding", max_attempts=3, **kw)
    assert first.attempts == 3
    assert not first.ok and first.error
    assert len(calls) == 3
    key = symptom_key(repo, "add() subtracts instead of adding")
    assert guard.is_locked(key)

    # attempt 4: the lock refuses BEFORE the generator is consulted
    fourth = controller.diagnose_with_retry(
        repo, "add() subtracts instead of adding", max_attempts=3, **kw)
    assert len(calls) == 3  # 0 LLM calls on the locked attempt
    assert "loop suspected" in (fourth.error or "")
    assert "stage_ticket" in (fourth.error or "")
    assert getattr(fourth, "escalated", False)


def test_distinct_symptoms_do_not_share_the_lock(repo):
    """Anti-tautology: >=3 distinct keys stay unlocked independently."""
    from harness_first.pipeline.escalation import RetryGuard, symptom_key

    guard = RetryGuard(max_strikes=3)
    fn, calls = failing_llm()
    symptoms = [f"symptom variant {i} of the calc bug" for i in range(3)]
    for s in symptoms:
        controller.diagnose_with_retry(
            repo, s, max_attempts=1,
            llm_config=CFG, complete_fn=fn, retry_guard=guard)
        assert not guard.is_locked(symptom_key(repo, s))
        assert guard.strikes(symptom_key(repo, s)) >= 1  # strike recorded
    assert len(calls) == 3  # every attempt reached the generator
    keys = {symptom_key(repo, s) for s in symptoms}
    assert len(keys) == 3  # >=3 DISTINCT hashes for distinct inputs


# -- 2. protected-path confinement: refused before landing ------------------


def test_protected_path_proposal_refused_and_flagged(repo):
    from harness_first.pipeline.escalation import check_protected_paths

    # unit leg: the tier1 prefix matches the tier1 file, nothing else
    assert check_protected_paths(
        ["src/harness_first/tier1/core.py", "calc.py"],
        ("src/harness_first/tier1/",)) == ["src/harness_first/tier1/core.py"]
    assert check_protected_paths(["calc.py"], ("src/harness_first/tier1/",)) == []

    # controller leg: a verified proposal touching tier1 is refused
    # before landing (card cleared, escalation required)
    calls = []

    def stub_ok(config, prompt, key=None):
        calls.append(prompt)
        return TIER1_PROPOSAL

    outcome = controller.diagnose_with_retry(
        repo, "add() subtracts instead of adding", max_attempts=1,
        llm_config=CFG, complete_fn=stub_ok,
        protected_prefixes=("src/harness_first/tier1/",))
    assert outcome.escalated
    assert outcome.card is None  # nothing landable — refused before landing
    assert "escalation required" in (outcome.error or "").lower()
    assert "src/harness_first/tier1/core.py" in (outcome.error or "")


def test_unprotected_proposal_still_lands_card(repo):
    """The same proposal without the tier1 file keeps its landable card."""
    good_patch = GOOD_PROPOSAL

    def stub_ok(config, prompt, key=None):
        return good_patch

    outcome = controller.diagnose_with_retry(
        repo, "add() subtracts instead of adding", max_attempts=1,
        llm_config=CFG, complete_fn=stub_ok,
        protected_prefixes=("src/harness_first/tier1/",))
    assert outcome.ok
    assert not outcome.escalated


# -- 3. stage_ticket(): redacted, well-formed, path-confined ----------------


def test_stage_ticket_writes_redacted_markdown(tmp_path):
    from harness_first.pipeline.escalation import stage_ticket

    tdir = tmp_path / "tickets"
    path = stage_ticket(
        tdir,
        symptom=SECRET_SYMPTOM,
        failed_gate="red",
        proof_summary="RED gate failed; trace: /home/jericho/private/x.py "
                      "Bearer sk-test-123456789012 and "
                      "https://bob:pw123@host.invalid/x",
        files_changed=["src/harness_first/tier1/core.py"],
        reason="loop suspected — use stage_ticket",
    )
    assert path.exists() and path.suffix == ".md"
    assert path.resolve().parent == tdir.resolve()
    text = path.read_text(encoding="utf-8")
    # well-formed: names the gate, the reason, and the target files
    assert "red" in text
    assert "loop suspected" in text
    assert "src/harness_first/tier1/core.py" in text
    # redaction: zero home paths, bearer tokens, URL creds, key prefixes
    assert "/home/" not in text
    assert "jericho" not in text
    assert "Bearer sk-" not in text
    assert "sk-live-" not in text
    assert "hunter2" not in text
    assert "ghp_" not in text
    assert "AKIA" not in text
    assert "[REDACTED]" in text


def test_stage_ticket_filename_cannot_escape_tickets_dir(tmp_path):
    from harness_first.pipeline.escalation import stage_ticket

    tdir = tmp_path / "tickets"
    tdir.mkdir()
    path = stage_ticket(
        tdir, symptom="s", failed_gate="green",
        proof_summary="p", files_changed=[],
        reason="../../../../very/evil/slug")
    assert path.resolve().parent == tdir.resolve()
    assert ".." not in path.name and "/" not in path.name


# -- 4. reset / success clears the strike counter (two-state) ----------------


def test_reset_and_success_clear_strikes():
    from harness_first.pipeline.escalation import RetryGuard

    guard = RetryGuard(max_strikes=3)
    assert not guard.is_locked("k")  # live (unlocked) before the strikes

    for _ in range(3):
        guard.record_failure("k")
    assert guard.is_locked("k")

    guard.reset("k")
    assert not guard.is_locked("k")  # reset clears

    for _ in range(3):
        guard.record_failure("k")
    assert guard.is_locked("k")
    guard.record_success("k")
    assert not guard.is_locked("k")  # success clears


def test_success_mid_loop_clears_controller_strike_count(repo):
    """max_strikes=2: fail once, then SUCCEED — the success must clear the
    counter so the next failure starts from zero, not the locked state."""
    from harness_first.pipeline.escalation import RetryGuard, symptom_key

    guard = RetryGuard(max_strikes=2)
    fn, calls = failing_llm()

    controller.diagnose_with_retry(
        repo, "the calc bug", max_attempts=1,
        llm_config=CFG, complete_fn=fn, retry_guard=guard)
    assert not guard.is_locked(symptom_key(repo, "the calc bug"))

    def stub_ok(config, prompt, key=None):
        return GOOD_PROPOSAL

    ok = controller.diagnose_with_retry(
        repo, "the calc bug", max_attempts=1,
        llm_config=CFG, complete_fn=stub_ok, retry_guard=guard)
    assert ok.ok
    assert not guard.is_locked(symptom_key(repo, "the calc bug"))

    # if the success had NOT cleared, this next failure would lock;
    # with clearing it stays at one strike and the generator still runs
    again = controller.diagnose_with_retry(
        repo, "the calc bug", max_attempts=1,
        llm_config=CFG, complete_fn=fn, retry_guard=guard)
    assert again.attempts == 1
    assert len(calls) == 2  # failing attempt after success was NOT locked


# -- GUI wiring: Stage ticket button on the Diagnose tab ---------------------


@pytest.mark.usefixtures("reap_tk")
def test_gui_stage_ticket_button_fires_and_reports_path(repo, tk_root):
    from types import SimpleNamespace

    (repo / ".factory" / "tickets").mkdir(parents=True)
    from harness_first.gui.app import HarnessGui
    app = HarnessGui(master=tk_root)
    try:
        assert str(app.ticket_btn["state"]) == "disabled"
        outcome = SimpleNamespace(
            repo=str(repo), card=None, error="loop suspected — use stage_ticket",
            cancelled=False, escalated=True, symptom="boom: the ledger broke",
            llm_raw="", generator="stub", suspect_modules=[],
            verifier_kwargs={})
        app.repo_var.set(str(repo))
        app._events.put(("done", outcome))
        app._drain_events()
        assert str(app.ticket_btn["state"]) == "normal"
        app._on_stage_ticket()
        status = app.status_var.get()
        assert "ticket" in status.lower()
        tickets = list((repo / ".factory" / "tickets").glob("*.md"))
        assert len(tickets) == 1
        assert str(tickets[0]) in status
    finally:
        app.close()


@pytest.mark.usefixtures("reap_tk")
def test_gui_stage_ticket_temp_fallback_when_no_factory(repo, tk_root):
    from types import SimpleNamespace

    from harness_first.gui.app import HarnessGui
    app = HarnessGui(master=tk_root)
    try:
        assert not (repo / ".factory").exists()
        outcome = SimpleNamespace(
            repo=str(repo), card=None, error="gate 'red' failed",
            cancelled=False, escalated=False, symptom="boom again",
            llm_raw="", generator="stub", suspect_modules=[],
            verifier_kwargs={})
        app.repo_var.set(str(repo))
        app._events.put(("done", outcome))
        app._drain_events()
        app._on_stage_ticket()
        status = app.status_var.get()
        assert status
        # the ticket exists either under the repo or the temp fallback
        in_repo = list((repo / ".factory" / "tickets").glob("*.md"))
        if in_repo:
            assert str(in_repo[0]) in status
        else:
            assert ".md" in status  # fallback dir reported in the status line
    finally:
        app.close()
