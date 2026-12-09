"""Extension registry (Tier 2) — staged, activated, revocable, journaled.

Containment layers 1 + 4 applied to the extension lifecycle:
- stage(): hygiene + AST egress scans run BEFORE the code is written to disk;
  sha256 is pinned so what was scanned is provably what runs. Homoglyphs are
  surfaced in metadata and logged.
- activate(): explicit GO required — staged extensions are inert.
- invoke(): ACTIVE only, sha256 re-verified before execution and inside the
  sandbox runner before loading.
- revoke()/undo: staging, activation, and revocation are journaled with
  declarative records; undo restores prior state, removes staged files, and
  emits an audit event (including across process restarts).
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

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
        # Identity checks — empty Journal / EventLog are falsy (define __len__)
        self.journal = journal if journal is not None else Journal()
        self.log = log if log is not None else EventLog()
        self.root = Path(root_dir) if root_dir else sandbox.scratch / "extensions"
        self.root.mkdir(parents=True, exist_ok=True)
        self._extensions: dict[str, Extension] = {}

        self.journal.register_handler("extension.stage", self._undo_stage)
        self.journal.register_handler("extension.activate", self._undo_activate)
        self.journal.register_handler("extension.revoke", self._undo_revoke)
        self._replay_journal()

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

        ext_meta = dict(meta or {})
        if report.homoglyphs:
            homoglyphs_info = [{"pos": p, "char": c} for p, c in report.homoglyphs]
            ext_meta["homoglyphs"] = homoglyphs_info
            self.log.emit("extension.homoglyphs", name=name, homoglyphs=homoglyphs_info)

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
                meta={"violations": [str(v) for v in violations], **ext_meta},
            )
            self._extensions[name] = ext
            raise ExtensionError(
                f"egress scan rejected '{name}': "
                + "; ".join(str(v) for v in violations)
            )

        prev = self._extensions.get(name)
        path = self.root / f"{name}.py"
        path.write_text(cleaned, encoding="utf-8")
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        ext = Extension(
            name=name, path=path, sha256=sha,
            status=ExtensionStatus.STAGED, meta=ext_meta,
        )
        self._extensions[name] = ext
        self.log.emit("extension.staged", name=name, sha256=sha[:12])
        self.journal.record(
            action="extension.stage",
            detail={
                "name": name,
                "path": str(path),
                "sha256": sha,
                "meta": ext_meta,
                "prev_status": prev.status.value if prev is not None else None,
                "prev_path": str(prev.path) if prev is not None else None,
                "prev_sha256": prev.sha256 if prev is not None else None,
                "prev_meta": dict(prev.meta) if prev is not None else None,
            },
        )
        return ext

    def activate(self, name: str) -> Extension:
        ext = self._require(name)
        if ext.status is not ExtensionStatus.STAGED:
            raise ExtensionError(
                f"cannot activate '{name}' from status {ext.status.value}"
            )
        self._verify_sha(ext)
        prev_status = ext.status
        ext.status = ExtensionStatus.ACTIVE
        self.log.emit("extension.activated", name=name)
        self.journal.record(
            action="extension.activate",
            detail={
                "name": name,
                "prev_status": prev_status.value,
                "path": str(ext.path),
                "sha256": ext.sha256,
            },
        )
        return ext

    def invoke(
        self,
        name: str,
        entry: str = "run",
        arg: Any = None,
        **sandbox_kwargs: Any,
    ) -> SandboxResult:
        ext = self._require(name)
        if ext.status is not ExtensionStatus.ACTIVE:
            raise ExtensionError(
                f"'{name}' is {ext.status.value}; only ACTIVE extensions run"
            )
        self._verify_sha(ext)
        result = self.sandbox.run(
            ext.path,
            entry=entry,
            arg=arg,
            expected_sha256=ext.sha256,
            **sandbox_kwargs,
        )
        self.log.emit("extension.invoked", name=name, ok=result.ok)
        return result

    def revoke(self, name: str) -> Extension:
        ext = self._require(name)
        prev_status = ext.status
        ext.status = ExtensionStatus.REVOKED
        self.log.emit("extension.revoked", name=name)
        self.journal.record(
            action="extension.revoke",
            detail={
                "name": name,
                "prev_status": prev_status.value,
                "path": str(ext.path),
                "sha256": ext.sha256,
            },
        )
        return ext

    def _verify_sha(self, ext: Extension) -> None:
        if not ext.path.exists():
            self.log.emit(
                "extension.tampered",
                name=ext.name,
                expected=ext.sha256[:12],
                actual="missing",
            )
            raise ExtensionError(
                f"sha mismatch for '{ext.name}': artifact missing on disk"
            )
        current = hashlib.sha256(ext.path.read_bytes()).hexdigest()
        if current != ext.sha256:
            self.log.emit(
                "extension.tampered",
                name=ext.name,
                expected=ext.sha256[:12],
                actual=current[:12],
            )
            raise ExtensionError(
                f"sha mismatch for '{ext.name}': artifact changed since scan"
            )

    # -- journal replay & declarative undo handlers -------------------------

    def _replay_journal(self) -> None:
        for entry in self.journal.entries():
            d = entry.detail
            name = d.get("name")
            if not name:
                continue
            if entry.action == "extension.stage":
                self._extensions[name] = Extension(
                    name=name,
                    path=Path(d["path"]),
                    sha256=str(d.get("sha256", "")),
                    status=ExtensionStatus.STAGED,
                    meta=dict(d.get("meta") or {}),
                )
            elif entry.action == "extension.activate":
                if name in self._extensions:
                    self._extensions[name].status = ExtensionStatus.ACTIVE
                else:
                    self._extensions[name] = Extension(
                        name=name,
                        path=Path(d["path"]),
                        sha256=str(d.get("sha256", "")),
                        status=ExtensionStatus.ACTIVE,
                    )
            elif entry.action == "extension.revoke":
                if name in self._extensions:
                    self._extensions[name].status = ExtensionStatus.REVOKED

    def _undo_activate(self, detail: dict[str, Any]) -> None:
        name = detail["name"]
        prev_status = ExtensionStatus(
            detail.get("prev_status", ExtensionStatus.STAGED.value)
        )
        if name in self._extensions:
            self._extensions[name].status = prev_status
        self.log.emit(
            "extension.undo",
            action="extension.activate",
            name=name,
            restored_status=prev_status.value,
        )

    def _undo_stage(self, detail: dict[str, Any]) -> None:
        name = detail["name"]
        path = Path(detail["path"])
        removed_file = False
        if path.exists():
            path.unlink()
            removed_file = True
        prev_status = detail.get("prev_status")
        if prev_status is None:
            self._extensions.pop(name, None)
        else:
            self._extensions[name] = Extension(
                name=name,
                path=Path(detail["prev_path"]),
                sha256=str(detail.get("prev_sha256", "")),
                status=ExtensionStatus(prev_status),
                meta=dict(detail.get("prev_meta") or {}),
            )
        self.log.emit(
            "extension.undo",
            action="extension.stage",
            name=name,
            restored_status=prev_status,
            removed_file=removed_file,
        )

    def _undo_revoke(self, detail: dict[str, Any]) -> None:
        name = detail["name"]
        prev_status = ExtensionStatus(
            detail.get("prev_status", ExtensionStatus.STAGED.value)
        )
        if name in self._extensions:
            self._extensions[name].status = prev_status
        self.log.emit(
            "extension.undo",
            action="extension.revoke",
            name=name,
            restored_status=prev_status.value,
        )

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
