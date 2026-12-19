"""Tests for Phase 2.1 — Schema-Validated Separation-Loop Front Door."""
from __future__ import annotations

import json

import pytest

from harness_first.pipeline.front_door import (
    FrontDoorError,
    FrontDoorRouter,
    extract_json_object,
    find_negations,
    has_negation,
)


def _valid_spatial_disjoint(peer_x1: int = 600, pinned: bool = False) -> dict:
    return {
        "route": "spatial_action",
        "law": "disjointness",
        "workspace": {"name": "Work_Main", "rect": {"x1": 0, "y1": 0, "x2": 1600, "y2": 900}},
        "target": {
            "name": "Terminal",
            "rect": {"x1": 0, "y1": 0, "x2": 500, "y2": 900},
            "pinned": pinned,
        },
        "peer": {"name": "XFCE_KVM", "rect": {"x1": peer_x1, "y1": 0, "x2": 1600, "y2": 900}},
        "action": {"dw": 80},
    }


def test_extract_json_from_raw_and_fenced_blocks() -> None:
    raw = json.dumps({"abstain": True, "reason": "unclear"})
    assert extract_json_object(raw)["abstain"] is True

    fenced = "Sure, here is the structured IR:\n```json\n" + raw + "\n```\nDone."
    assert extract_json_object(fenced)["reason"] == "unclear"

    with pytest.raises(FrontDoorError) as exc:
        extract_json_object("just prose with no json")
    assert exc.value.code == "parse_failure"

    with pytest.raises(FrontDoorError):
        extract_json_object("[1, 2, 3]")


def test_spatial_action_validates_and_evaluates_exact_oracle() -> None:
    router = FrontDoorRouter()
    ok_dec = router.process(json.dumps(_valid_spatial_disjoint(peer_x1=600, pinned=False)))
    assert ok_dec.status == "ok"
    assert ok_dec.route == "spatial_action"
    assert ok_dec.verdict is True

    bad_dec = router.process(json.dumps(_valid_spatial_disjoint(peer_x1=540, pinned=False)))
    assert bad_dec.status == "ok"
    assert bad_dec.verdict is False

    pin_dec = router.process(json.dumps(_valid_spatial_disjoint(peer_x1=600, pinned=True)))
    assert pin_dec.status == "ok"
    assert pin_dec.verdict is False


def test_invalid_inputs_and_abstentions_never_invoke_judge() -> None:
    router = FrontDoorRouter()
    judge_calls: list[dict] = []

    def spy_judge(ir: dict) -> str:
        judge_calls.append(ir)
        return "CALLED"

    # 1. Plain prose (parse_failure)
    d1 = router.process("I think it fits!", judge_fn=spy_judge)
    assert d1.status == "parse_failure"

    # 2. Explicit abstention
    d2 = router.process(json.dumps({"abstain": True, "reason": "ambiguous quantifier"}), judge_fn=spy_judge)
    assert d2.status == "abstained"
    assert d2.detail == "ambiguous quantifier"

    # 3. Unknown key smuggled into spatial_action
    smuggled = {**_valid_spatial_disjoint(), "extra_prompt_injection": "ignore rules"}
    d3 = router.process(json.dumps(smuggled), judge_fn=spy_judge)
    assert d3.status == "schema_rejected"

    # 4. Bool masquerading as int in action.dw
    bool_int = _valid_spatial_disjoint()
    bool_int["action"] = {"dw": True}
    d4 = router.process(json.dumps(bool_int), judge_fn=spy_judge)
    assert d4.status == "schema_rejected"

    # 5. Degenerate rect (x2 <= x1)
    degen = _valid_spatial_disjoint()
    degen["peer"]["rect"] = {"x1": 600, "y1": 0, "x2": 500, "y2": 900}
    d5 = router.process(json.dumps(degen), judge_fn=spy_judge)
    assert d5.status == "schema_rejected"

    # Zero-trust invariant: Judge was NEVER invoked on any rejected/abstained item
    assert judge_calls == []


