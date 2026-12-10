"""Factory tab backend — read-only `.factory/` inspector with three
explicit human-gated actions.

Boundary laws (mirroring gui/rag.py):
- the GUI NEVER writes to `.factory/` except through the three named
  human actions: register an escalation as DRAFT, promote/demote a
  rung strictly DRAFT <-> OPEN, and the optional configured tick
  runner. Nothing auto-promotes — DRAFT stays DRAFT until a human
  clicks Promote.
- EVERY action (and every GUI button) refuses while another process
  holds `.factory/tick.lock` (non-blocking flock probe, same shape as
  PatchPipeline._check_tick_lock) — a live software_factory tick owns
  the lane; humans must not race it.
- the tick runner spawns plain argv (shlex.split, never a shell),
  sends stdout/stderr to temp FILES (a chatty command can never
  deadlock a pipe buffer), enforces timeout_s, supports cooperative
  cancel, and scrubs secrets/home paths from all output.
- factory.json holds no secrets by construction: the store drops any
  key matching key/token/secret/password and is chmod 0600.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess  # noqa: F401 — documented public surface; runner uses Popen below
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..pipeline.receipt import redact, scrub_text

# plain import so tests can spy on subprocess spawning
from subprocess import Popen

HFS_FACTORY_PATH = "HFS_FACTORY_PATH"

ALLOWED_STATUSES = ("DRAFT", "OPEN")   # the ONLY statuses a human may set


class FactoryTabError(RuntimeError):
    pass


# -- config store ---------------------------------------------------------------


@dataclass
class FactoryConfig:
    tick_cmd: str = ""

    def to_dict(self) -> dict:
        # deny-by-default: only the tick command ever round-trips
        return {"tick_cmd": self.tick_cmd}


def default_config_path() -> Path:
    env = os.environ.get(HFS_FACTORY_PATH)
    if env:
        return Path(env)
    return Path.home() / ".config" / "harness_first" / "factory.json"


class FactoryConfigStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_config_path()
        self.config = FactoryConfig()

    def load(self) -> FactoryConfig:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            self.config = FactoryConfig()
            return self.config
        if not isinstance(raw, dict):
            raw = {}
        # redact() drops every secret/key field before anything is read
        safe = redact(raw)
        self.config = FactoryConfig(
            tick_cmd=str(safe.get("tick_cmd", "")).strip())
        return self.config

    def save(self, config: FactoryConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(config.to_dict(), indent=2), encoding="utf-8")
        os.chmod(self.path, 0o600)
        self.config = config


# -- tick.lock probe -------------------------------------------------------------


def is_tick_locked(repo: str | Path) -> bool:
    """Non-blocking probe: True only while another descriptor holds the
    flock on `<repo>/.factory/tick.lock`. No lock file (or non-POSIX)
    means not locked."""
    lock = Path(repo) / ".factory" / "tick.lock"
    if not lock.exists():
        return False
    try:
        import fcntl
    except ImportError:
        return False
    fd = os.open(str(lock), os.O_RDWR)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


# -- read-only lane inspection ------------------------------------------------------


@dataclass
class LaneSnapshot:
    rungs: dict = field(default_factory=dict)
    tick_stats: dict = field(default_factory=dict)
    pending_asks: list[str] = field(default_factory=list)
    unstaged: list[str] = field(default_factory=list)
    decision_tail: list[str] = field(default_factory=list)
    lock_held: bool = False

    def summary(self) -> str:
        n = len(self.rungs)
        by = {}
        for r in self.rungs.values():
            s = str(r.get("status", "?"))
            by[s] = by.get(s, 0) + 1
        counts = " ".join(f"{k}:{v}" for k, v in sorted(by.items())) or "empty"
        lock = "HELD — all actions refused" if self.lock_held \
            else "free"
        return (f"rungs {n} ({counts}) | asks {len(self.pending_asks)} | "
                f"unstaged escalations {len(self.unstaged)} | "
                f"tick.lock {lock}")


def _read_json(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _atomic_write_json(path: Path, data: dict) -> None:
    """tmp file in the same directory + os.replace — a crash mid-write
    can never leave a torn queue_state.json."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def inspect_lane(repo: str | Path) -> LaneSnapshot:
    """Pure read-only snapshot of `.factory/`. Reads only; every helper
    above opens files O_RDONLY and nothing is renamed, touched, or
    rewritten. Missing `.factory/` yields an empty, valid snapshot."""
    root = Path(repo) / ".factory"
    snap = LaneSnapshot()
    if not root.is_dir():
        return snap
    snap.rungs = dict(_read_json(root / "queue_state.json").get("rungs") or {})
    snap.tick_stats = _read_json(root / "state.json")
    snap.pending_asks = sorted(
        p.name for p in (root / "asks").glob("*") if p.is_file()) \
        if (root / "asks").is_dir() else []
    known = set()
    for r in snap.rungs.values():
        t = str(r.get("ticket", ""))
        known.add(Path(t).name)
        known.add(str(r.get("id", "")))
    snap.unstaged = sorted(
        p.name for p in (root / "tickets").glob("esc_*.md")
        if p.is_file() and p.name not in known) \
        if (root / "tickets").is_dir() else []
    log = root / "decision_log.jsonl"
    if log.exists():
        try:
            lines = log.read_text(encoding="utf-8").splitlines()
            snap.decision_tail = lines[-5:]
        except OSError:
            pass
    snap.lock_held = is_tick_locked(repo)
    return snap


