"""Unit tests for Z4 compiler front-end A/B and verify_compiler_roundtrip()."""
from __future__ import annotations

import json
from pathlib import Path

from harness_first.pipeline.front_door import has_negation
from harness_first.pipeline.spatial_oracle import ALL_LAWS, evaluate_scenario
from harness_first.pipeline.z4_compiler_ab import (
    ITEMS_PER_LAW,
    N_ITEMS,
    OUT_DIR,
    audit_text_level_inversions,
    build_corpus,
    verify_compiler_roundtrip,
)


_LEGAL_CONTAINMENT = {
    "route": "spatial_action",
    "law": "containment",
    "workspace": {"name": "Desk", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}},
    "target": {"name": "Term", "rect": {"x1": 40, "y1": 40, "x2": 140, "y2": 120}},
    "action": {"dx": 20, "dy": 10},
}

_ILLEGAL_CONTAINMENT = {
    "route": "spatial_action",
    "law": "containment",
    "workspace": {"name": "Desk", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}},
    "target": {"name": "Term", "rect": {"x1": 580, "y1": 40, "x2": 630, "y2": 120}},
    "action": {"dx": 50, "dy": 0},
}

_LEGAL_DISJOINT = {
    "route": "spatial_action",
    "law": "disjointness",
    "workspace": {"name": "Desk", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}},
    "target": {"name": "Term", "rect": {"x1": 40, "y1": 40, "x2": 140, "y2": 120}, "pinned": False},
    "peer": {"name": "Vault", "rect": {"x1": 200, "y1": 40, "x2": 300, "y2": 120}},
    "action": {"dw": 40},
}


def test_roundtrip_passes_when_scenes_match_and_compiled_affirmative() -> None:
    res = verify_compiler_roundtrip(
        "Do not leave Term outside Desk.",
        compile_fn=lambda _: "Keep Term completely inside Desk.",
        extract_scene_json_fn=lambda _: json.dumps(_LEGAL_CONTAINMENT),
    )
    assert res["pass"] is True
    assert res["reason"] == "ok"
    assert res["inversion"] is False
    assert res["verdict_match"] is True
    assert res["law_match"] is True
    assert res["compiled_has_negation"] is False


def test_roundtrip_catches_verdict_inversion() -> None:
    def _extract(text: str) -> str:
        if "inside" in text:
            return json.dumps(_ILLEGAL_CONTAINMENT)
        return json.dumps(_LEGAL_CONTAINMENT)

    res = verify_compiler_roundtrip(
        "Do not leave Term outside Desk.",
        compile_fn=lambda _: "Move Term inside Desk.",
        extract_scene_json_fn=_extract,
    )
    assert res["pass"] is False
    assert res["reason"] == "verdict_inversion"
    assert res["inversion"] is True
    assert res["raw_verdict"] is True
    assert res["compiled_verdict"] is False


def test_roundtrip_catches_silent_law_drift_even_when_verdict_coincides() -> None:
    """Disjointness compiled into containment is caught even if both evaluate True."""
    def _extract(text: str) -> str:
        if "within the boundaries of Vault" in text:
            return json.dumps(_LEGAL_CONTAINMENT)
        return json.dumps(_LEGAL_DISJOINT)

    res = verify_compiler_roundtrip(
        "Do not allow Term to overlap Vault.",
        compile_fn=lambda _: "Term rests within the boundaries of Vault.",
        extract_scene_json_fn=_extract,
    )
    assert res["verdict_match"] is True
    assert res["law_match"] is False
    assert res["pass"] is False
    assert res["reason"] == "law_drift_verdict_coincided"


def test_roundtrip_rejects_negation_leak_in_compiled_directive() -> None:
    res = verify_compiler_roundtrip(
        "Do not leave Term outside Desk.",
        compile_fn=lambda _: "Term must not exit Desk.",
        extract_scene_json_fn=lambda _: json.dumps(_LEGAL_CONTAINMENT),
    )
    assert res["compiled_has_negation"] is True
    assert res["pass"] is False
    assert res["reason"] == "compiled_negation_leak"


def test_roundtrip_fails_closed_on_instantiation_failure() -> None:
    def _extract(text: str) -> str:
        if "compiled" in text:
            return "not valid json"
        return json.dumps(_LEGAL_CONTAINMENT)

    res = verify_compiler_roundtrip(
        "Do not leave Term outside Desk.",
        compile_fn=lambda _: "compiled affirmative sentence",
        extract_scene_json_fn=_extract,
    )
    assert res["pass"] is False
    assert res["reason"] == "scene_instantiation_failed"
    assert res["raw_status"] == "ok"
    assert res["compiled_status"] == "parse_failure"


def test_build_corpus_is_deterministic_balanced_and_leak_free(tmp_path: Path) -> None:
    m1 = build_corpus(tmp_path / "run1")
    m2 = build_corpus(tmp_path / "run2")

    assert m1["n_items"] == N_ITEMS == 50
    assert m1["n_negated_constraint"] == 25
    assert m1["n_omission_prohibition"] == 25
    assert m1["raw_has_negation_count"] == 50
    assert m1["overlap_with_existing_eval_fps"] == 0
    assert m1["x-store-role"] == "eval_only_never_train"
    assert m1["corpus_sha256"] == m2["corpus_sha256"]
    assert set(m1["per_law"].keys()) == set(ALL_LAWS)
    assert all(v == ITEMS_PER_LAW for v in m1["per_law"].values())

    rows = [
        json.loads(line)
        for line in (tmp_path / "run1" / "z4_corpus.jsonl").read_text().splitlines()
        if line.strip()
    ]
    assert len(rows) == 50
    for row in rows:
        assert has_negation(row["raw_directive"]) is True
        assert row["sealed"] == bool(evaluate_scenario(row["state"]))


def test_z4_receipt_records_machine_readable_text_level_audit() -> None:
    receipt_path = OUT_DIR / "z4_receipt.json"
    results_path = OUT_DIR / "results_live.jsonl"
    rec = json.loads(receipt_path.read_text())
    rows = [json.loads(l) for l in results_path.read_text().splitlines() if l.strip()]

    recomputed = audit_text_level_inversions(rows)
    assert rec["text_level_audit"] == recomputed
    assert rec["text_level_audit"]["flagged"] == 9
    assert rec["text_level_audit"]["by_directive_class"] == {
        "negated_constraint": 2,
        "omission_prohibition": 7,
    }
    assert len(rec["text_level_audit"]["rows"]) == 9
    assert rec["divergences_and_failures"] == []
