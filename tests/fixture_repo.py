"""Shared fixture-repo builder and canned proposals for pipeline tests."""
import subprocess

import pytest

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

VACUOUS_PROPOSAL = '''```test
def test_nothing_really():
    assert True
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

NO_TESTS_PROPOSAL = '''```test
X = 1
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


def git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args],
                   check=True, capture_output=True, text=True)


@pytest.fixture
def repo(tmp_path):
    r = tmp_path / "proj"
    (r / "tests").mkdir(parents=True)
    (r / "calc.py").write_text(CALC_BUGGY)
    (r / "tests" / "test_calc.py").write_text(TEST_FILE)
    git(r, "init", "-q")
    git(r, "-c", "user.email=t@t", "-c", "user.name=t", "add", "-A")
    git(r, "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "init")
    return r

# What qwen2.5-coder actually emits (observed live 2026-12-09): unprefixed
# --- / +++ headers that plain `git apply` rejects; parse_solution must
# normalize them to a/ b/ form.
MODEL_STYLE_PROPOSAL = '''```test
from calc import add


def test_add_must_add():
    assert add(2, 3) == 5, "add() subtracts instead of adding"
```
```patch
--- calc.py
+++ calc.py
@@ -1,5 +1,5 @@
 def add(a, b):
-    return a - b
+    return a + b


 def sub(a, b):
```'''
