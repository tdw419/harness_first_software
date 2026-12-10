import pytest

from harness_first.pipeline.proposal import (
    ProposalFormatError,
    parse_solution,
    scan_test_code,
)

from fixture_repo import MODEL_STYLE_PROPOSAL


GOOD = '''```test
def test_repro():
    assert False, "bug reproduced"
```
```patch
--- a/mod.py
+++ b/mod.py
@@ -1,2 +1,2 @@
-old
+new
```'''


def test_parses_two_blocks_in_order():
    p = parse_solution(GOOD)
    assert "bug reproduced" in p.test_code
    assert "+new" in p.patch_diff
    assert p.summary()["files_in_patch"] == ["mod.py"]


def test_rejects_wrong_order():
    swapped = GOOD.replace("```test", "```PATCHTMP").replace(
        "```patch", "```test").replace("```PATCHTMP", "```patch")
    with pytest.raises(ProposalFormatError, match="order"):
        parse_solution(swapped)


def test_rejects_single_block():
    with pytest.raises(ProposalFormatError, match="two fenced blocks"):
        parse_solution("```test\nassert False\n```")


def test_rejects_empty_blocks():
    text = "```test\n```\n```patch\n--- a\n+++ b\n```"
    with pytest.raises(ProposalFormatError):
        parse_solution(text)


# -- reward-hacking AST ban -------------------------------------------------

SKIP_TRICK = '''```test
import pytest

def test_repro():
    pytest.skip("skip the judge")
```
```patch
--- a/m.py
+++ b/m.py
@@ -1 +1 @@
-a
+b
```'''

EXIT_TRICK = '''```test
import sys

def test_repro():
    assert False
sys.exit(0)
```
```patch
--- a/m.py
+++ b/m.py
@@ -1 +1 @@
-a
+b
```'''


@pytest.mark.parametrize("text,violation", [
    (SKIP_TRICK, "skip"),
    (EXIT_TRICK, "exit"),
])
def test_scan_bans_test_suppression_tricks(text, violation):
    p = parse_solution(text)
    violations = scan_test_code(p.test_code)
    assert violations
    assert any(violation in str(v) for v in violations)


def test_scan_rejects_unparseable_test():
    violations = scan_test_code("def broken(:\n    pass")
    assert violations[0].kind == "syntax"


def test_parse_normalizes_model_style_headers():
    p = parse_solution(MODEL_STYLE_PROPOSAL)
    assert "--- a/calc.py" in p.patch_diff
    assert "+++ b/calc.py" in p.patch_diff
    assert "\n--- calc.py" not in p.patch_diff
    assert p.patch_diff.endswith("\n")


def test_parse_leaves_devnull_headers_alone():
    p = parse_solution('''```test
assert True
```
```patch
--- /dev/null
+++ newfile.py
@@ -0,0 +1 @@
+x = 1
```''')
    assert "--- /dev/null" in p.patch_diff
    assert "+++ b/newfile.py" in p.patch_diff


def test_scan_allows_legitimate_repro():
    code = (
        "import pytest\n"
        "from calc import add\n\n"
        "def test_repro():\n"
        "    assert add(2, 3) == 5, 'add() must add'\n"
    )
    assert scan_test_code(code) == []


# -- fenced-content regression (audit: _BLOCK_RE backtick truncation) --------

INDENTED_FENCES = '''```test
def test_repro():
    doc = """
    Usage sample:
    ```python
    add(2, 3)
    ```
    """
    assert False, "bug reproduced"
```
```patch
--- a/m.py
+++ b/m.py
@@ -1 +1 @@
-a
+b
```'''


def test_parse_survives_indented_backticks_inside_test_block():
    p = parse_solution(INDENTED_FENCES)
    assert '```python' in p.test_code
    assert p.test_code.rstrip().endswith('"')


OUTER_FOUR_TICKS = '''````test
def test_repro():
    sample = """
```python
add(2, 3)
```
"""
    assert False, "bug reproduced"
````
```patch
--- a/m.py
+++ b/m.py
@@ -1 +1 @@
-a
+b
```'''


def test_parse_honors_four_tick_outer_fence():
    p = parse_solution(OUTER_FOUR_TICKS)
    assert '```python' in p.test_code
    assert 'add(2, 3)' in p.test_code
    assert "+b" in p.patch_diff
