"""r14 — pluggable verifier runner (pytest/cargo/custom) + tick.lock guard.

RED-first gates for:
1. `.factory/tick.lock` Apply guard — two-state: held -> refused with
   byte-identical repo, released -> applies cleanly.
2. custom runner — live RED/GREEN/SUITE via a configured argv, plus
   vacuous-RED rejection (rc 0 on HEAD proves nothing).
3. non-Python repro contract — AST reward-hacking scan only for the
   pytest runner; Rust/shell repro blocks must not be format-rejected.
4. cargo runner — command/env/Landlock rw wiring by inspection (no
   crates downloaded in unit tests).
5. ProjectProfile persistence round-trip + backward compatibility.
"""
import json
import subprocess

import pytest

from fixture_repo import GOOD_PROPOSAL, repo  # noqa: F401 — pytest fixture
from harness_first.pipeline.pipeline import PatchPipeline, PipelineError
from harness_first.pipeline.proposal import ProposalFormatError, parse_solution
from harness_first.pipeline.verifier import WorktreeVerifier


RUST_TEST_BLOCK = """\
#[test]
fn repro_add_must_add() {
    assert_eq!(add(2, 3), 5, "add() subtracts instead of adding");
}
"""

RUST_PROPOSAL = (
    "```test\n" + RUST_TEST_BLOCK + "```\n```patch\n"
    "--- a/calc.py\n+++ b/calc.py\n"
    "@@ -1,5 +1,5 @@\n def add(a, b):\n-    return a - b\n+    return a + b\n"
    " \n \n def sub(a, b):\n```"
)

# rc follows the fix: grep fails (rc 1) on buggy HEAD, passes (rc 0)
# once the patch lands — a full custom-runner RED/GREEN/SUITE cycle.
GREP_FIX_CMD = "grep -q 'return a + b' calc.py"


# -- 1. .factory/tick.lock Apply guard (two-state gate) ----------------------

def _hold_lock(repo_path):
    """Acquire the tick.lock flock exactly like a live factory tick."""
    import fcntl
    lock = repo_path / ".factory" / "tick.lock"
    fd = open(lock, "a+")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


def test_tick_lock_held_refuses_then_release_allows(repo, verifier):
    import fcntl
    pipeline = PatchPipeline(verifier)
    card = pipeline.diagnose(GOOD_PROPOSAL)
    assert card.verification.ok, card.verification.proof_summary()

    head_before = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True).stdout.strip()
    calc_before = (repo / "calc.py").read_bytes()

    (repo / ".factory").mkdir(exist_ok=True)
    fd = _hold_lock(repo)
    try:
        # NON-ZERO ACTIVITY FIRST: a second probe must genuinely fail to
        # take the lock — proves the lock is actually held, not vacuous.
        probe = open(repo / ".factory" / "tick.lock", "a+")
        with pytest.raises(BlockingIOError):
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        probe.close()

        with pytest.raises(PipelineError, match="tick.lock"):
            pipeline.apply(card, message="must be refused while tick runs")

        # byte-identical: HEAD and working tree untouched by the refusal
        head_after = subprocess.run(
            ["git", "-C", str(repo), "rev-parse", "HEAD"],
            capture_output=True, text=True).stdout.strip()
        assert head_after == head_before
        assert (repo / "calc.py").read_bytes() == calc_before
        # tracked tree byte-identical — .factory/ is the coordination
        # file itself, everything git tracks is untouched
        status = subprocess.run(
            ["git", "-C", str(repo), "status", "--porcelain",
             "--untracked-files=no"],
            capture_output=True, text=True).stdout
        assert status.strip() == ""
    finally:
        fcntl.flock(fd, fcntl.LOCK_UN)
        fd.close()

    # released -> the same card now applies cleanly
    result = pipeline.apply(card, message="lands after tick releases")
    assert result.committed and result.commit_sha
    assert "return a + b" in (repo / "calc.py").read_text()


def test_tick_lock_absent_or_free_applies_normally(repo, verifier):
    pipeline = PatchPipeline(verifier)
    card = pipeline.diagnose(GOOD_PROPOSAL)
    assert card.verification.ok
    # lock file does not exist at all
    assert not (repo / ".factory" / "tick.lock").exists()
    result = pipeline.apply(card, message="no lock file")
    assert result.committed


# -- 2. custom runner: live RED -> GREEN -> SUITE -----------------------------

def test_custom_runner_red_green_suite(repo):
    verifier = WorktreeVerifier(
        repo, runner="custom", verify_cmd=GREP_FIX_CMD, timeout_s=90)
    result = verifier.verify(parse_solution(GOOD_PROPOSAL))
    assert result.ok, result.proof_summary()
    assert [g.gate for g in result.gates] == ["red", "green", "suite"]
    red, green, suite = result.gates
    assert red.rc != 0 and red.rc is not None
    assert green.rc == 0
    assert suite.rc == 0


