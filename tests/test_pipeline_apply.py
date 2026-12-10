import subprocess

import pytest

from fixture_repo import GOOD_PROPOSAL, REGRESSION_PATCH_PROPOSAL, repo  # noqa: F401
from harness_first.pipeline.pipeline import (
    DiffCard,
    PatchPipeline,
    PipelineError,
    Scope,
)
from harness_first.pipeline.proposal import ProposalFormatError, parse_solution
from harness_first.pipeline.verifier import VerificationResult


@pytest.fixture
def verifier(repo):
    from harness_first.pipeline.verifier import WorktreeVerifier
    return WorktreeVerifier(repo, timeout_s=90)


def test_diagnose_produces_card_and_gate_refuses_failure(repo, verifier):
    pipeline = PatchPipeline(verifier)
    card = pipeline.diagnose(REGRESSION_PATCH_PROPOSAL)
    assert not card.verification.ok
    assert card.scope is Scope.CORE
    with pytest.raises(PipelineError, match="failed at gate"):
        pipeline.apply(card, message="should be refused")
    # nothing landed
    assert "return a - b" in (repo / "calc.py").read_text()


def test_skip_trick_never_reaches_the_verifier(repo, verifier):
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
 
 
 def sub(a, b):
```'''
        )


def test_core_apply_lands_atomic_commit(repo, verifier):
    pipeline = PatchPipeline(verifier)
    card = pipeline.diagnose(GOOD_PROPOSAL)
    assert card.verification.ok, card.verification.proof_summary()

    result = pipeline.apply(card, message="fix add to actually add")
    assert result.committed and result.scope is Scope.CORE
    assert result.commit_sha

    # file changed on HEAD
    assert "return a + b" in (repo / "calc.py").read_text()
    log = subprocess.run(["git", "-C", str(repo), "log", "--oneline"],
                         capture_output=True, text=True).stdout
    assert "fix(ai-apply): fix add to actually add" in log.splitlines()[0]
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                            capture_output=True, text=True).stdout
    assert status.strip() == ""


def test_discard_leaves_repo_untouched(repo, verifier):
    pipeline = PatchPipeline(verifier)
    card = pipeline.diagnose(GOOD_PROPOSAL)
    assert card.verification.ok
    pipeline.discard(card)
    assert "return a - b" in (repo / "calc.py").read_text()
    status = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                            capture_output=True, text=True).stdout
    assert status.strip() == ""


def _manual_card(pipeline, diff):
    proposal = parse_solution(diff)
    return DiffCard(
        proposal=proposal,
        verification=VerificationResult(ok=True, net_isolation="plain"),
        scope=pipeline._classify(proposal),
        files_changed=PatchPipeline._files_in_diff(proposal.patch_diff),
    )


def test_plugin_scope_routes_to_hot_load_path(repo, verifier):
    plugins = repo / "plugins"
    plugins.mkdir()
    pipeline = PatchPipeline(verifier, plugins_dir=plugins)
    card = _manual_card(pipeline, '''```test
def test_repro():
    assert True
```
```patch
diff --git a/plugins/hello.py b/plugins/hello.py
new file mode 100644
--- /dev/null
+++ b/plugins/hello.py
@@ -0,0 +1,2 @@
+GREETING = "hello"
+VERSION = 1
```''')
    assert card.scope is Scope.PLUGIN

    result = pipeline.apply(card)
    assert result.scope is Scope.PLUGIN and not result.committed
    assert (plugins / "hello.py").read_text().strip() == 'GREETING = "hello"\nVERSION = 1'


def test_plugin_path_escape_refused(repo, verifier):
    plugins = repo / "plugins"
    plugins.mkdir()
    pipeline = PatchPipeline(verifier, plugins_dir=plugins)
    card = DiffCard(
        proposal=parse_solution('''```test
def test_repro():
    assert True
```
```patch
diff --git a/../evil.py b/../evil.py
new file mode 100644
--- /dev/null
+++ b/../evil.py
@@ -0,0 +1,1 @@
+pwned = True
```'''),
        verification=VerificationResult(ok=True, net_isolation="plain"),
        scope=Scope.PLUGIN, files_changed=["../evil.py"],
    )
    with pytest.raises(PipelineError, match="escapes plugins dir"):
        pipeline.apply(card)


def test_plugin_sr_new_file_lands(repo, verifier):
    plugins = repo / "plugins"
    plugins.mkdir()
    pipeline = PatchPipeline(verifier, plugins_dir=plugins)
    card = _manual_card(pipeline, '''```test
def test_repro():
    assert True
```
```patch
FILE: plugins/sr_new.py
x = 1
VERSION = "sr"
```''')
    assert card.scope is Scope.PLUGIN
    result = pipeline.apply(card)
    assert result.scope is Scope.PLUGIN and not result.committed
    assert "VERSION" in (plugins / "sr_new.py").read_text()


def test_plugin_sr_edit_of_existing_file_lands(repo, verifier):
    plugins = repo / "plugins"
    plugins.mkdir()
    (plugins / "live.py").write_text("MODE = \"old\"\n")
    pipeline = PatchPipeline(verifier, plugins_dir=plugins)
    from test_patch_sr import _sr
    card = _manual_card(pipeline, '''```test
def test_repro():
    assert True
```
```patch
''' + _sr("plugins/live.py", 'MODE = "old"', 'MODE = "new"') + "```")
    result = pipeline.apply(card)
    assert result.scope is Scope.PLUGIN
    assert (plugins / "live.py").read_text() == 'MODE = "new"\n'


def test_plugin_sr_path_escape_refused_even_outside_plugins(repo, verifier):
    plugins = repo / "plugins"
    plugins.mkdir()
    (repo / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    pipeline = PatchPipeline(verifier, plugins_dir=plugins)
    from test_patch_sr import _sr
    # an SR edit targeting a CORE file — classification would say PLUGIN
    # only via smuggled files_changed; the escape check must refuse it
    card = DiffCard(
        proposal=parse_solution('''```test
def test_repro():
    assert True
```
```patch
''' + _sr("calc.py", "return a - b", "return a + b") + "```"),
        verification=VerificationResult(ok=True, net_isolation="plain"),
        scope=Scope.PLUGIN, files_changed=["calc.py"],
    )
    with pytest.raises(PipelineError, match="escapes plugins dir"):
        pipeline.apply(card)
    assert "return a - b" in (repo / "calc.py").read_text()
