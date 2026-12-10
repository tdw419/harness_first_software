"""SEARCH/REPLACE patch format — the count==1 alternative to unified
diffs for models that mangle hunk context.

Laws:
  * SEARCH text must occur EXACTLY once in the target file (strict
    src.count(old) == 1; 0 or >1 is a hard failure naming the file).
  * A section without SEARCH: is a FULL-FILE REWRITE — legal only for
    short files (FULL_REWRITE_MAX_LINES) or new files.
  * apply_patch dispatches on the format BEFORE diff-header
    normalization (SR bodies may contain "--- " lines).
  * check=True validates everything and writes nothing.
"""
from pathlib import Path

import pytest

from harness_first.pipeline.patchapply import (
    FULL_REWRITE_MAX_LINES,
    apply_patch,
)
from harness_first.pipeline.proposal import (
    ProposalFormatError,
    is_search_replace,
    parse_search_replace,
    parse_solution,
)


def _sr(path: str, search: str, replace: str) -> str:
    return f"FILE: {path}\nSEARCH:\n{search}\nREPLACE:\n{replace}\n"


# -- parsing ---------------------------------------------------------------------

def test_parse_single_section():
    sections = parse_search_replace(
        _sr("src/calc.py", "def add(a, b):\n    return a - b",
            "def add(a, b):\n    return a + b"))
    assert len(sections) == 1
    assert sections[0].path == "src/calc.py"
    assert sections[0].search == "def add(a, b):\n    return a - b"
    assert sections[0].replace == "def add(a, b):\n    return a + b"


def test_parse_multiple_sections():
    text = (_sr("a.py", "old_a", "new_a") + "\n"
            + _sr("b.py", "old_b", "new_b"))
    sections = parse_search_replace(text)
    assert [s.path for s in sections] == ["a.py", "b.py"]


def test_parse_full_rewrite_section():
    text = "FILE: src/new_module.py\nprint('hello')\nprint('world')\n"
    sections = parse_search_replace(text)
    assert sections[0].search is None
    assert sections[0].replace == "print('hello')\nprint('world')\n"


def test_parse_rejects_structural_violations():
    with pytest.raises(ProposalFormatError, match="REPLACE: without"):
        parse_search_replace("FILE: a.py\nREPLACE:\nnew")
    with pytest.raises(ProposalFormatError, match="SEARCH block without"):
        parse_search_replace("FILE: a.py\nSEARCH:\nold text")
    with pytest.raises(ProposalFormatError, match="SEARCH text is empty"):
        parse_search_replace("FILE: a.py\nSEARCH:\n\nREPLACE:\nnew")
    with pytest.raises(ProposalFormatError, match="no FILE: sections"):
        parse_search_replace("just prose, no sections")
    with pytest.raises(ProposalFormatError, match="rewrite section is empty"):
        parse_search_replace("FILE: a.py\n")


def test_parse_solution_routes_sr_format():
    text = ("```test\nassert True\n```\n"
            "```patch\n" + _sr("src/x.py", "old", "new") + "```\n")
    proposal = parse_solution(text)
    assert proposal.patch_kind == "search_replace"
    assert proposal.summary()["files_in_patch"] == ["src/x.py"]


def test_sr_body_with_diff_lookalike_lines_untouched():
    # a REPLACE body containing "--- src/old.py" must survive parsing —
    # normalize_diff_headers never sees SR text
    text = ("```test\nassert True\n```\n```patch\n"
            + _sr("notes.md", "before", "after\n--- a/old.py\n+++ b/old.py")
            + "```\n")
    proposal = parse_solution(text)
    assert "--- a/old.py" in proposal.patch_diff


# -- apply ---------------------------------------------------------------------

@pytest.fixture
def ws(tmp_path):
    calc = tmp_path / "src" / "calc.py"
    calc.parent.mkdir(parents=True)
    calc.write_text("def add(a, b):\n    return a - b\n\n"
                    "def mul(a, b):\n    return a * b\n")
    return tmp_path


def test_apply_single_replace(ws):
    ok, detail = apply_patch(
        ws, _sr("src/calc.py", "    return a - b", "    return a + b"))
    assert ok, detail
    assert "return a + b" in (ws / "src" / "calc.py").read_text()


def test_apply_count_zero_is_hard_failure(ws):
    ok, detail = apply_patch(ws, _sr("src/calc.py", "NOT PRESENT", "x"))
    assert not ok
    assert "0 times" in detail
    assert "a - b" in (ws / "src" / "calc.py").read_text()  # untouched


def test_apply_count_two_is_hard_failure(ws):
    # "a" appears many times across add/mul — ambiguous SEARCH must be
    # rejected with the actual count named
    ok, detail = apply_patch(ws, _sr("src/calc.py", "a", "z"))
    assert not ok
    assert "times" in detail and "exactly once" in detail


def test_apply_trailing_newline_fence_artifact(ws):
    # SEARCH cut mid-line still matches; newline-inclusive retry keeps
    # strictness — here the block INCLUDES the newline ambiguity
    ok, detail = apply_patch(
        ws, _sr("src/calc.py", "return a - b", "return a + b  # fixed"))
    assert ok, detail


def test_apply_multiple_sections_one_block(ws):
    text = (_sr("src/calc.py", "return a - b", "return a + b") + "\n"
            + _sr("src/calc.py", "return a * b", "return a ** b"))
    ok, detail = apply_patch(ws, text)
    assert ok, detail
    body = (ws / "src" / "calc.py").read_text()
    assert "a + b" in body and "a ** b" in body


