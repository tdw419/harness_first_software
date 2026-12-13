"""Project profiles: 0600 store, verifier knob plumbing, env plumbing.

These encode the four GUI-project blockers: repo .venv python,
worktree-over-editable PYTHONPATH shadow, per-profile DISPLAY pass-in,
and profile suite targets actually reaching Gate 3.
"""
import json
import os
import stat
from pathlib import Path

import pytest

from harness_first.gui.projects import ProjectProfile, ProjectsStore
from harness_first.gui import controller
from harness_first.common.isolation import probe
from harness_first.pipeline.verifier import WorktreeVerifier
from harness_first.pipeline.proposal import parse_solution

from conftest import GOOD_PROPOSAL


# -- store ---------------------------------------------------------------------

def test_store_round_trip_and_0600(tmp_path):
    path = tmp_path / "projects.json"
    store = ProjectsStore(path)
    profiles = [
        ProjectProfile(name="xTunes", repo="~/projects/itunes_for_linux",
                       suspects=["src/itunes_for_linux/library.py"],
                       test_args=["tests"], pass_display=True,
                       launch_cmd="uv run xtunes", timeout_s=480.0),
        ProjectProfile(name="Other", repo="/tmp/other"),
    ]
    store.save(profiles)
    loaded = ProjectsStore(path).load()
    assert [p.name for p in loaded] == ["xTunes", "Other"]
    xt = loaded[0]
    assert xt.suspects == ["src/itunes_for_linux/library.py"]
    assert xt.pass_display is True
    assert xt.test_args == ["tests"]
    assert xt.launch_cmd == "uv run xtunes"
    assert xt.timeout_s == 480.0
    assert xt.connection == ""
    profiles[1].connection = "Hermes CLI"
    store.save(profiles)
    other2 = ProjectsStore(path).load()[1]
    assert other2.connection == "Hermes CLI"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_store_missing_or_bad_file_loads_empty(tmp_path):
    assert ProjectsStore(tmp_path / "nope.json").load() == []
    bad = tmp_path / "bad.json"
    bad.write_text("[{not json")
    assert ProjectsStore(bad).load() == []


def test_store_drops_invalid_entries(tmp_path):
    path = tmp_path / "projects.json"
    path.write_text(json.dumps([
        {"name": "ok", "repo": "/tmp/x"},
        {"name": "", "repo": "/tmp/y"},          # no name
        {"repo": "/tmp/z"},                       # no repo
        "garbage",
    ]))
    loaded = ProjectsStore(path).load()
    assert [p.name for p in loaded] == ["ok"]


def test_profile_test_args_default_to_tests():
    p = ProjectProfile.from_dict({"name": "n", "repo": "/r"})
    assert p.test_args == ["tests"]


# -- verifier: python autodetect + env plumbing ---------------------------------

def test_verifier_autodetects_repo_venv_python(tmp_path):
    repo = tmp_path / "repo"
    (repo / ".venv" / "bin").mkdir(parents=True)
    (repo / ".venv" / "bin" / "python").write_text("#!/bin/sh\n")
    v = WorktreeVerifier(repo)
    assert v.python == str(repo / ".venv" / "bin" / "python")
    v2 = WorktreeVerifier(tmp_path / "no-venv-repo")   # plain dir, no .git ops
    assert v2.python  # falls back to sys.executable (no crash)


def test_verifier_pytest_env_shadows_worktree_and_display(tmp_path,
                                                          monkeypatch):
    """_pytest must prepend wt/src + wt to PYTHONPATH (editable installs
    point at the REAL repo — GREEN would otherwise test unpatched code),
    and forward DISPLAY/XAUTHORITY only when pass_display is set."""
    repo = tmp_path / "repo"
    repo.mkdir()
    captured = {}

    def fake_run(*args, **kwargs):
        if "env" in kwargs:
            captured["env"] = kwargs["env"]
        class P:
            returncode = 0
            stdout = ""
            stderr = ""
        return P()

    monkeypatch.setattr("harness_first.pipeline.verifier.subprocess.run",
                        fake_run)
    monkeypatch.setattr("harness_first.pipeline.verifier.probe",
                        lambda allow_net: probe(allow_net=False))
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setenv("XAUTHORITY", "/tmp/xauth")

    wt = tmp_path / "wt"
    wt.mkdir()
    v = WorktreeVerifier(repo, python="/x/python", pass_display=True)
    v._pytest(wt, ("tests",))
    env = captured["env"]
    assert env["PYTHONPATH"].split(os.pathsep)[:2] == \
        [str(wt / "src"), str(wt)]
    assert env["DISPLAY"] == ":99"
    assert env["XAUTHORITY"] == "/tmp/xauth"

    v2 = WorktreeVerifier(repo, python="/x/python")   # default: no display
    v2._pytest(wt, ("tests",))
    assert "DISPLAY" not in captured["env"]
    assert "XAUTHORITY" not in captured["env"]


def test_gate3_suite_uses_target_tests(repo, monkeypatch):
    """A profile's suite targets must reach Gate 3 — not be silently
    replaced by ('tests',)."""
    seen_targets = []
    orig_pytest = WorktreeVerifier._pytest

    def spy(self, wt, targets, gate=None):
        seen_targets.append(tuple(targets))
        if len(seen_targets) == 3:      # Gate 3
            return 0, "suite clean (stubbed)"
        return orig_pytest(self, wt, targets, gate=gate)

    monkeypatch.setattr(WorktreeVerifier, "_pytest", spy)
    v = WorktreeVerifier(repo, target_tests=("tests/test_calc.py",))
    result = v.verify(parse_solution(GOOD_PROPOSAL))
    assert seen_targets[2] == ("tests/test_calc.py",)


# -- controller: profile knobs thread through to the verifier -------------------

def test_controller_threads_profile_knobs(repo, monkeypatch):
    captured = {}

    class FakeVerifier:
        def __init__(self, repo_path, timeout_s, **kwargs):
            captured.update(kwargs)
            captured["repo"] = repo_path
        # verify() would run real gates; stub at the pipeline level instead

    from harness_first.pipeline.pipeline import PatchPipeline
    class FakePipeline:
        def __init__(self, verifier):
            self.verifier = verifier
        def diagnose(self, text):
            from harness_first.pipeline.pipeline import DiffCard
            raise RuntimeError("stop before gates")   # we only need kwargs

    monkeypatch.setattr(controller, "WorktreeVerifier", FakeVerifier)
    monkeypatch.setattr(controller, "PatchPipeline", FakePipeline)
    outcome = controller.diagnose_from_proposal(
        repo, GOOD_PROPOSAL, test_args=("tests/parity",),
        python="/custom/python", pass_display=True)
    assert "stop before gates" in (outcome.error or "")
    assert captured["target_tests"] == ("tests/parity",)
    assert captured["python"] == "/custom/python"
    assert captured["pass_display"] is True


def test_controller_warns_on_missing_suspects(repo):
    msgs = []
    outcome = controller.diagnose_from_proposal(repo, GOOD_PROPOSAL)
    assert outcome.card is not None   # sanity: default path judges fine

    def stub(config, prompt, key=None):
        msgs.append(prompt)
        return GOOD_PROPOSAL

    outcome = controller.diagnose_from_symptom(
        repo, "bug", suspect_modules=["nope/missing.py"],
        llm_config=controller.LLMConfig(url="http://x/v1", model="m",
                                        key_present=False),
        complete_fn=stub,
        progress=lambda m: msgs.append(m))
    assert any("not found in repo" in m and "nope/missing.py" in m
               for m in msgs)