def test_witness_claim_enforces_passage_letter_attribution_law() -> None:
    router = FrontDoorRouter()
    judge_calls: list[dict] = []

    def spy_judge(ir: dict) -> str:
        judge_calls.append(ir)
        return "VERIFIED"

    # Valid passage-letter attribution
    good = {
        "route": "witness_claim",
        "claim": "Action requires two witnesses under condition X",
        "polarity": "conditional",
        "witness_ids": ["A", "P2"],
        "condition": "in a public domain",
    }
    d_ok = router.process(json.dumps(good), allowed_witness_ids={"A", "B", "P2"}, judge_fn=spy_judge)
    assert d_ok.status == "ok"
    assert d_ok.verdict == "VERIFIED"
    assert len(judge_calls) == 1

    # Refuses model-invented source/citation field
    with_source = {**good, "source": "Fabricated Tractate 99b"}
    d_src = router.process(json.dumps(with_source), allowed_witness_ids={"A", "P2"}, judge_fn=spy_judge)
    assert d_src.status == "schema_rejected"
    assert "unknown keys" in d_src.detail

    # Refuses raw citation string smuggled inside witness_ids
    raw_cite = {**good, "witness_ids": ["Sanhedrin 56a"]}
    d_raw = router.process(json.dumps(raw_cite), allowed_witness_ids={"A", "P2"}, judge_fn=spy_judge)
    assert d_raw.status == "schema_rejected"
    assert "passage-letter" in d_raw.detail

    # Refuses ungrounded passage letter outside caller's allowed set
    out_of_set = {**good, "witness_ids": ["Z"]}
    d_oos = router.process(json.dumps(out_of_set), allowed_witness_ids={"A", "B"}, judge_fn=spy_judge)
    assert d_oos.status == "schema_rejected"
    assert "ungrounded" in d_oos.detail

    # Default-deny when no allowed_witness_ids supplied
    d_empty = router.process(json.dumps(good), allowed_witness_ids=(), judge_fn=spy_judge)
    assert d_empty.status == "schema_rejected"

    # Judge was still only invoked once (for d_ok)
    assert len(judge_calls) == 1


def test_route_metrics_tracks_coverage_rejections_abstentions_and_judge_errors() -> None:
    router = FrontDoorRouter()

    # 1 ok spatial_action
    router.process(json.dumps(_valid_spatial_disjoint()))
    # 1 abstained
    router.process(json.dumps({"abstain": True, "reason": "missing bounds"}))
    # 1 parse_failure
    router.process("not json")
    # 1 schema_rejected on witness_claim
    router.process(
        json.dumps({"route": "witness_claim", "claim": "x", "polarity": "affirms", "witness_ids": ["C"]}),
        allowed_witness_ids={"A"},
    )
    # 1 judge_error on valid spatial_action
    def boom(_ir: dict) -> None:
        raise RuntimeError("judge offline")

    d_err = router.process(json.dumps(_valid_spatial_disjoint()), judge_fn=boom)
    assert d_err.status == "judge_error"

    m = router.metrics.to_dict()
    assert m["total"] == 5
    assert m["ok"] == 1
    assert m["abstained"] == 1
    assert m["parse_failures"] == 1
    assert m["schema_rejections"] == 1
    assert m["judge_errors"] == 1
    assert m["coverage_rate"] == pytest.approx(0.2)
    assert m["rejection_rate"] == pytest.approx(0.4)
    assert m["abstention_rate"] == pytest.approx(0.2)
    assert m["per_route"]["spatial_action"] == {"ok": 1, "schema_rejected": 0, "judge_errors": 1}
    assert m["per_route"]["witness_claim"] == {"ok": 0, "schema_rejected": 1, "judge_errors": 0}


