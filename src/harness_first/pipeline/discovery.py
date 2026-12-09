"""Find installed harness binaries (hermes, codex, claude, …).

Desktop-launched GUIs often lack ~/.local/bin and ~/.nvm/*/bin on PATH,
so shutil.which() alone misses most installed agents. This scanner is
bounded (never crawls the filesystem), stdlib-only, and fast:

  layer 1: current PATH via shutil.which
  layer 2: well-known user/package-manager locations, including
           version-manager shims (~/.nvm/versions/node/*/bin, newest first)
  layer 3: HFS_HARNESS_PATHS env override (os.pathsep-separated)

Metadata: executable-bit check always; a 2s `--version` probe only for
binaries known to support it (wrappers like agy-ask error on it).
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

KNOWN_HARNESSES = (
    "hermes", "codex", "claude", "gemini", "agy", "agy-ask",
    "opencode", "aider", "droid", "qwen",
)

# binaries whose --version is known-good (2s timeout, output kept)
VERSION_PROBE = {
    "hermes", "codex", "claude", "gemini", "agy", "opencode", "aider",
}

_DISCOVERY_ENV = "HFS_HARNESS_PATHS"

_WELL_KNOWN = (
    "~/.local/bin", "~/bin", "~/.cargo/bin", "~/.bun/bin",
    "~/.opencode/bin", "~/.gemini/antigravity-cli/bin", "~/zion/bin",
    "~/.npm-global/bin", "/usr/local/bin", "/opt/homebrew/bin",
    "/home/linuxbrew/.linuxbrew/bin", "/snap/bin",
)


def candidate_dirs(env: dict[str, str] | None = None) -> list[Path]:
    """Ordered, de-duplicated search directories."""
    e = env if env is not None else os.environ
    dirs: list[Path] = []
    seen: set[str] = set()

    def add(p: Path) -> None:
        key = str(p)
        if key not in seen:
            seen.add(key)
            dirs.append(p)

    for part in e.get("PATH", "").split(os.pathsep):
        if part:
            add(Path(part))
    for spec in _WELL_KNOWN:
        add(Path(os.path.expanduser(spec)))
    nvm_root = Path(os.path.expanduser("~/.nvm/versions/node"))
    if nvm_root.is_dir():
        # newest node install first
        for child in sorted(nvm_root.iterdir(), reverse=True):
            if child.is_dir():
                add(child / "bin")
    for part in e.get(_DISCOVERY_ENV, "").split(os.pathsep):
        if part:
            add(Path(os.path.expanduser(part)))
    return dirs


def find_harness(name: str, env: dict[str, str] | None = None) -> Path | None:
    """Absolute path of an installed harness binary, or None."""
    e = env if env is not None else os.environ
    # respect the env dict's PATH, not just the process's
    hit = shutil.which(name, path=e.get("PATH", ""))
    if hit:
        return Path(hit)
    for d in candidate_dirs(env):
        candidate = d / name
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return candidate
    return None


def _probe_version(name: str, path: Path) -> str:
    if name not in VERSION_PROBE:
        return ""
    try:
        proc = subprocess.run([str(path), "--version"],
                              capture_output=True, text=True, timeout=2)
        return (proc.stdout or proc.stderr).strip().splitlines()[0][:60] \
            if proc.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired, IndexError):
        return ""


def scan_installed(env: dict[str, str] | None = None) -> list[dict]:
    """One entry per installed harness:
    {"name", "path", "version"} — sorted by name, executables only."""
    found: list[dict] = []
    for name in KNOWN_HARNESSES:
        path = find_harness(name, env)
        if path is None:
            continue
        found.append({"name": name, "path": str(path),
                      "version": _probe_version(name, path)})
    return sorted(found, key=lambda entry: entry["name"])
