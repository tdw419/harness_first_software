"""harness-first-judge — the headless JSON gate outer orchestrators
(Hermes, Antigravity, cron, CI) drive. Stdin JSON in, JSON out, exit 0
iff the gates passed."""
import io
import json

import pytest

from harness_first import cli
from harness_first.gui import controller

from conftest import GOOD_PROPOSAL
from fixture_repo import VACUOUS_PROPOSAL


def run_main(payload, monkeypatch, max_attempts=None):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    argv = [] if max_attempts is None else ["--max-attempts", str(max_attempts)]
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    code = cli.main(argv)
    monkeypatch.setattr("sys.stdout", io.StringIO())
    return code, json.loads(out.getvalue())


def test_judge_pasted_proposal_passes(repo, monkeypatch):
    code, out = run_main({"repo": str(repo), "proposal": GOOD_PROPOSAL},
                         monkeypatch)
    assert code == 0
    assert out["ok"] is True
    assert out["scope"] == "core"
    assert out["attempts"] == 1
    assert "gate RED: PASS" in out["proof_summary"]
    assert out["patch_diff"] and out["test_code"]
    assert out["corpus_ref"] is None        # capture disabled in tests


def test_judge_pasted_proposal_fails(repo, monkeypatch):
    code, out = run_main({"repo": str(repo), "proposal": VACUOUS_PROPOSAL},
                         monkeypatch)
    assert code == 1
    assert out["ok"] is False
    assert out["failed_gate"]
    assert out["proof_summary"]


def test_judge_symptom_path_with_generator(repo, monkeypatch):
    """No 'proposal'? The judge generates via the env-configured generator
    (stubbed here) and can retry with the gate proof as feedback."""
    calls = []

    def stub_complete(config, prompt, key=None):
        calls.append(prompt)
        return VACUOUS_PROPOSAL if len(calls) == 1 else GOOD_PROPOSAL

    monkeypatch.setattr(controller, "complete", stub_complete)
    code, out = run_main(
        {"repo": str(repo), "symptom": "add() subtracts",
         "suspects": ["calc.py"]},
        monkeypatch, max_attempts=3)
    assert code == 0
    assert out["ok"] is True
    assert out["attempts"] == 2
    assert "PREVIOUS ATTEMPT REJECTED" in calls[1]


def test_judge_requires_payload(monkeypatch):
    code, out = run_main({"repo": "."}, monkeypatch)
    assert code == 2
    assert "need 'proposal' or 'symptom'" in out["error"]


def test_judge_bad_json(monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("{not json"))
    out = io.StringIO()
    monkeypatch.setattr("sys.stdout", out)
    code = cli.main([])
    monkeypatch.setattr("sys.stdout", io.StringIO())
    assert code == 2
    assert json.loads(out.getvalue())["ok"] is False


@pytest.mark.parametrize("bad", [{"timeout_s": "not-a-number"}])
def test_judge_bad_numbers(repo, monkeypatch, bad):
    payload = {"repo": str(repo), "proposal": GOOD_PROPOSAL, **bad}
    code, out = run_main(payload, monkeypatch)
    assert code == 2
    assert not out["ok"] and out["error"]
