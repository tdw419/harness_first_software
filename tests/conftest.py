import subprocess

import pytest
import tkinter as tk

from harness_first.pipeline.verifier import WorktreeVerifier

CALC_BUGGY = "def add(a, b):\n    return a - b\n\n\ndef sub(a, b):\n    return a - b\n"

TEST_FILE = """\
from calc import add, sub


def test_add():
    assert add(2, 3) == 5


def test_sub():
    assert sub(5, 3) == 2
"""

GOOD_PROPOSAL = '''```test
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
```'''

REGRESSION_PATCH_PROPOSAL = '''```test
from calc import add


def test_add_must_add():
    assert add(2, 3) == 5, "add() subtracts instead of adding"
```
```patch
--- a/calc.py
+++ b/calc.py
@@ -1,6 +1,6 @@
 def add(a, b):
-    return a - b
+    return a + b
 
 
 def sub(a, b):
-    return a - b
+    return a + b
```'''


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args],
                   check=True, capture_output=True, text=True)


# What qwen2.5-coder actually emits (observed live): dropped blank
# context line — unfixable by --recount, needs patch --fuzz.
MODEL_MISSING_CONTEXT_PROPOSAL = '''```test
from calc import add


def test_add_must_add():
    assert add(2, 3) == 5, "add() subtracts instead of adding"
```
```patch
--- calc.py
+++ calc.py
@@ -1,4 +1,4 @@
 def add(a, b):
-    return a - b
+    return a + b

 def sub(a, b):
     return a - b
```'''


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "proj"
    (r / "tests").mkdir(parents=True)
    (r / "calc.py").write_text(CALC_BUGGY)
    (r / "tests" / "test_calc.py").write_text(TEST_FILE)
    _git(r, "init", "-q")
    _git(r, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    _git(r, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    return r


@pytest.fixture
def verifier(repo):
    return WorktreeVerifier(repo, timeout_s=90)


@pytest.fixture(autouse=True)
def _capture_off(monkeypatch):
    """Corpus AND rule-memory tests opt back in via their own
    monkeypatch.setenv — unit tests never touch the user's real
    ~/.config files."""
    monkeypatch.setenv("HFS_CORPUS", "0")
    monkeypatch.setenv("HFS_MEMORY", "0")


# --- Tk (skill law: ONE session-scoped root; tests never build their own) ---

@pytest.fixture(scope="session")
def tk_root():
    try:
        import tkinter as tk
        root = tk.Tk()
    except Exception as exc:  # no display in CI/headless runs
        pytest.skip(f"no Tk display available: {exc}")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


@pytest.fixture
def reap_tk(tk_root):
    """Reap leftover widgets after each Tk test — destroyed apps leave
    chrome frames on the shared root; accumulation squeezes later tests."""
    yield tk_root
    for w in list(tk_root.winfo_children()):
        try:
            w.destroy()
        except tk.TclError:
            pass
