"""Project profiles — per-target-repo knobs for the Diagnose tab.

The public repo never hardcodes private projects; a profile is just a
record the user creates locally. Profiles live in
~/.config/harness_first/projects.json (chmod 0600 — they contain local
filesystem paths), expanduser-applied on load.

Schema per profile:
  name         display name ("xTunes")
  repo         target git repo path ("~/projects/…")
  suspects     repo-relative module paths shown as quick-pick chips
  test_args    Gate 3 SUITE targets (["tests"], or ["tests/parity"])
  python       interpreter for the gates; "" auto-resolves <repo>/.venv
  pass_display forward DISPLAY/XAUTHORITY into the gated pytest env
               (GUI projects whose conftest opens a Tk root); still
               deny-by-default — these two vars only
  timeout_s    per-gate pytest budget (large suites need more than the
               120s default)
  plugins_dir  reserved (plugin-scope landing dir); "" = default
  launch_cmd   run after Apply ("uv run xtunes") via shlex.split,
               start_new_session — never through a shell, never blocking
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path

PROJECTS_ENV = "HFS_PROJECTS_PATH"


@dataclass
class ProjectProfile:
    name: str
    repo: str
    suspects: list[str] = field(default_factory=list)
    test_args: list[str] = field(default_factory=lambda: ["tests"])
    python: str = ""
    pass_display: bool = False
    plugins_dir: str = ""
    launch_cmd: str = ""
    timeout_s: float = 120.0
    connection: str = ""   # named connection in llm_settings.json ("".default)
    # r14 — pluggable verifier runner: "pytest" (default, AST scan on),
    # "cargo" (cargo test), "custom" (verify_cmd argv, shlex-split,
    # never a shell). cargo_target_dir forwards CARGO_TARGET_DIR and is
    # added to Landlock's rw allowlist so gates share one build cache.
    runner: str = "pytest"
    verify_cmd: str = ""
    cargo_target_dir: str = ""

    def expanded_repo(self) -> Path:
        return Path(os.path.expanduser(self.repo))

    def to_dict(self) -> dict:
        return {
            "name": self.name, "repo": self.repo,
            "suspects": list(self.suspects),
            "test_args": list(self.test_args), "python": self.python,
            "pass_display": self.pass_display,
            "plugins_dir": self.plugins_dir, "launch_cmd": self.launch_cmd,
            "timeout_s": self.timeout_s,
            "connection": self.connection,
            "runner": self.runner,
            "verify_cmd": self.verify_cmd,
            "cargo_target_dir": self.cargo_target_dir,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ProjectProfile":
        test_args = data.get("test_args") or ["tests"]
        return cls(
            name=str(data.get("name", "")).strip(),
            repo=str(data.get("repo", "")).strip(),
            suspects=[str(s) for s in (data.get("suspects") or [])],
            test_args=[str(t) for t in test_args],
            python=str(data.get("python", "")).strip(),
            pass_display=bool(data.get("pass_display", False)),
            plugins_dir=str(data.get("plugins_dir", "")).strip(),
            launch_cmd=str(data.get("launch_cmd", "")).strip(),
            timeout_s=float(data.get("timeout_s") or 120.0),
            connection=str(data.get("connection", "")).strip(),
            runner=str(data.get("runner", "")).strip() or "pytest",
            verify_cmd=str(data.get("verify_cmd", "")).strip(),
            cargo_target_dir=str(data.get("cargo_target_dir", "")).strip(),
        )


class ProjectsStore:
    def __init__(self, path: str | Path | None = None):
        if path is None:
            e = os.environ
            base = (Path(e[PROJECTS_ENV]) if e.get(PROJECTS_ENV)
                    else Path.home() / ".config" / "harness_first"
                    / "projects.json")
            path = base
        self.path = Path(path)

    def load(self) -> list[ProjectProfile]:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        profiles = [ProjectProfile.from_dict(d) for d in raw if isinstance(d, dict)]
        return [p for p in profiles if p.name and p.repo]

    def save(self, profiles: list[ProjectProfile]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.path.exists()
        self.path.write_text(
            json.dumps([p.to_dict() for p in profiles], indent=2) + "\n",
            encoding="utf-8")
        if new:
            os.chmod(self.path, 0o600)
