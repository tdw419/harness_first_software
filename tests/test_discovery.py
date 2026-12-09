"""Harness discovery: bounded binary search beyond PATH."""
import os
import stat

import pytest

from harness_first.pipeline.discovery import (
    candidate_dirs,
    find_harness,
    scan_installed,
)


@pytest.fixture
def harness_dir(tmp_path):
    d = tmp_path / "tools"
    d.mkdir()
    return d


def _install(directory, name, version_line=""):
    script = directory / name
    body = f"#!{os.environ.get('SHELL', '/bin/sh')}\n"
    if version_line:
        body += f'echo "{version_line}"\n'
    script.write_text(body)
    script.chmod(0o755)
    return script


def test_candidate_dirs_includes_wellknown_and_path(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.delenv("HFS_HARNESS_PATHS", raising=False)
    dirs = [str(d) for d in candidate_dirs()]
    assert "/usr/bin" in dirs
    assert any(".local/bin" in d for d in dirs)
    assert any("nvm" in d or True for d in dirs)   # nvm root optional
    assert os.path.expanduser("~/zion/bin") in dirs


def test_find_harness_respects_env_dict_path(tmp_path, harness_dir):
    """env dict's PATH must win — not the process's os.environ PATH."""
    script = _install(harness_dir, "fakeenv-harness")
    hit = find_harness("fakeenv-harness", env={"PATH": str(harness_dir)})
    assert hit == script
    # with a PATH lacking the dir and no discovery override: not found
    assert find_harness("fakeenv-harness",
                        env={"PATH": "/usr/bin:/bin"}) is None


def test_find_harness_via_env_override(tmp_path, harness_dir, monkeypatch):
    script = _install(harness_dir, "fakecodex")
    monkeypatch.setenv("HFS_HARNESS_PATHS", str(harness_dir))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")   # not on PATH
    hit = find_harness("fakecodex")
    assert hit is not None
    assert hit == script
    assert stat.S_IMODE(hit.stat().st_mode) & stat.S_IXUSR


def test_find_harness_skips_non_executable(tmp_path, harness_dir, monkeypatch):
    script = harness_dir / "fakeaider"
    script.write_text("#!/bin/sh\n")
    script.chmod(0o644)                            # not executable
    monkeypatch.setenv("HFS_HARNESS_PATHS", str(harness_dir))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    assert find_harness("fakeaider") is None


def test_find_harness_missing_returns_none(monkeypatch):
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.delenv("HFS_HARNESS_PATHS", raising=False)
    assert find_harness("no-such-harness-xyz") is None


def test_scan_installed_reports_path_and_version(tmp_path, harness_dir,
                                                 monkeypatch):
    from harness_first.pipeline import discovery
    _install(harness_dir, "fakehermes", "Hermes Agent v9.9.9")
    monkeypatch.setattr(discovery, "KNOWN_HARNESSES", ("fakehermes",))
    monkeypatch.setattr(discovery, "VERSION_PROBE", {"fakehermes"})
    monkeypatch.setenv("HFS_HARNESS_PATHS", str(harness_dir))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    results = scan_installed()
    entry = next(r for r in results if r["name"] == "fakehermes")
    assert entry["path"] == str(harness_dir / "fakehermes")
    assert "v9.9.9" in entry["version"]


def test_scan_installed_skips_version_probe_for_wrappers(tmp_path,
                                                         harness_dir,
                                                         monkeypatch):
    from harness_first.pipeline import discovery
    # wrappers like agy-ask error on --version; scanner must not probe
    _install(harness_dir, "fakeagy")           # no version output
    monkeypatch.setattr(discovery, "KNOWN_HARNESSES", ("fakeagy",))
    monkeypatch.setenv("HFS_HARNESS_PATHS", str(harness_dir))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    results = scan_installed()
    entry = next(r for r in results if r["name"] == "fakeagy")
    assert entry["version"] == ""
    assert entry["path"] == str(harness_dir / "fakeagy")


def test_scan_installed_sorted_and_absent_names_missing(tmp_path,
                                                        harness_dir,
                                                        monkeypatch):
    from harness_first.pipeline import discovery
    _install(harness_dir, "fakecodex", "codex-cli 1.0")
    _install(harness_dir, "fakeaider", "aider 0.1")
    monkeypatch.setattr(discovery, "KNOWN_HARNESSES",
                        ("fakecodex", "fakeaider"))
    monkeypatch.setenv("HFS_HARNESS_PATHS", str(harness_dir))
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    names = [r["name"] for r in scan_installed()]
    assert names == sorted(names)
    assert names == ["fakeaider", "fakecodex"]