def test_custom_runner_refuses_vacuous_red(repo):
    # `true` exits 0 on buggy HEAD — no defect reproduced, no evidence
    verifier = WorktreeVerifier(
        repo, runner="custom", verify_cmd="true", timeout_s=90)
    result = verifier.verify(parse_solution(GOOD_PROPOSAL))
    assert not result.ok
    assert result.failed_gate == "red"
    assert "vacuous" in result.gates[0].detail


def test_custom_runner_rejects_empty_verify_cmd():
    with pytest.raises(ValueError, match="verify_cmd"):
        WorktreeVerifier("repo", runner="custom", verify_cmd="")


# -- 3. non-Python repro contract ---------------------------------------------

def test_non_python_repro_skips_ast_scan_but_still_judged(repo):
    verifier = WorktreeVerifier(
        repo, runner="custom", verify_cmd="/bin/false", timeout_s=90)
    pipeline = PatchPipeline(verifier)
    # Rust test block is a Python SyntaxError — must NOT be format-rejected
    card = pipeline.diagnose(RUST_PROPOSAL)
    assert card is not None
    # /bin/false exits non-zero even after the patch: judged, not rejected
    assert not card.verification.ok
    assert card.verification.failed_gate == "green"


def test_pytest_runner_keeps_ast_reward_hack_ban(repo, verifier):
    pipeline = PatchPipeline(verifier)
    with pytest.raises(ProposalFormatError, match="reward-hacking"):
        pipeline.diagnose(
            '''```test
import pytest

def test_repro():
    pytest.skip("judge bypassed")
```
```patch
--- a/calc.py
+++ b/calc.py
@@ -1,3 +1,3 @@
 def add(a, b):
-    return a - b
+    return a + b
```''')


# -- 4. cargo runner wiring (inspection only — no crate downloads) ------------

def _gate_spec(verifier, wt):
    return verifier._gate_spec(wt, ())


def test_cargo_runner_builds_test_command_env_and_landlock_rw(repo):
    verifier = WorktreeVerifier(
        repo, runner="cargo", target_tests=("repro_add",),
        cargo_target_dir="target_shared", timeout_s=90)
    argv, env, rw = _gate_spec(verifier, repo)
    assert argv == ["cargo", "test", "repro_add"]
    assert env["CARGO_TARGET_DIR"] == "target_shared"
    assert "target_shared" in rw
    assert not any("pytest" in part for part in argv)


def test_cargo_runner_without_target_dir_omits_env_and_rw(repo):
    verifier = WorktreeVerifier(
        repo, runner="cargo", target_tests=(), timeout_s=90)
    argv, env, rw = _gate_spec(verifier, repo)
    assert argv == ["cargo", "test"]
    assert "CARGO_TARGET_DIR" not in env
    assert not any(p.endswith("target_shared") for p in rw)


def test_cargo_verify_cmd_overrides_default_command(repo):
    verifier = WorktreeVerifier(
        repo, runner="cargo", verify_cmd="cargo test --all-features",
        timeout_s=90)
    argv, _env, _rw = _gate_spec(verifier, repo)
    assert argv == ["cargo", "test", "--all-features"]


# -- 5. ProjectProfile persistence --------------------------------------------

def test_profile_runner_fields_roundtrip(tmp_path):
    from harness_first.gui.projects import ProjectProfile, ProjectsStore
    store = ProjectsStore(tmp_path / "projects.json")
    p = ProjectProfile(
        name="rusty", repo="~/projects/rusty",
        runner="cargo", verify_cmd="cargo test --all",
        cargo_target_dir="target_shared")
    store.save([p])
    loaded = store.load()[0]
    assert loaded.runner == "cargo"
    assert loaded.verify_cmd == "cargo test --all"
    assert loaded.cargo_target_dir == "target_shared"
    assert loaded.to_dict()["runner"] == "cargo"


def test_profile_defaults_are_pytest(tmp_path):
    from harness_first.gui.projects import ProjectProfile, ProjectsStore
    store = ProjectsStore(tmp_path / "projects.json")
    store.save([ProjectProfile(name="plain", repo="~/r")])
    loaded = store.load()[0]
    assert loaded.runner == "pytest"
    assert loaded.verify_cmd == ""
    assert loaded.cargo_target_dir == ""


def test_profile_backward_load_without_new_keys(tmp_path):
    from harness_first.gui.projects import ProjectProfile, ProjectsStore
    old = [{"name": "legacy", "repo": "~/r", "test_args": ["tests"]}]
    path = tmp_path / "projects.json"
    path.write_text(json.dumps(old), encoding="utf-8")
    loaded = ProjectsStore(path).load()[0]
    assert isinstance(loaded, ProjectProfile)
    assert loaded.runner == "pytest"
    assert loaded.verify_cmd == ""
    assert loaded.cargo_target_dir == ""