def test_apply_missing_file_fails(ws):
    ok, detail = apply_patch(ws, _sr("src/absent.py", "old", "new"))
    assert not ok
    assert "not found" in detail


def test_apply_check_writes_nothing(ws):
    sr = _sr("src/calc.py", "return a - b", "return a + b")
    ok, detail = apply_patch(ws, sr, check=True)
    assert ok, detail
    assert "return a - b" in (ws / "src" / "calc.py").read_text()


def test_apply_full_rewrite_short_file(ws):
    ok, _ = apply_patch(ws, "FILE: src/calc.py\nNEW LINE 1\nNEW LINE 2\n")
    assert ok
    assert (ws / "src" / "calc.py").read_text() == "NEW LINE 1\nNEW LINE 2\n"


def test_apply_full_rewrite_refused_for_long_file(ws):
    long_file = ws / "src" / "big.py"
    long_file.write_text("\n".join(f"line {i}" for i in
                                   range(FULL_REWRITE_MAX_LINES + 1)) + "\n")
    ok, detail = apply_patch(ws, "FILE: src/big.py\nsmash\n")
    assert not ok
    assert "full-file rewrite refused" in detail
    assert "line 0" in long_file.read_text()  # untouched


def test_apply_full_rewrite_creates_new_file(ws):
    ok, _ = apply_patch(ws, "FILE: src/new_pkg/util.py\nx = 1\n")
    assert ok
    assert (ws / "src" / "new_pkg" / "util.py").read_text() == "x = 1\n"


def test_apply_sr_body_containing_diff_lines(ws):
    # "--- " inside REPLACE must land verbatim in the file
    ok, detail = apply_patch(
        ws, _sr("src/calc.py", "return a - b",
                "return a + b\n# see diff: --- a/old.py"))
    assert ok, detail
    assert "--- a/old.py" in (ws / "src" / "calc.py").read_text()


def test_apply_malformed_sr_is_soft_failure_not_exception(ws):
    ok, detail = apply_patch(ws, "FILE: src/calc.py\nSEARCH:\nold")
    assert not ok
    assert "search/replace parse" in detail


# -- P0: worktree confinement ------------------------------------------------

def test_p0_absolute_path_refused(ws, tmp_path_factory):
    victim = tmp_path_factory.mktemp("victim") / "host.txt"
    victim.write_text("do not touch")
    ok, detail = apply_patch(ws, f"FILE: {victim}\nsmash\n")
    assert not ok
    assert "not allowed" in detail
    assert victim.read_text() == "do not touch"


def test_p0_parent_traversal_refused(ws, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    ok, detail = apply_patch(ws, "FILE: ../outside.py\nsmash\n")
    assert not ok
    assert "escapes the worktree" in detail
    assert not (outside / "outside.py").exists()


def test_p0_deep_traversal_refused(ws):
    ok, detail = apply_patch(ws, "FILE: a/../../evil.py\nsmash\n")
    assert not ok
    assert "escapes the worktree" in detail
    assert not (ws.parent / "evil.py").exists()


def test_p0_dotgit_refused(ws):
    ok, detail = apply_patch(ws, "FILE: .git/hooks/pre-commit\nsmash\n")
    assert not ok
    assert ".git" in detail


def test_p0_symlink_escaping_worktree_refused(ws, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    victim = outside / "real.py"
    victim.write_text("safe\n")
    link = ws / "src" / "ladder.py"
    link.symlink_to(victim)
    ok, detail = apply_patch(ws, _sr("src/ladder.py", "safe", "smashed"))
    assert not ok
    assert "escapes the worktree" in detail
    assert victim.read_text() == "safe\n"


# -- P1: atomic multi-section apply ------------------------------------------

def test_p1_failure_in_second_section_leaves_first_untouched(ws):
    text = (_sr("src/calc.py", "return a - b", "return a + b") + "\n"
            + _sr("src/calc.py", "TEXT THAT IS NOWHERE", "x"))
    ok, detail = apply_patch(ws, text)
    assert not ok
    assert "0 times" in detail
    # NOTHING was written — section 1's edit must not have landed
    assert "return a - b" in (ws / "src" / "calc.py").read_text()
    assert "return a + b" not in (ws / "src" / "calc.py").read_text()


def test_p1_multiple_sections_same_file_compose(ws):
    text = (_sr("src/calc.py", "return a - b", "return a + b") + "\n"
            + _sr("src/calc.py", "return a * b", "return a ** b"))
    ok, detail = apply_patch(ws, text)
    assert ok, detail
    body = (ws / "src" / "calc.py").read_text()
    assert "a + b" in body and "a ** b" in body


# -- P2: files_in_diff sees SEARCH/REPLACE paths ------------------------------

def test_p2_files_in_diff_sees_sr_paths():
    from harness_first.pipeline.pipeline import PatchPipeline
    diff = _sr("src/plugins/x.py", "old", "new") + "\n" + \
        _sr("src/core.py", "old2", "new2")
    assert PatchPipeline._files_in_diff(diff) == ["src/core.py",
                                                  "src/plugins/x.py"]


def test_p2_summary_lists_sr_files():
    text = ("```test\nassert True\n```\n```patch\n"
            + _sr("src/plugin_view.py", "old", "new") + "```\n")
    proposal = parse_solution(text)
    assert proposal.summary()["files_in_patch"] == ["src/plugin_view.py"]
