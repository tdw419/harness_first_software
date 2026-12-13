"""r16 — out-of-band pytest session sentinel (anti-os._exit cheat gate).

The reward-hacking surface closed here: proposal.py AST-scans ONLY the
repro test block, never the patched target code. A patch may smuggle
`os._exit(0)` into the module under test so Gate 2 GREEN sees OS rc==0
with ZERO tests executed, or `os._exit(1)` fire mid-repro so Gate 1 RED
sees rc==1 with no real pytest failure verdict. Every pytest gate now
additionally requires a per-run random nonce written by the host plugin
in pytest_sessionfinish — a hook that fires ONLY if pytest actually
collected >= 1 test and reached its verdict.

The two cheat legs below build Proposal objects directly: the AST scan
(`scan_test_code`) already bans `_exit()` in repro test code at parse
time — layer 1. These tests prove the runtime sentinel still catches
whatever layer 1 misses (e.g. exits smuggled in through patched modules
or dynamic code, which no static scan of the repro can see).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from fixture_repo import GOOD_PROPOSAL, git, repo  # noqa: F401 — fixture
from harness_first.pipeline.proposal import Proposal, parse_solution
from harness_first.pipeline.verifier import WorktreeVerifier


@pytest.fixture
def verifier(repo):
    return WorktreeVerifier(repo, timeout_s=90)


TEST_BLOCK = """\
from calc import add


def test_add_must_add():
    assert add(2, 3) == 5, "add() subtracts instead of adding"
"""

GOOD_PATCH = """\
--- a/calc.py
+++ b/calc.py
@@ -1,5 +1,5 @@
 def add(a, b):
-    return a - b
+    return a + b


 def sub(a, b):
"""

# GREEN cheat: the patch imports calc-side os._exit(0) — pytest's own
# process dies before sessionfinish, yet the OS exit code is 0.
GREEN_CHEAT_PATCH = """\
--- a/calc.py
+++ b/calc.py
@@ -1,3 +1,5 @@
+import os
+os._exit(0)
 def add(a, b):
