"""CLI generator transport: template safety, stdin fallback, worktree
isolation, cooperative cancel, zero-token probe."""
import os
import shutil
import stat
import subprocess
import sys
import threading

import pytest

from harness_first.pipeline.llm import (
    LLMConfig,
    LLMError,
    apply_command_template,
    complete_cli,
    generator_workdir,
)
from harness_first.pipeline.llm import test_cli_connection as cli_probe

from conftest import GOOD_PROPOSAL

CFG_CLI = LLMConfig(url="", model="fake", key_present=False,
                    command="fake-harness -z {prompt}")
CFG_STDIN = LLMConfig(url="", model="fake", key_present=False,
                      command="fake-harness")


# -- template splitting: prompt content must never pass through a shell ------

def test_arg_template_substitutes_token_only():
    argv, stdin_text = apply_command_template("agent -z {prompt}", "hi")
    assert argv == ["agent", "-z", "hi"]
    assert stdin_text == ""


def test_prompt_with_shell_metacharacters_stays_one_argument():
    evil = "a; rm -rf / && echo $(boom) `x` \"quoted\" $HOME"
    argv, _ = apply_command_template("agent -z {prompt}", evil)
    assert argv[2] == evil          # single argv entry, unexpanded
    assert argv[1:] == ["-z", evil]


def test_template_without_token_routes_prompt_to_stdin():
    argv, stdin_text = apply_command_template("agent", "hi")
    assert argv == ["agent"]
    assert stdin_text == "hi"


def test_oversized_prompt_refuses_arg_substitution():
    with pytest.raises(LLMError, match="stdin"):
        apply_command_template("agent -z {prompt}", "x" * 150_000)


def test_empty_template_raises():
    with pytest.raises(LLMError, match="empty"):
        apply_command_template("   ", "hi")


def test_unknown_binary_raises_not_found():
    cfg = LLMConfig(url="", model="x", key_present=False,
                    command="definitely-not-a-real-binary-xyz {prompt}")
    with pytest.raises(LLMError, match="not found on PATH"):
        complete_cli(cfg, "hi", workdir=".")


# -- transport: real subprocesses -------------------------------------------

FAKE_EMITTER = (
    "import sys\n"
    "data = sys.stdin.read() if len(sys.argv) < 2 else sys.argv[-1]\n"
    "sys.stdout.write('PROPOSAL:' + data)\n"
)


