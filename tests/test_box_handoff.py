"""Hash-pinned Track-B2 artifact handoff gates."""

from __future__ import annotations

import hashlib
import json

import pytest

from harness_first.pipeline.box_handoff import HandoffError, verify_handoff


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fixture(tmp_path):
    artifacts = tmp_path / "artifacts"
    repo = tmp_path / "repo"
    artifacts.mkdir()
    (repo / "src").mkdir(parents=True)
    atlas = b"png payload"
    receipt = json.dumps({"agree": 710, "nan": 0}).encode()
    source = b"kernel"
    (artifacts / "atlas.png").write_bytes(atlas)
    (artifacts / "step3.json").write_bytes(receipt)
    (repo / "src/kernel.wgsl").write_bytes(source)
    manifest = {
        "schema": "harness-first/box-handoff/v1",
        "files": {
            "atlas.png": {"bytes": len(atlas), "sha256": _sha(atlas)},
            "step3.json": {"bytes": len(receipt), "sha256": _sha(receipt)},
        },
        "sources": {
            "src/kernel.wgsl": {"sha256": _sha(source)},
        },
        "metrics": {
            "step3.json": {"agree": 710, "nan": 0},
        },
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))
    return artifacts, repo, manifest_path


def test_verify_handoff_checks_artifacts_sources_and_metrics(tmp_path):
    artifacts, repo, manifest = _fixture(tmp_path)
    result = verify_handoff(artifacts, manifest_path=manifest, repo_root=repo)
    assert result == {"files": 2, "sources": 1, "metrics": 2}


@pytest.mark.parametrize("mutation", ["bytes", "metrics", "missing"])
def test_verify_handoff_rejects_any_drift(tmp_path, mutation):
    artifacts, repo, manifest = _fixture(tmp_path)
    if mutation == "bytes":
        (artifacts / "atlas.png").write_bytes(b"changed")
    elif mutation == "metrics":
        (artifacts / "step3.json").write_text('{"agree": 709, "nan": 0}')
        data = json.loads(manifest.read_text())
        changed = (artifacts / "step3.json").read_bytes()
        data["files"]["step3.json"] = {"bytes": len(changed), "sha256": _sha(changed)}
        manifest.write_text(json.dumps(data))
    else:
        (artifacts / "atlas.png").unlink()
    with pytest.raises(HandoffError):
        verify_handoff(artifacts, manifest_path=manifest, repo_root=repo)
