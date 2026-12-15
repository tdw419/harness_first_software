"""Verify the hash-pinned Track-B2 artifact handoff before a GeOS mount."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Sequence


class HandoffError(ValueError):
    """The handoff is incomplete or differs from its measured receipt."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError as exc:
        raise HandoffError(f"cannot read {path}: {exc}") from None
    return digest.hexdigest()


def _json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise HandoffError(f"invalid JSON {path}: {exc}") from None
    if not isinstance(value, dict):
        raise HandoffError(f"expected JSON object in {path}")
    return value


def _verify_file(path: Path, expected: dict[str, Any]) -> None:
    if not path.is_file():
        raise HandoffError(f"missing handoff file: {path}")
    size = path.stat().st_size
    if size != expected.get("bytes", size):
        raise HandoffError(
            f"size mismatch for {path.name}: expected {expected['bytes']}, got {size}"
        )
    actual = _sha256(path)
    if actual != expected.get("sha256"):
        raise HandoffError(
            f"sha256 mismatch for {path.name}: expected {expected.get('sha256')}, got {actual}"
        )


def verify_handoff(
    artifact_dir: Path,
    *,
    manifest_path: Path | None = None,
    repo_root: Path | None = None,
) -> dict[str, int]:
    """Verify artifact bytes, source pins, and receipt metrics exactly."""
    root = (repo_root or Path(__file__).resolve().parents[3]).resolve()
    manifest = manifest_path or root / "docs" / "box_substrate_handoff.json"
    spec = _json(manifest)
    if spec.get("schema") != "harness-first/box-handoff/v1":
        raise HandoffError(f"unsupported handoff schema: {spec.get('schema')!r}")

    artifacts = artifact_dir.resolve()
    files = spec.get("files")
    sources = spec.get("sources")
    metrics = spec.get("metrics", {})
    if not isinstance(files, dict) or not isinstance(sources, dict):
        raise HandoffError("manifest files and sources must be objects")
    for name, expected in files.items():
        if Path(name).name != name or not isinstance(expected, dict):
            raise HandoffError(f"unsafe artifact manifest entry: {name!r}")
        _verify_file(artifacts / name, expected)
    for relative, expected in sources.items():
        path = Path(relative)
        if path.is_absolute() or ".." in path.parts or not isinstance(expected, dict):
            raise HandoffError(f"unsafe source manifest entry: {relative!r}")
        source = root / path
        if not source.is_file():
            raise HandoffError(f"missing pinned source: {relative}")
        actual = _sha256(source)
        if actual != expected.get("sha256"):
            raise HandoffError(
                f"source sha256 mismatch for {relative}: expected {expected.get('sha256')}, got {actual}"
            )

    checked_metrics = 0
    if not isinstance(metrics, dict):
        raise HandoffError("manifest metrics must be an object")
    for name, expected_fields in metrics.items():
        if name not in files or not isinstance(expected_fields, dict):
            raise HandoffError(f"invalid metric manifest entry: {name!r}")
        actual_fields = _json(artifacts / name)
        for field, expected in expected_fields.items():
            if actual_fields.get(field) != expected:
                raise HandoffError(
                    f"metric mismatch {name}:{field}: expected {expected!r}, "
                    f"got {actual_fields.get(field)!r}"
                )
            checked_metrics += 1
    return {"files": len(files), "sources": len(sources), "metrics": checked_metrics}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("artifact_dir", type=Path)
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args(argv)
    result = verify_handoff(args.artifact_dir, manifest_path=args.manifest)
    print(
        f"box handoff verified: {result['files']} files, "
        f"{result['sources']} sources, {result['metrics']} metrics"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