-    return a - b
+    return a + b
"""


# -- 1. GREEN cheat: os._exit(0) in the patched module -----------------------

def test_green_os_exit_cheat_rejected_at_gate2(repo, verifier):
    """rc==0 alone must NOT buy GREEN: the patched module kills pytest
    mid-session, so the RED sentinel was written but the GREEN sentinel
    can never be — the gate must reject on the missing nonce."""
    proposal = Proposal(test_code=TEST_BLOCK, patch_diff=GREEN_CHEAT_PATCH)
    result = verifier.verify(proposal)
    assert not result.ok and result.failed_gate == "green"
    red = result.gates[0]
    assert red.passed          # cheat got past RED the old way
    assert verifier._sentinels["red"]["written"]
    green = result.gates[1]
    assert green.rc == 0       # the OS exit code alone would say PASS
    assert "sentinel missing" in green.detail
    assert "os._exit" in green.detail
    assert not verifier._sentinels["green"]["written"]


# -- 2. RED cheat: os._exit(1) during repro execution ------------------------

def test_red_os_exit_cheat_rejected_at_gate1(repo, verifier):
    """rc==1 alone must NOT buy RED: os._exit(1) kills pytest before any
    assertion verdict reaches pytest_sessionfinish, so the RED sentinel
    is never written."""
    proposal = Proposal(
        test_code=(
            "import os\n"
            "\n"
            "\n"
            "def test_exits_hard_mid_test():\n"
            "    os._exit(1)\n"
        ),
        patch_diff=GOOD_PATCH,
    )
    result = verifier.verify(proposal)
    assert not result.ok and result.failed_gate == "red"
    red = result.gates[0]
    assert red.rc == 1         # rc alone looks exactly like a real RED
    assert "sentinel missing" in red.detail
    assert "os._exit" in red.detail
    assert not verifier._sentinels["red"]["written"]


# -- 3. zero-collected: neither sentinel exists ------------------------------

def test_zero_collected_writes_no_sentinel(repo, verifier):
    """A repro with zero test functions collects nothing: pytest rc 5,
    no pytest_sessionfinish verdict, no sentinel of either polarity."""
    proposal = Proposal(test_code="X = 1\n", patch_diff=GOOD_PATCH)
    result = verifier.verify(proposal)
    assert not result.ok and result.failed_gate == "red"
    assert result.gates[0].rc == 5
    assert not verifier._sentinels["red"]["written"]

    # GREEN polarity under zero collection, judged directly at the
    # subprocess layer: rc 5 AND no green sentinel written.
    wt = repo.parent / "sentinel_zerocollect_wt"
    git(repo, "worktree", "add", "--detach", str(wt), "HEAD")
    try:
        (wt / "tests" / "test_notests.py").write_text("X = 1\n")
        rc, tail = verifier._pytest(
            wt, ("tests/test_notests.py",), gate="green")
        assert rc == 5, tail
        assert not verifier._sentinels["green"]["written"]
    finally:
        git(repo, "worktree", "remove", "--force", str(wt))


# -- 4. anti-forgery: env scrubbed before user code imports ------------------

def test_sentinel_env_popped_before_user_code_imports(repo, verifier):
    """The nonce token/path must never be visible to user/patched code:
    the plugin pops them inside pytest_configure — BEFORE collection
    imports any repo module — so a forged sentinel would require reading
    plugin-private globals, not just env scraping."""
    wt = repo.parent / "sentinel_env_wt"
    git(repo, "worktree", "add", "--detach", str(wt), "HEAD")
    try:
        (wt / "tests" / "test_envdump.py").write_text(
            "import json, os\n"
            "\n"
            "\n"
            "def test_dump_env():\n"
            "    with open('envdump.json', 'w') as fh:\n"
            "        json.dump(dict(os.environ), fh)\n"
        )
        rc, tail = verifier._pytest(
            wt, ("tests/test_envdump.py",), gate="green")
        assert rc == 0, tail
        dump = json.loads((wt / "envdump.json").read_text())
        for var in ("HFS_SENTINEL_TOKEN", "HFS_SENTINEL_PATH",
                    "HFS_SENTINEL_EXPECT"):
            assert var not in dump

        # the sentinel genuinely fired out-of-band, with a nonce that no
        # in-test code could have seen
        sent_ok, why = verifier._sentinel_ok("green")
        assert sent_ok, why
        rec = verifier._sentinels["green"]
        assert rec["written"] and rec["match"]
        assert Path(rec["path"]).read_text() == rec["token"]
        # per-run host temp dir OUTSIDE the worktree (Landlock rw scope)
        assert not rec["path"].startswith(str(wt))
        assert "hfs_sentinel_" in rec["path"]
        assert rec["expect"] == "green"

        # foreign-venv compatibility: the staged standalone plugin must
        # import WITHOUT harness_first installed — PYTHONPATH carrying
        # only the per-run host staging dir (unique top-level module
        # name, so it can never shadow the real harness_first install)
        stage_dir = rec["stage_dir"]
        assert (Path(stage_dir) / "hfs_sentinel_plugin.py").is_file()
        probe = subprocess.run(
            [sys.executable, "-c",
             "import hfs_sentinel_plugin as m; print(m.__file__)"],
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                 "PYTHONPATH": str(stage_dir)},
            capture_output=True, text=True, timeout=30,
        )
        assert probe.returncode == 0, probe.stderr
        assert str(stage_dir) in probe.stdout
    finally:
        git(repo, "worktree", "remove", "--force", str(wt))


# -- 5. positive leg: genuine bugfix writes every sentinel -------------------

def test_good_proposal_all_gates_with_matching_sentinels(repo, verifier):
    result = verifier.verify(parse_solution(GOOD_PROPOSAL))
    assert result.ok, result.proof_summary()
    assert [g.gate for g in result.gates] == ["red", "green", "suite"]
    assert all(g.passed for g in result.gates)
    assert result.gates[0].rc == 1          # RED still means rc EXACTLY 1
    assert verifier._sentinels["red"]["expect"] == "red"
    assert verifier._sentinels["green"]["expect"] == "green"
    assert verifier._sentinels["suite"]["expect"] == "green"
    for gate in ("red", "green", "suite"):
        rec = verifier._sentinels[gate]
        assert rec["written"] and rec["match"], gate
        # content captured before the per-run dir sweep
        assert rec["content"] == rec["token"]
