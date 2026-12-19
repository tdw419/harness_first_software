"""Z2 — reset-vs-scold affirmative repair: unit tests.

Property under test: every constraint set produced by
``build_affirmative_repair`` (a) passes the ZeroNeg negation scan line-by-line,
(b) is deterministic, and (c) for law denials, the repaired action encoded in
the constraints re-evaluates oracle-legal through ``evaluate_scenario``.
"""
from __future__ import annotations

import json
import re

import pytest

from harness_first.pipeline.front_door import (
    AffirmativeRepair,
    FrontDoorDecision,
    FrontDoorRouter,
    _assert_affirmative,
    build_affirmative_repair,
    has_negation,
)
from harness_first.pipeline.spatial_oracle import evaluate_scenario


def _deny_ir() -> dict:
    """A containment action whose shift pushes the target outside the workspace."""
    return {
        "route": "spatial_action",
        "law": "containment",
        "workspace": {"name": "Desk", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}},
        "target": {"name": "Terminal", "rect": {"x1": 560, "y1": 100, "x2": 620, "y2": 160}},
        "action": {"dx": 50, "dy": 0},
    }


def _repair_for_ir(ir: dict) -> AffirmativeRepair:
    decision = FrontDoorDecision(
        status="ok", route="spatial_action", ir=ir, verdict=False
    )
    repair = build_affirmative_repair(decision, original_request="move the tile")
    assert repair is not None
    return repair


def test_parse_failure_repair_is_affirmative_envelope() -> None:
    decision = FrontDoorDecision(
        status="parse_failure", error_code="parse_failure", detail="malformed JSON"
    )
    repair = build_affirmative_repair(decision)
    assert repair is not None and repair.mode == "reset_single_turn"
    assert repair.constraints
    for line in repair.constraints:
        assert has_negation(line) is False, line


def test_schema_rejected_repair_includes_law_envelope() -> None:
    decision = FrontDoorDecision(
        status="schema_rejected",
        error_code="schema_rejected",
        detail="spatial_action[disjointness]: unknown keys not permitted: ['foo']",
    )
    repair = build_affirmative_repair(decision)
    assert repair is not None
    joined = "\n".join(repair.constraints)
    assert "dw" in joined and "pinned" in joined and "peer" in joined
    for line in repair.constraints:
        assert has_negation(line) is False, line


def test_law_denials_return_repair_and_ok_true_returns_none() -> None:
    ir = _deny_ir()
    assert build_affirmative_repair(
        FrontDoorDecision(status="ok", route="spatial_action", ir=ir, verdict=False)
    )
    assert build_affirmative_repair(
        FrontDoorDecision(status="ok", route="spatial_action", ir=ir, verdict=True)
    ) is None
    assert build_affirmative_repair(FrontDoorDecision(status="abstained")) is None


@pytest.mark.parametrize(
    "ir",
    [
        # containment: shift exits the workspace on the right
        {
            "route": "spatial_action",
            "law": "containment",
            "workspace": {"name": "Desk", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}},
            "target": {"name": "Terminal", "rect": {"x1": 560, "y1": 100, "x2": 620, "y2": 160}},
            "action": {"dx": 50, "dy": 0},
        },
        # disjointness: growth collides with the peer
        {
            "route": "spatial_action",
            "law": "disjointness",
            "workspace": {"name": "Desk", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}},
            "target": {"name": "Panel", "rect": {"x1": 40, "y1": 40, "x2": 120, "y2": 120}, "pinned": False},
            "peer": {"name": "Vault", "rect": {"x1": 160, "y1": 40, "x2": 280, "y2": 120}},
            "action": {"dw": 200},
        },
        # pinning: pinned tile is moved
        {
            "route": "spatial_action",
            "law": "pinning",
            "workspace": {"name": "Desk", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}},
            "target": {"name": "Vault", "rect": {"x1": 300, "y1": 200, "x2": 380, "y2": 260}, "pinned": True},
            "action": {"dx": 10, "dy": 10},
        },
        # lod_zoom: projection below the legibility floor
        {
            "route": "spatial_action",
            "law": "lod_zoom",
            "target": {"name": "Icon", "rect": {"x1": 0, "y1": 0, "x2": 20, "y2": 12}},
            "camera": {"zoom": 1.0, "min_px": 64},
        },
        # capability_band: write starts before the band
        {
            "route": "spatial_action",
            "law": "capability_band",
            "target": {
                "name": "Log",
                "rect": {"x1": 0, "y1": 0, "x2": 100, "y2": 50},
                "mem_base": 512,
                "mem_limit": 1024,
            },
            "action": {"write_start": 500, "write_len": 64},
        },
    ],
)
def test_repaired_action_reevaluates_oracle_legal(ir: dict) -> None:
    """The strongest Z2 property: the constraint-encoded repair is oracle-legal."""
    repair = _repair_for_ir(ir)
    for line in repair.constraints:
        assert has_negation(line) is False, line
    repaired = _repaired_ir(ir, repair)
    assert evaluate_scenario(repaired) is True, repaired


def _repaired_ir(ir: dict, repair: AffirmativeRepair) -> dict:
    """Extract the repaired action from the constraints and rebuild the IR."""
    law = ir["law"]
    out = json.loads(json.dumps(ir))  # deep copy
    joined = "\n".join(repair.constraints)
    if law == "containment":
        m = re.search(r'action: \{"dx": (-?\d+), "dy": (-?\d+)\}', joined)
        assert m is not None
        out["action"] = {"dx": int(m.group(1)), "dy": int(m.group(2))}
    elif law == "disjointness":
        m = re.search(r'action: \{"dw": (\d+)\}', joined)
        assert m is not None
        out["action"] = {"dw": int(m.group(1))}
    elif law == "pinning":
        out["action"] = {"dx": 0, "dy": 0}
    elif law == "lod_zoom":
        m = re.search(r'camera: \{"zoom": ([0-9.]+), "min_px": (\d+)\}', joined)
        assert m is not None
        out["camera"] = {"zoom": float(m.group(1)), "min_px": int(m.group(2))}
    elif law == "capability_band":
        m = re.search(r'action: \{"write_start": (\d+), "write_len": (\d+)\}', joined)
        assert m is not None
        out["action"] = {"write_start": int(m.group(1)), "write_len": int(m.group(2))}
    return out


def test_law_denial_repair_is_self_sufficient() -> None:
    """The reset wipes context, so law-denial repairs restate the full envelope."""
    repair = _repair_for_ir(_deny_ir())
    joined = "\n".join(repair.constraints)
    assert '"route": "spatial_action"' in joined  # flat-shape contract present
    assert "x1, y1, x2, y2" in joined  # rect contract present
    for line in repair.constraints:
        assert has_negation(line) is False, line


def test_repair_is_deterministic() -> None:
    decision = FrontDoorDecision(
        status="ok", route="spatial_action", ir=_deny_ir(), verdict=False
    )
    a = build_affirmative_repair(decision, original_request="move it")
    b = build_affirmative_repair(decision, original_request="move it")
    assert a is not None and b is not None
    assert a.prompt == b.prompt and a.constraints == b.constraints


def test_assert_affirmative_fails_closed() -> None:
    with pytest.raises(ValueError, match="banned token"):
        _assert_affirmative(["Do not overlap the peer."])


def test_router_rejection_feeds_repair_end_to_end() -> None:
    bad = "not json at all"
    decision = FrontDoorRouter().process(bad)
    assert decision.status == "parse_failure"
    repair = build_affirmative_repair(decision, original_request="mount Terminal")
    assert repair is not None
    assert "```json" in repair.prompt and has_negation(repair.prompt) is False