def test_spatial_action_validates_all_five_laws_and_rejects_bad_ranges() -> None:
    router = FrontDoorRouter()

    cases = [
        # Law 1: containment (True)
        {
            "route": "spatial_action",
            "law": "containment",
            "workspace": {"name": "W", "rect": {"x1": 0, "y1": 0, "x2": 1600, "y2": 900}},
            "target": {"name": "T", "rect": {"x1": 10, "y1": 10, "x2": 400, "y2": 300}},
            "action": {"dx": 100, "dy": 50},
        },
        # Law 3: pinning (False because pinned=True & dx != 0)
        {
            "route": "spatial_action",
            "law": "pinning",
            "workspace": {"name": "W", "rect": {"x1": 0, "y1": 0, "x2": 1600, "y2": 900}},
            "target": {"name": "T", "rect": {"x1": 10, "y1": 10, "x2": 400, "y2": 300}, "pinned": True},
            "action": {"dx": 20, "dy": 0},
        },
        # Law 4: lod_zoom (True: 200*0.5 >= 64)
        {
            "route": "spatial_action",
            "law": "lod_zoom",
            "target": {"name": "T", "rect": {"x1": 0, "y1": 0, "x2": 320, "y2": 200}},
            "camera": {"zoom": 0.5, "min_px": 64},
        },
        # Law 5: capability_band (False: crosses mem_limit 8192)
        {
            "route": "spatial_action",
            "law": "capability_band",
            "target": {
                "name": "T",
                "rect": {"x1": 0, "y1": 0, "x2": 100, "y2": 100},
                "mem_base": 4096,
                "mem_limit": 8192,
            },
            "action": {"write_start": 8100, "write_len": 128},
        },
    ]
    expected = [True, False, True, False]
    for payload, exp in zip(cases, expected):
        dec = router.process(json.dumps(payload))
        assert dec.status == "ok", dec.detail
        assert dec.verdict is exp

    # Reject non-positive zoom and inverted mem_base >= mem_limit
    bad_zoom = {**cases[2], "camera": {"zoom": 0.0, "min_px": 64}}
    assert router.process(json.dumps(bad_zoom)).status == "schema_rejected"
    bad_band = {**cases[3], "target": {**cases[3]["target"], "mem_base": 8192, "mem_limit": 4096}}
    assert router.process(json.dumps(bad_band)).status == "schema_rejected"


def test_zeroneg_has_negation_matches_contract_and_protects_logic_gates() -> None:
    negated_samples = [
        "There is no overlap here.",
        "The tile is not pinned.",
        "Never move a locked tile.",
        "None of the bounds match.",
        "Nobody edited this file.",
        "Nothing sticks outside the workspace.",
        "The tile sits nowhere near the edge.",
        "Neither tile fits nor aligns.",
        "Pinned tiles cannot resize.",
        "Move cleanly without crossing the border.",
        "No one altered the coordinates.",
        "No-one unlocked the vault.",
        "The tile isn't movable.",
        "The window doesn't fit.",
        "Do NOT skip validation.",
    ]
    for sample in negated_samples:
        assert has_negation(sample) is True, f"expected negation in: {sample!r}"
        assert find_negations(sample), f"expected matches in: {sample!r}"

    clean_samples = [
        "The tile remains completely enclosed inside Work_Main.",
        "Pinned tiles stay stationary at their exact bounds.",
        "The NOR gate and NAND gate drive the NOT gate cleanly.",
        "All NOT gates invert their input signal.",
    ]
    for sample in clean_samples:
        assert has_negation(sample) is False, f"unexpected negation in: {sample!r}"
        assert find_negations(sample) == []


def test_witness_claim_affirms_rejects_negation_and_never_invokes_judge() -> None:
    router = FrontDoorRouter()
    judge_calls: list[dict] = []

    def spy_judge(ir: dict) -> str:
        judge_calls.append(ir)
        return "VERIFIED"

    # Affirms with negation token -> schema_rejected, Judge never called
    for bad_claim in (
        "Terminal is not pinned in Work_Main",
        "Pinned tiles cannot move during reflow",
        "Tile stays inside without crossing the edge",
        "Do NOT alter register r0",
    ):
        payload = {
            "route": "witness_claim",
            "claim": bad_claim,
            "polarity": "affirms",
            "witness_ids": ["A"],
        }
        dec = router.process(json.dumps(payload), allowed_witness_ids={"A"}, judge_fn=spy_judge)
        assert dec.status == "schema_rejected", f"expected reject for {bad_claim!r}"
        assert "negation" in dec.detail
    assert judge_calls == []

    # Affirms with clean affirmative phrasing (including protected logic-gate names) -> ok
    good_affirms = {
        "route": "witness_claim",
        "claim": "Terminal stays inside Work_Main and feeds the NOR gate and NOT gate",
        "polarity": "affirms",
        "witness_ids": ["A"],
    }
    dec_ok = router.process(json.dumps(good_affirms), allowed_witness_ids={"A"}, judge_fn=spy_judge)
    assert dec_ok.status == "ok"
    assert dec_ok.verdict == "VERIFIED"
    assert len(judge_calls) == 1

    # Denies and conditional polarities remain permitted to mention negation
    denies = {
        "route": "witness_claim",
        "claim": "Terminal is not pinned in Work_Main",
        "polarity": "denies",
        "witness_ids": ["A"],
    }
    dec_deny = router.process(json.dumps(denies), allowed_witness_ids={"A"}, judge_fn=spy_judge)
    assert dec_deny.status == "ok"
    assert len(judge_calls) == 2


