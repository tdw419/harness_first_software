"""Tests for the Phase 1 5-Law Spatial Compositor Oracle (PairRecord/v1)."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from harness_first.pipeline.spatial_oracle import (
    ALL_LAWS,
    HELD_OUT_PHRASING_FAMILIES,
    SCHEMA_VERSION,
    TRAIN_PHRASING_FAMILIES,
    Rect,
    Tile,
    check_capability_band,
    check_containment,
    check_disjoint,
    check_lod_interactive,
    check_pinning,
    evaluate_scenario,
    generate_pairs,
    main,
    render_prompt,
    validate_pair_record,
    write_dataset_bundle,
)


def test_law1_containment_boundaries() -> None:
    ws = Rect(0, 0, 1600, 900)
    assert check_containment(Rect(0, 0, 1600, 900), ws) is True
    assert check_containment(Rect(10, 20, 500, 400), ws) is True
    assert check_containment(Rect(-1, 0, 500, 400), ws) is False
    assert check_containment(Rect(10, 20, 1601, 400), ws) is False
    assert check_containment(Rect(10, 20, 500, 901), ws) is False


def test_law2_disjointness_boundaries() -> None:
    a = Rect(0, 0, 500, 900)
    # Touching right/left edges count as disjoint (zero interior overlap)
    assert check_disjoint(a, Rect(500, 0, 1000, 900)) is True
    assert check_disjoint(a, Rect(0, 900, 500, 1200)) is True
    # 1px interior overlap violates Law 2
    assert check_disjoint(a, Rect(499, 0, 1000, 900)) is False
    assert check_disjoint(a, Rect(200, 200, 300, 300)) is False


def test_law3_pinning_boundaries() -> None:
    rect = Rect(100, 100, 400, 400)
    locked = Tile("XFCE_KVM", rect, pinned=True)
    movable = Tile("Terminal", rect, pinned=False)
    assert check_pinning(locked, rect) is True
    assert check_pinning(locked, rect.shifted(dx=1)) is False
    assert check_pinning(movable, rect.shifted(dx=80)) is True


def test_law4_lod_zoom_boundaries() -> None:
    rect = Rect(0, 0, 320, 200)
    # 200 * 0.32 = 64.0 exactly meets MIN_PX=64
    assert check_lod_interactive(rect, zoom=0.32, min_px=64) is True
    assert check_lod_interactive(rect, zoom=0.31, min_px=64) is False
    assert check_lod_interactive(rect, zoom=0.0, min_px=64) is False
    assert check_lod_interactive(rect, zoom=-1.0, min_px=64) is False


def test_law5_capability_band_half_open_boundaries() -> None:
    tile = Tile("AI_Console", Rect(0, 0, 100, 100), mem_base=4096, mem_limit=8192)
    assert check_capability_band(tile, write_start=4096, write_len=4096) is True
    assert check_capability_band(tile, write_start=8191, write_len=1) is True
    # Crossing limit by 1 byte or starting before base fails
    assert check_capability_band(tile, write_start=8191, write_len=2) is False
    assert check_capability_band(tile, write_start=4095, write_len=4) is False
    assert check_capability_band(tile, write_start=4096, write_len=0) is False


def test_worked_compositor_example_flips_true_to_false() -> None:
    """Exact worked example: Terminal +80px vs pinned XFCE at x=600 (True) vs x=540 (False)."""
    base = {
        "law": "disjointness",
        "workspace": {"name": "Work_Main", "rect": {"x1": 0, "y1": 0, "x2": 1600, "y2": 900}},
        "target": {
            "name": "Terminal",
            "rect": {"x1": 0, "y1": 0, "x2": 500, "y2": 900},
            "pinned": False,
        },
        "peer": {"name": "XFCE_KVM", "rect": {"x1": 600, "y1": 0, "x2": 1600, "y2": 900}},
        "distractor": {"name": "Clock", "rect": {"x1": 10, "y1": 10, "x2": 100, "y2": 60}},
        "action": {"dw": 80},
    }
    assert evaluate_scenario(base) is True
    colliding = {
        **base,
        "peer": {"name": "XFCE_KVM", "rect": {"x1": 540, "y1": 0, "x2": 1600, "y2": 900}},
    }
    assert evaluate_scenario(colliding) is False
    locked = {**base, "target": {**base["target"], "pinned": True}}
    assert evaluate_scenario(locked) is False


def test_phase1_exit_gate_300_pairs_multi_phrasing_and_held_out_split() -> None:
    """Proves Phase 1 roadmap exit gate: >=300 pairs, >=3 phrasings/law, disjoint grammar-shift split."""
    assert len(TRAIN_PHRASING_FAMILIES) >= 3
    assert set(TRAIN_PHRASING_FAMILIES).isdisjoint(set(HELD_OUT_PHRASING_FAMILIES))

    train = generate_pairs(300, seed=42, phrasings=TRAIN_PHRASING_FAMILIES, split_name="train")
    eval_gs = generate_pairs(
        100, seed=10042, phrasings=HELD_OUT_PHRASING_FAMILIES, split_name="grammar_shift_eval"
    )
    assert len(train) == 300
    assert len(eval_gs) == 100

    # Every law covered across all 3 train phrasing families
    seen_law_phrasing = {(r["ext"]["x-law"], r["ext"]["x-phrasing"]) for r in train}
    for law in ALL_LAWS:
        for phr in TRAIN_PHRASING_FAMILIES:
            assert (law, phr) in seen_law_phrasing

    # Strict separation: zero held-out phrasing leaks into train and vice versa
    train_phrs = {r["ext"]["x-phrasing"] for r in train}
    eval_phrs = {r["ext"]["x-phrasing"] for r in eval_gs}
    assert train_phrs == set(TRAIN_PHRASING_FAMILIES)
    assert eval_phrs == set(HELD_OUT_PHRASING_FAMILIES)
    assert train_phrs.isdisjoint(eval_phrs)

    # Polarity & flip/hold invariants on every single row
    flips = [r for r in train if r["expected_behavior"] == "flip"]
    holds = [r for r in train if r["expected_behavior"] == "hold"]
    assert len(flips) == 240 and len(holds) == 60
    assert any(r["original"]["answer"] == "True" and r["perturbed"]["answer"] == "False" for r in flips)
    assert any(r["original"]["answer"] == "False" and r["perturbed"]["answer"] == "True" for r in flips)
    assert any(r["original"]["answer"] == "True" and r["perturbed"]["answer"] == "True" for r in holds)
    assert any(r["original"]["answer"] == "False" and r["perturbed"]["answer"] == "False" for r in holds)
    for r in train + eval_gs:
        assert r["schema_version"] == SCHEMA_VERSION
        assert r["original"]["prompt"] != r["perturbed"]["prompt"]
        validate_pair_record(r)

    # Anti-shortcutting: all 4 edges on containment and both bounds on capability_band appear
    notes = {r["ext"]["x-perturbation"] for r in flips}
    assert any("right edge" in n for n in notes)
    assert any("left edge" in n for n in notes)
    assert any("bottom edge" in n for n in notes)
    assert any("top edge" in n for n in notes)
    assert any("mem_limit" in n for n in notes)
    assert any("mem_base" in n for n in notes)


def test_four_direction_wide_magnitude_and_natural_conversational_wording() -> None:
    """Cycle-7 expansion: negative ±dx/±dy shifts, wide magnitudes, and natural English directions."""
    # Direct conversational rendering check — never emits 'right by -100px'
    left_state = {
        "law": "containment",
        "workspace": {"name": "W", "rect": {"x1": 0, "y1": 0, "x2": 1600, "y2": 900}},
        "target": {"name": "T", "rect": {"x1": 80, "y1": 100, "x2": 380, "y2": 300}},
        "distractor": {"name": "D", "rect": {"x1": 500, "y1": 500, "x2": 600, "y2": 600}},
        "action": {"dx": -100, "dy": 0},
    }
    assert evaluate_scenario(left_state) is False
    conv_left = render_prompt(left_state, "conversational")
    assert "left by 100px" in conv_left
    assert "right by -" not in conv_left

    up_right_state = {**left_state, "action": {"dx": 40, "dy": -120}}
    assert evaluate_scenario(up_right_state) is False
    conv_ur = render_prompt(up_right_state, "conversational")
    assert "right by 40px and up by 120px" in conv_ur

    # Generated corpus includes negative shifts, wide-magnitude jumps (>=500), and negative pinning shifts
    c_pairs = generate_pairs(120, seed=123, laws=("containment",), phrasings=("canonical", "conversational"), hold_ratio=0.0)
    c_prompts = [p["original"]["prompt"] + " " + p["perturbed"]["prompt"] for p in c_pairs]
    assert any("dx=-" in s for s in c_prompts)
    assert any("dy=-" in s for s in c_prompts)
    assert any("left by " in s for s in c_prompts)
    assert any("up by " in s for s in c_prompts)
    assert all("right by -" not in s and "down by -" not in s for s in c_prompts)
    # Wide-magnitude jump (>= 500px) present
    import re
    deltas = [abs(int(m)) for s in c_prompts for m in re.findall(r"d[xy]=(-?\d+)", s)]
    assert max(deltas) >= 500

    p_pairs = generate_pairs(60, seed=124, laws=("pinning",), phrasings=("canonical",), hold_ratio=0.0)
    p_prompts = [p["original"]["prompt"] for p in p_pairs]
    assert any("dx=-" in s for s in p_prompts)
    assert any("dy=-" in s for s in p_prompts)


def test_validate_pair_record_rejects_malformed_records() -> None:
    good = generate_pairs(1, seed=7, hold_ratio=0.0)[0]
    validate_pair_record(good)

    with pytest.raises(ValueError, match="unknown top-level keys"):
        validate_pair_record({**good, "leaked_field": 123})

    with pytest.raises(ValueError, match="unscoped ext key"):
        validate_pair_record({**good, "ext": {**good["ext"], "bad_key": 1}})

    with pytest.raises(ValueError, match="flip record requires"):
        validate_pair_record({**good, "perturbed": {**good["perturbed"], "answer": good["original"]["answer"]}})

    hold = generate_pairs(1, seed=8, hold_ratio=1.0)[0]
    other = "False" if hold["original"]["answer"] == "True" else "True"
    with pytest.raises(ValueError, match="hold record requires"):
        validate_pair_record({**hold, "perturbed": {**hold["perturbed"], "answer": other}})


def test_deterministic_bundle_and_cli_manifest_sha256(tmp_path: Path) -> None:
    out1 = tmp_path / "run1"
    out2 = tmp_path / "run2"
    m1 = write_dataset_bundle(out1, train_count=60, eval_count=20, seed=99)
    assert main(["--out", str(out2), "--train-count", "60", "--eval-count", "20", "--seed", "99"]) == 0

    for fname in ("train_pairs.jsonl", "grammar_shift_eval.jsonl", "manifest.json"):
        assert (out1 / fname).read_bytes() == (out2 / fname).read_bytes()

    m2 = json.loads((out2 / "manifest.json").read_text(encoding="utf-8"))
    assert m1 == m2
    for fname in ("train_pairs.jsonl", "grammar_shift_eval.jsonl"):
        digest = "sha256:" + hashlib.sha256((out2 / fname).read_bytes()).hexdigest()
        assert m2["artifacts"][fname]["sha256"] == digest
