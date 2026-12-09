"""Extension registry (Tier 2) — staged, activated, revocable, journaled.

Containment layers 1 + 4 applied to the extension lifecycle:
- stage(): hygiene + egress scans run BEFORE the code is written to disk;
  sha256 is pinned so what was scanned is provably what runs.
- activate(): explicit GO required — staged extensions are inert.
- invoke(): ACTIVE only, executed in the subprocess sandbox.
- revoke()/undo: every activation is journaled with undo; state is reversible.
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

from ..tier1.capabilities import CapabilityBroker
from ..tier1.events import EventLog
from .hygiene import EgressViolation, scan_extension_source, scan_text
from .journal import Journal
from .sandbox import SandboxResult, SubprocessSandbox


class ExtensionError(RuntimeError):
    pass


class ExtensionStatus(str, Enum):
    STAGED = "staged"
    ACTIVE = "active"
    REVOKED = "revoked"
    BLOCKED = "blocked"


@dataclass
class Extension:
    name: str
    path: Path
    sha256: str
    status: ExtensionStatus
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "path": str(self.path),
            "sha256": self.sha256,
            "status": self.status.value,
            "meta": self.meta,
        }


class ExtensionRegistry:
    def __init__(
        self,
        sandbox: SubprocessSandbox,
        journal: Journal | None = None,
        root_dir: str | Path | None = None,
        log: EventLog | None = None,
    ):
        self.sandbox = sandbox
        self.journal = journal or Journal()
        # identity check — an empty EventLog is falsy (defines __len__)
        self.log = log if log is not None else EventLog()
        self.root = Path(root_dir) if root_dir else sandbox.scratch / "extensions"
        self.root.mkdir(parents=True, exist_ok=True)
        self._extensions: dict[str, Extension] = {}

    # -- lifecycle -----------------------------------------------------------

    def stage(self, name: str, code: str, meta: dict[str, Any] | None = None) -> Extension:
        """Scan, then write to disk, then pin sha256. Bad code never lands."""
        if name in self._extensions and self._extensions[name].status is not ExtensionStatus.REVOKED:
            raise ExtensionError(f"extension '{name}' already staged/active")
        if not name.replace("_", "").isalnum():
            raise ExtensionError(f"invalid extension name: {name!r}")

        report, cleaned = scan_text(code)
        if report.bidi or report.zero_width:
            raise ExtensionError(
                f"hygiene: invisible control characters in source: {report.summary()}"
            )
        violations = scan_extension_source(cleaned)
        if violations:
            self.log.emit("extension.blocked", name=name, violations=[
                f"{v.pattern}@L{v.line_no}" for v in violations
            ])
            ext = Extension(
                name=name,
                path=self.root / f"{name}.rejected",
                sha256="",
                status=ExtensionStatus.BLOCKED,
                meta={"violations": [str(v) for v in violations], **(meta or {})},
            )
            self._extensions[name] = ext
            raise ExtensionError(
                f"egress scan rejected '{name}': "
                + "; ".join(str(v) for v in violations)
            )

        path = self.root / f"{name}.py"
        path.write_text(cleaned, encoding="utf-8")
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        ext = Extension(
            name=name, path=path, sha256=sha,
            status=ExtensionStatus.STAGED, meta=meta or {},
        )
        self._extensions[name] = ext
        self.log.emit("extension.staged", name=name, sha256=sha[:12])
        return ext

    def activate(self, name: str) -> Extension:
        ext = self._require(name)
        if ext.status is not ExtensionStatus.STAGED:
            raise ExtensionError(
                f"cannot activate '{name}' from status {ext.status.value}"
            )
        current = hashlib.sha256(ext.path.read_bytes()).hexdigest()
        if current != ext.sha256:
            raise ExtensionError(
                f"sha mismatch for '{name}': artifact changed since scan"
            )
        ext.status = ExtensionStatus.ACTIVE
        self.log.emit("extension.activated", name=name)
        self.journal.record(
            action="extension.activate",
            detail={"name": name},
            undo=lambda: self._set_status(name, ExtensionStatus.REVOKED),
        )
        return ext

    def invoke(
        self,
        name: str,
        entry: str = "run",
        arg: Any = None,
        tokens: list[str] | None = None,
        **sandbox_kwargs: Any,
    ) -> SandboxResult:
        ext = self._require(name)
        if ext.status is not ExtensionStatus.ACTIVE:
            raise ExtensionError(
                f"'{name}' is {ext.status.value}; only ACTIVE extensions run"
            )
        result = self.sandbox.run(
            ext.path, entry=entry, arg=arg, tokens=tokens, **sandbox_kwargs
        )
        self.log.emit("extension.invoked", name=name, ok=result.ok)
        return result

    def revoke(self, name: str) -> Extension:
        ext = self._require(name)
        ext.status = ExtensionStatus.REVOKED
        self.log.emit("extension.revoked", name=name)
        return ext

    def _set_status(self, name: str, status: ExtensionStatus) -> None:
        self._require(name).status = status

    def get(self, name: str) -> Extension:
        return self._require(name)

    def list(self) -> list[dict[str, Any]]:
        return [e.to_dict() for e in self._extensions.values()]

    def _require(self, name: str) -> Extension:
        if name not in self._extensions:
            raise ExtensionError(f"unknown extension: {name}")
        return self._extensions[name]
