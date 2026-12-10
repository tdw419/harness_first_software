import subprocess

import pytest

from fixture_repo import (
    GOOD_PROPOSAL,
    MODEL_STYLE_PROPOSAL,
    NO_TESTS_PROPOSAL,
    REGRESSION_PATCH_PROPOSAL,
    VACUOUS_PROPOSAL,
    git,
    repo,  # noqa: F401 — pytest fixture
)
from harness_first.pipeline.proposal import parse_solution
from harness_first.pipeline.verifier import WorktreeVerifier


@pytest.fixture
def verifier(repo):
    return WorktreeVerifier(repo, timeout_s=90)


def test_good_proposal_passes_all_three_gates(repo, verifier):
    result = verifier.verify(parse_solution(GOOD_PROPOSAL))
    assert result.ok, result.proof_summary()
    assert [g.gate for g in result.gates] == ["red", "green", "suite"]
    assert all(g.passed for g in result.gates)
    assert result.gates[0].rc == 1          # RED means rc EXACTLY 1
    # honest confinement label: a known level name (landlock carries a
    # live-probed caps suffix on this host)
    assert result.net_isolation.split(" (")[0] in (
        "landlock_fs_tcp", "bwrap", "unshare_net", "plain")


def test_model_style_unprefixed_diff_passes_all_three_gates(repo, verifier):
    """qwen2.5-coder emits `--- calc.py` without a/ b/ prefixes; after
    parse-time normalization the patch must apply and all gates pass."""
    result = verifier.verify(parse_solution(MODEL_STYLE_PROPOSAL))
    assert result.ok, result.proof_summary()
    green = [g for g in result.gates if g.gate == "green"][0]
    assert green.rc == 0
    assert all(g.passed for g in result.gates)


def test_model_dropped_context_line_still_applies(repo, verifier):
    """Verbatim live qwen output: dropped a blank context line — no git
    apply variant can take it; the patch(1) fuzz rung must."""
    from conftest import MODEL_MISSING_CONTEXT_PROPOSAL
    result = verifier.verify(parse_solution(MODEL_MISSING_CONTEXT_PROPOSAL))
    assert result.ok, result.proof_summary()
    green = [g for g in result.gates if g.gate == "green"][0]
    assert green.rc == 0
    # teardown: no worktree residue
    out = subprocess.run(["git", "-C", str(repo), "worktree", "list"],
                         capture_output=True, text=True)
    assert len(out.stdout.strip().splitlines()) == 1
    # repo untouched by verification
    assert "return a - b" in (repo / "calc.py").read_text()


def test_vacuous_always_pass_repro_rejected_at_red(repo, verifier):
    result = verifier.verify(parse_solution(VACUOUS_PROPOSAL))
    assert not result.ok and result.failed_gate == "red"
    red = result.gates[0]
    assert red.rc == 0
    assert "vacuous" in red.detail


def test_zero_test_evidence_rejected_at_red(repo, verifier):
    """pytest rc 5 (nothing collected) is NO EVIDENCE, not RED."""
    result = verifier.verify(parse_solution(NO_TESTS_PROPOSAL))
    assert not result.ok and result.failed_gate == "red"
    assert result.gates[0].rc == 5
    assert "NO EVIDENCE" in result.gates[0].detail


def test_regression_introducing_patch_rejected_at_suite(repo, verifier):
    result = verifier.verify(parse_solution(REGRESSION_PATCH_PROPOSAL))
    assert not result.ok and result.failed_gate == "suite"
    assert result.gates[2].rc == 1


def test_unapplyable_patch_rejected_at_green(repo, verifier):
    broken = GOOD_PROPOSAL.replace("-    return a - b", "-    return WRONG")
    result = verifier.verify(parse_solution(broken))
    assert not result.ok and result.failed_gate == "green"


def test_stale_worktree_swept_before_run(repo, verifier):
    """A prior SIGKILL leaves .git/worktrees residue; the pre-run prune
    must clear it or a fresh run inherits the crash's mess."""
    import shutil
    stale = repo.parent / "stale_wt"
    git(repo, "worktree", "add", "--detach", str(stale), "HEAD")
    shutil.rmtree(stale)  # crash simulation: dir gone, record remains
    result = verifier.verify(parse_solution(GOOD_PROPOSAL))
    assert result.ok, result.proof_summary()
    out = subprocess.run(["git", "-C", str(repo), "worktree", "list"],
                         capture_output=True, text=True)
    assert len(out.stdout.strip().splitlines()) == 1


def test_pytest_env_is_allowlisted(repo, verifier):
    """The judge subprocess must NOT inherit host secrets (x32: denylist
    scrubbing silently inherits whatever you forgot to list)."""
    import os
    wt = repo.parent / "envprobe_wt"
    git(repo, "worktree", "add", "--detach", str(wt), "HEAD")
    (wt / "tests" / "test_envprobe.py").write_text(
        "import json, os\n"
        "def test_write_env():\n"
        "    with open('envdump.json', 'w') as f:\n"
        "        json.dump(dict(os.environ), f)\n"
    )
    os.environ["HFS_SECRET_SHOULD_NOT_INHERIT"] = "super-secret-value"
    try:
        rc, tail = verifier._pytest(wt, ("tests/test_envprobe.py",))
        assert rc == 0, tail
        dump = (wt / "envdump.json").read_text()
        assert "HFS_SECRET_SHOULD_NOT_INHERIT" not in dump
        assert "super-secret-value" not in dump
        assert "PATH" in dump  # allowlist still functional
    finally:
        git(repo, "worktree", "remove", "--force", str(wt))