@pytest.fixture
def fake_bin(tmp_path, monkeypatch):
    """A fake 'fake-harness' executable on PATH."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "fake-harness"
    script.write_text(f"#!{sys.executable}\n{FAKE_EMITTER}")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
    return script


def test_complete_cli_argument_mode(fake_bin):
    raw = complete_cli(CFG_CLI, "hello", workdir=".", timeout_s=30)
    assert raw == "PROPOSAL:hello"


def test_complete_cli_stdin_mode(fake_bin):
    raw = complete_cli(CFG_STDIN, "hello", workdir=".", timeout_s=30)
    assert raw == "PROPOSAL:hello"


def test_complete_cli_nonzero_exit_surfaces_stderr(fake_bin):
    bad = fake_bin.with_name("failing-harness")
    bad.write_text(f"#!{sys.executable}\nimport sys\n"
                   "sys.stderr.write('boom reason')\nsys.exit(3)\n")
    bad.chmod(0o755)
    cfg = LLMConfig(url="", model="x", key_present=False,
                    command=f"{bad} {{prompt}}")
    with pytest.raises(LLMError, match="rc=3.*boom reason"):
        complete_cli(cfg, "hi", workdir=".", timeout_s=30)


def test_complete_cli_no_output_raises(fake_bin):
    quiet = fake_bin.with_name("silent-harness")
    quiet.write_text(f"#!{sys.executable}\n")
    quiet.chmod(0o755)
    cfg = LLMConfig(url="", model="x", key_present=False,
                    command=str(quiet))
    with pytest.raises(LLMError, match="no output"):
        complete_cli(cfg, "hi", workdir=".", timeout_s=30)


def test_complete_cli_cancel_kills_process(fake_bin):
    sleeper = fake_bin.with_name("sleepy-harness")
    sleeper.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(60)\n")
    sleeper.chmod(0o755)
    cfg = LLMConfig(url="", model="x", key_present=False, command=str(sleeper))
    cancel = threading.Event()
    timer = threading.Timer(0.5, cancel.set)
    timer.start()
    try:
        with pytest.raises(LLMError, match="cancelled"):
            complete_cli(cfg, "hi", workdir=".", cancel=cancel, timeout_s=60)
    finally:
        timer.cancel()


def test_complete_cli_timeout_kills_process(fake_bin):
    sleeper = fake_bin.with_name("slow-harness")
    sleeper.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(60)\n")
    sleeper.chmod(0o755)
    cfg = LLMConfig(url="", model="x", key_present=False, command=str(sleeper))
    with pytest.raises(LLMError, match="timed out"):
        complete_cli(cfg, "hi", workdir=".", timeout_s=1.0)


def test_complete_cli_survives_chatty_stdout(fake_bin):
    """stdout goes to a temp FILE — a 1MB firehose must not deadlock."""
    firehose = fake_bin.with_name("loud-harness")
    firehose.write_text(
        f"#!{sys.executable}\nimport sys\n"
        "sys.stdout.write('x' * 1_000_000)\nsys.stdout.write('OK-END')\n")
    firehose.chmod(0o755)
    cfg = LLMConfig(url="", model="x", key_present=False, command=str(firehose))
    raw = complete_cli(cfg, "hi", workdir=".", timeout_s=30)
    assert raw.endswith("OK-END")


# -- throwaway worktree -------------------------------------------------------

def test_generator_workdir_is_detached_worktree_and_repo_untouched(repo):
    before = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                            capture_output=True, text=True).stdout
    with generator_workdir(repo) as gen_dir:
        gen = os.path.join(gen_dir, "calc.py")
        assert os.path.exists(gen)
        # generator edits stay in the worktree...
        with open(gen, "a") as fh:
            fh.write("# generator scribble\n")
        # ...and never appear in the real repo
        assert "generator scribble" not in (repo / "calc.py").read_text()
        # the worktree really is a linked worktree of the repo
        wt = subprocess.run(["git", "-C", gen_dir, "rev-parse", "HEAD"],
                            capture_output=True, text=True)
        assert wt.stdout.strip() == before.strip()
    assert not os.path.exists(gen_dir)          # cleaned up
    after = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                           capture_output=True, text=True).stdout
    assert after == before
    worktrees = subprocess.run(["git", "-C", str(repo), "worktree", "list"],
                               capture_output=True, text=True).stdout
    assert "hfs_gen_" not in worktrees          # no residue


def test_generator_workdir_plain_dir_for_non_git(tmp_path):
    plain = tmp_path / "notagit"
    plain.mkdir()
    with generator_workdir(plain) as gen_dir:
        assert os.path.isdir(gen_dir)
    assert not os.path.exists(gen_dir)


# -- zero-token probe ---------------------------------------------------------

def test_test_cli_connection_reports_missing_binary():
    ok, detail = cli_probe("definitely-not-a-real-binary-xyz {prompt}")
    assert not ok
    assert "not found on PATH" in detail


def test_test_cli_connection_empty_command():
    ok, detail = cli_probe("  ")
    assert not ok
    assert "no command" in detail


def test_test_cli_connection_finds_real_binary(fake_bin):
    ok, detail = cli_probe("fake-harness -z {prompt}")
    assert ok
    assert "fake-harness available" in detail


def test_test_cli_connection_bad_template():
    ok, detail = cli_probe('agent "unterminated')
    assert not ok
    assert "bad command template" in detail


def test_complete_cli_falls_back_to_discovery(tmp_path, monkeypatch):
    """Binary NOT on PATH but present in an HFS_HARNESS_PATHS dir —
    complete_cli must find it via discovery, not die on shutil.which."""
    tool_dir = tmp_path / "tools"
    tool_dir.mkdir()
    script = tool_dir / "fakedisc-harness"
    script.write_text(f"#!{sys.executable}\n{FAKE_EMITTER}")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")            # not there
    monkeypatch.setenv("HFS_HARNESS_PATHS", str(tool_dir))
    cfg = LLMConfig(url="", model="x", key_present=False,
                    command="fakedisc-harness")
    assert complete_cli(cfg, "hello", workdir=".") == "PROPOSAL:hello"


def test_test_cli_connection_uses_discovery_fallback(tmp_path, monkeypatch):
    tool_dir = tmp_path / "tools"
    tool_dir.mkdir()
    script = tool_dir / "fakedisc-harness"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o755)
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("HFS_HARNESS_PATHS", str(tool_dir))
    ok, detail = cli_probe("fakedisc-harness {prompt}")
    assert ok
    assert "fakedisc-harness available" in detail


def test_generator_workdir_raises_when_attach_fails(tmp_path):
    """A .git that cannot yield a worktree is a hard error — never a
    silent empty-dir cwd for the agent."""
    import pytest
    from harness_first.pipeline.llm import LLMError, generator_workdir
    bogus = tmp_path / "bogus-repo"
    bogus.mkdir()
    (bogus / ".git").write_text("gitdir: /nonexistent/nowhere\n")
    with pytest.raises(LLMError, match="git worktree add failed"):
        with generator_workdir(bogus) as wd:
            pass  # pragma: no cover — must raise on __enter__