# -- human-gated actions -------------------------------------------------------------


def _require_open_gate(repo: str | Path) -> None:
    if is_tick_locked(repo):
        raise FactoryTabError(
            "refused: .factory/tick.lock is held by an active tick — "
            "human-gated actions are blocked until it is released")


def _queue_path(repo: str | Path) -> Path:
    return Path(repo) / ".factory" / "queue_state.json"


def _load_queue(repo: str | Path) -> dict:
    raw = _read_json(_queue_path(repo))
    if not raw:
        raise FactoryTabError("queue_state.json missing or unreadable")
    if not isinstance(raw.get("rungs"), dict):
        raw["rungs"] = {}
    return raw


def register_escalation(repo: str | Path, ticket_rel: str,
                        rung_id: str | None = None) -> dict:
    """Register an unstaged escalation ticket (`esc_*.md` as emitted by
    stage_ticket()) as a DRAFT rung in queue_state.json. NEVER opens it.
    `ticket_rel` must resolve strictly under `<repo>/.factory/tickets/`."""
    _require_open_gate(repo)
    tickets = (Path(repo) / ".factory" / "tickets").resolve()
    rel = str(ticket_rel).strip()
    if rel.startswith("/") or ".." in Path(rel).parts:
        raise FactoryTabError(f"ticket path not confined to tickets/: {rel!r}")
    target = (Path(repo) / rel).resolve()
    if tickets not in target.parents:
        raise FactoryTabError(f"ticket path not confined to tickets/: {rel!r}")
    if not target.is_file():
        raise FactoryTabError(f"escalation ticket not found: {rel}")
    rid = rung_id or target.stem
    q = _load_queue(repo)
    if rid in q["rungs"]:
        raise FactoryTabError(f"rung '{rid}' already exists")
    q["rungs"][rid] = {
        "status": "DRAFT",                    # DRAFT. Never OPEN here.
        "title": target.stem,
        "ticket": str(Path(rel).as_posix()),
        "registered": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": "gui:register_escalation",
    }
    _atomic_write_json(_queue_path(repo), q)
    return q["rungs"][rid]


def set_rung_status(repo: str | Path, rung_id: str, new_status: str) -> dict:
    """Human promotion authority: only DRAFT <-> OPEN. IN_PROGRESS and
    LANDED are machine-owned and never mutable here."""
    _require_open_gate(repo)
    new_status = str(new_status).strip()
    if new_status not in ALLOWED_STATUSES:
        raise FactoryTabError(
            f"status must be one of {ALLOWED_STATUSES}, got {new_status!r}")
    q = _load_queue(repo)
    rung = q["rungs"].get(rung_id)
    if not isinstance(rung, dict):
        raise FactoryTabError(f"unknown rung: {rung_id}")
    cur = str(rung.get("status", ""))
    if cur not in ALLOWED_STATUSES:
        raise FactoryTabError(
            f"rung '{rung_id}' is {cur or 'unknown'} — only DRAFT <-> OPEN "
            f"transitions are permitted (IN_PROGRESS/LANDED are machine-owned)")
    rung["status"] = new_status
    _atomic_write_json(_queue_path(repo), q)
    return rung


# -- optional tick runner ---------------------------------------------------------------


def run_tick(tick_cmd: str, repo: str | Path, *, dry_run: bool = False,
             cancel: threading.Event | None = None,
             timeout_s: float = 120.0) -> dict:
    """Run the configured tick command as plain argv (never a shell).
    stdout/stderr go to temp FILES — no pipe deadlock. Enforces
    timeout_s, honors a cooperative cancel Event, and scrubs secrets and
    home paths from all returned output. Refuses empty commands and a
    held tick.lock; dry_run reports the argv without spawning anything."""
    _require_open_gate(repo)
    argv = shlex.split(str(tick_cmd))
    if not argv:
        raise FactoryTabError("no tick command configured")
    if dry_run:
        return {"rc": 0, "argv": argv, "stdout": "", "stderr": "",
                "dry_run": True}
    with tempfile.TemporaryFile() as out_f, \
         tempfile.TemporaryFile() as err_f:
        try:
            proc = Popen(argv, stdout=out_f, stderr=err_f,
                         cwd=str(repo), stdin=subprocess.DEVNULL)
        except OSError as exc:
            raise FactoryTabError(f"tick command failed to start: {exc}") \
                from exc
        deadline = time.monotonic() + max(0.1, float(timeout_s))
        try:
            while True:
                rc = proc.poll()
                if rc is not None:
                    break
                if cancel is not None and cancel.is_set():
                    proc.kill()
                    proc.wait(timeout=10)
                    raise FactoryTabError("tick cancelled")
                if time.monotonic() > deadline:
                    proc.kill()
                    proc.wait(timeout=10)
                    raise FactoryTabError(
                        f"tick timed out after {timeout_s:.0f}s and was killed")
                time.sleep(0.05)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
        out_f.seek(0)
        stdout = scrub_text(out_f.read().decode("utf-8", "replace"))
        err_f.seek(0)
        stderr = scrub_text(err_f.read().decode("utf-8", "replace"))
    return {"rc": rc, "argv": argv, "stdout": stdout.strip(),
            "stderr": stderr.strip(), "dry_run": False}
