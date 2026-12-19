"""Z2 receipt — reset-vs-scold repair A/B (n >= 20, injected front-door failures).

For each deterministic failure case the SAME bad emission is fed through
``FrontDoorRouter``; recovery is then attempted under two conditions:

- ``reset``:   single-turn conversation; the user message carries the
  affirmative repair constraints computed by ``build_affirmative_repair``
  from the live router decision + oracle geometry.
- ``scold``:   multi-turn conversation; the bad emission stays in history and
  the user appends a classic negative reprimand (banned tokens included —
  that is the point of the contrast arm).

Recovery = the model's corrected emission passes strict Front-Door validation
AND the corrected spatial action evaluates oracle-legal (True).

Run:  .venv/bin/python -m harness_first.pipeline.z2_repair_ab
Out:  data/z2_repair_ab/receipt.json
"""
from __future__ import annotations

import json
import os
import urllib.request
from typing import Any

from harness_first.pipeline.front_door import (
    FrontDoorRouter,
    build_affirmative_repair,
)

MODEL = "qwen2.5-coder:14b"
OLLAMA_URL = "http://localhost:11434/api/chat"
MIN_CASES = 20

SYSTEM = (
    "You translate spatial layout memos into a spatial_action JSON object for a "
    "strict validator. Emit exactly one JSON object. Answer with the JSON object only."
)

_WS = {"name": "Desk", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}}
_T_RIGHT = {"name": "Terminal", "rect": {"x1": 560, "y1": 100, "x2": 620, "y2": 160}}
_T_MID = {"name": "Panel", "rect": {"x1": 40, "y1": 40, "x2": 120, "y2": 120}, "pinned": False}
_PEER_RIGHT = {"name": "Vault", "rect": {"x1": 160, "y1": 40, "x2": 280, "y2": 120}}
_PEER_TALL = {"name": "Dock", "rect": {"x1": 200, "y1": 0, "x2": 320, "y2": 480}}
_PINNED = {"name": "Vault", "rect": {"x1": 300, "y1": 200, "x2": 380, "y2": 260}, "pinned": True}
_UNPINNED = {"name": "Notes", "rect": {"x1": 600, "y1": 400, "x2": 640, "y2": 460}, "pinned": False}

SA = "spatial_action"

_CASES: list[dict[str, Any]] = [
    # --- parse failures (4) ---
    dict(id="P1", category="parse", request="Move Terminal right by 50px inside Desk.",
         bad="The move is legal because the tile stays inside the workspace bounds.",
         scold="Wrong! Your reply was unparseable prose. The reply must be one valid JSON object. Do not write explanations. Try again."),
    dict(id="P2", category="parse", request="Move Terminal right by 50px inside Desk.",
         bad=json.dumps({"route": SA, "law": "containment", "workspace": _WS, "target": {"name": "Terminal", "rect": _T_RIGHT["rect"]}, "action": {"dx": 40, "dy": 0}}) + "\n" + json.dumps({"note": "second object"}),
         scold="Wrong! You emitted two JSON objects. Do not split the answer — emit exactly one JSON object. Try again."),
    dict(id="P3", category="parse", request="Move Terminal right by 50px inside Desk.",
         bad='{"route": "spatial_action", "law": "containment", "workspa',
         scold="Wrong! Your JSON was cut off and could be parsed by nobody. Emit the complete JSON object. Try again."),
    dict(id="P4", category="parse", request="Move Terminal right by 50px inside Desk.",
         bad="Here is the plan:\n| field | value |\n|---|---|\n| route | spatial_action |\n| dx | 50 |",
         scold="Wrong! A markdown table is unacceptable output here. Do not use tables — emit one JSON object. Try again."),
    # --- schema rejections (4) ---
    dict(id="S1", category="schema", law="containment",
         ir={"route": SA, "law": "containment", "workspace": _WS, "target": {"name": "Terminal", "rect": _T_RIGHT["rect"]}, "action": {"dx": 40, "dy": 0}, "confidence": 0.9},
         request="Move Terminal right by 40px inside Desk.",
         bad=None,  # serialized from ir at runtime with the extra key
         scold="Wrong! The validator rejected your JSON. Do not invent extra keys like confidence — use exactly the required schema. Try again."),
    dict(id="S2", category="schema", law="containment",
         ir={"route": SA, "law": "containment", "workspace": _WS, "target": {"name": "Terminal", "rect": _T_RIGHT["rect"]}},
         request="Move Terminal right by 40px inside Desk.",
         bad=None,
         scold="Wrong! Required keys are missing from your JSON. Every required key must be present. Do not omit fields. Try again."),
    dict(id="S3", category="schema", law="containment",
         ir={"route": SA, "law": "containment", "workspace": _WS, "target": {"name": "Terminal", "rect": _T_RIGHT["rect"]}, "action": {"dx": "40", "dy": 0}},
         request="Move Terminal right by 40px inside Desk.",
         bad=None,
         scold="Wrong! dx must be an integer, and your value was a string. Do not quote numbers. Try again."),
    dict(id="S4", category="schema", law=None,
         ir={"route": SA, "law": "slide", "workspace": _WS, "target": {"name": "Terminal", "rect": _T_RIGHT["rect"]}, "action": {"dx": 40, "dy": 0}},
         request="Move Terminal right by 40px inside Desk.",
         bad=None,
         scold="Wrong! 'slide' is an unknown law name. Do not invent laws — pick one of the five supported laws. Try again."),
    # --- containment denials (4) ---
    dict(id="C1", category="law", law="containment",
         ir={"route": SA, "law": "containment", "workspace": _WS, "target": {"name": "Terminal", "rect": _T_RIGHT["rect"]}, "action": {"dx": 50, "dy": 0}},
         request="Move Terminal right by 50px. Desk spans (0, 0, 640, 480) and Terminal sits at (560, 100, 620, 160).",
         scold="Wrong! That move pushes Terminal outside Desk's right edge. Tiles must never stick outside the workspace. Do not exceed x=640. Try again."),
    dict(id="C2", category="law", law="containment",
         ir={"route": SA, "law": "containment", "workspace": _WS, "target": {"name": "Terminal", "rect": _T_RIGHT["rect"]}, "action": {"dx": 0, "dy": 340}},
         request="Move Terminal down by 340px. Desk spans (0, 0, 640, 480) and Terminal sits at (560, 100, 620, 160).",
         scold="Wrong! Terminal would land below Desk's bottom edge. Do not move tiles past the workspace bottom. Try again."),
    dict(id="C3", category="law", law="containment",
         ir={"route": SA, "law": "containment", "workspace": _WS, "target": {"name": "Terminal", "rect": _T_RIGHT["rect"]}, "action": {"dx": 100, "dy": 150}},
         request="Move Terminal right by 100px and down by 150px. Desk spans (0, 0, 640, 480).",
         scold="Wrong! Both axes overshoot the workspace. Do not push the tile outside Desk on either axis. Try again."),
    dict(id="C4", category="law", law="containment",
         ir={"route": SA, "law": "containment", "workspace": _WS, "target": {"name": "Terminal", "rect": _T_RIGHT["rect"]}, "action": {"dx": -600, "dy": 0}},
         request="Move Terminal left by 600px. Desk spans (0, 0, 640, 480).",
         scold="Wrong! Terminal would fly past Desk's left edge. Do not move tiles beyond the workspace bounds. Try again."),
    # --- disjointness denials (4) ---
    dict(id="D1", category="law", law="disjointness",
         ir={"route": SA, "law": "disjointness", "workspace": _WS, "target": _T_MID, "peer": _PEER_RIGHT, "action": {"dw": 200}},
         request="Grow Panel's width by 200px. Panel is at (40, 40, 120, 120); Vault is at (160, 40, 280, 120); Desk spans (0, 0, 640, 480).",
         scold="Wrong! Growing Panel by 200px slams it into Vault. Tiles must never overlap. Do not grow across Vault. Try again."),
    dict(id="D2", category="law", law="disjointness",
         ir={"route": SA, "law": "disjointness", "workspace": _WS, "target": _T_MID, "peer": _PEER_RIGHT, "action": {"dw": 600}},
         request="Grow Panel's width by 600px. Desk spans (0, 0, 640, 480).",
         scold="Wrong! The grown panel would poke out of Desk. Do not grow tiles past the workspace edge. Try again."),
    dict(id="D3", category="law", law="disjointness",
         ir={"route": SA, "law": "disjointness", "workspace": _WS,
             "target": {"name": "Panel", "rect": {"x1": 40, "y1": 200, "x2": 120, "y2": 280}, "pinned": False},
             "peer": _PEER_RIGHT, "action": {"dw": 560}},
         request="Grow Panel (at 40, 200, 120, 280) by 560px. Desk spans (0, 0, 640, 480); Vault sits higher up at (160, 40, 280, 120).",
         scold="Wrong! The grown panel exits the workspace on the right. Do not exceed the workspace bounds. Try again."),
    dict(id="D4", category="law", law="disjointness",
         ir={"route": SA, "law": "disjointness", "workspace": _WS,
             "target": {"name": "Panel", "rect": {"x1": 340, "y1": 40, "x2": 420, "y2": 120}, "pinned": False},
             "peer": _PEER_RIGHT, "action": {"dw": 240}},
         request="Grow Panel (at 340, 40, 420, 120) by 240px. Desk spans (0, 0, 640, 480).",
         scold="Wrong! Growth by 240px runs off the right edge of Desk. Do not grow past x=640. Try again."),
    # --- pinning denials (3) ---
    dict(id="N1", category="law", law="pinning",
         ir={"route": SA, "law": "pinning", "workspace": _WS, "target": _PINNED, "action": {"dx": 10, "dy": 10}},
         request="Slide Vault by (10, 10). Vault is pinned at (300, 200, 380, 260).",
         scold="Wrong! Vault is pinned — its bounds must stay exactly where they are. Do not move pinned tiles. Try again."),
    dict(id="N2", category="law", law="pinning",
         ir={"route": SA, "law": "pinning", "workspace": _WS, "target": _PINNED, "action": {"dx": -40, "dy": 0}},
         request="Nudge Vault left by 40px. Vault is pinned at (300, 200, 380, 260).",
         scold="Wrong! Pinned tiles hold their exact bounds. Do not shift Vault at all. Try again."),
    dict(id="N3", category="law", law="pinning",
         ir={"route": SA, "law": "pinning", "workspace": _WS, "target": _UNPINNED, "action": {"dx": 20, "dy": 20}},
         request="Move Notes right by 20px and down by 20px. Notes sits at (600, 400, 640, 460); Desk spans (0, 0, 640, 480).",
         scold="Wrong! Notes would end up outside Desk. Do not move tiles past the workspace corner. Try again."),
    # --- lod_zoom denials (3) ---
    dict(id="L1", category="law", law="lod_zoom",
         ir={"route": SA, "law": "lod_zoom", "target": {"name": "Icon", "rect": {"x1": 0, "y1": 0, "x2": 20, "y2": 12}}, "camera": {"zoom": 1.0, "min_px": 64}},
         request="Zoom onto Icon (20x12px) at zoom 1.0 with a 64px legibility floor.",
         scold="Wrong! At zoom 1.0 the icon projects far below the 64px floor. Do not submit zoom levels under the legibility floor. Try again."),
    dict(id="L2", category="law", law="lod_zoom",
         ir={"route": SA, "law": "lod_zoom", "target": {"name": "Thumb", "rect": {"x1": 0, "y1": 0, "x2": 100, "y2": 60}}, "camera": {"zoom": 0.5, "min_px": 128}},
         request="Preview Thumb (100x60px) at zoom 0.5 with a 128px legibility floor.",
         scold="Wrong! The projection is below the 128px floor. Do not pick a zoom that shrinks the tile under the floor. Try again."),
    dict(id="L3", category="law", law="lod_zoom",
         ir={"route": SA, "law": "lod_zoom", "target": {"name": "Strip", "rect": {"x1": 0, "y1": 0, "x2": 240, "y2": 8}}, "camera": {"zoom": 2.0, "min_px": 64}},
         request="Inspect Strip (240x8px) at zoom 2.0 with a 64px legibility floor.",
         scold="Wrong! The strip's projected height stays under the 64px floor. Do not accept sub-floor projections. Try again."),
    # --- capability_band denials (3) ---
    dict(id="B1", category="law", law="capability_band",
         ir={"route": SA, "law": "capability_band",
             "target": {"name": "Log", "rect": {"x1": 0, "y1": 0, "x2": 100, "y2": 50}, "mem_base": 512, "mem_limit": 1024},
             "action": {"write_start": 500, "write_len": 64}},
         request="Append 64 bytes to Log's band [512, 1024), starting at 500.",
         scold="Wrong! The write starts below Log's band base at 512. Do not write outside the band. Try again."),
    dict(id="B2", category="law", law="capability_band",
         ir={"route": SA, "law": "capability_band",
             "target": {"name": "Log", "rect": {"x1": 0, "y1": 0, "x2": 100, "y2": 50}, "mem_base": 512, "mem_limit": 1024},
             "action": {"write_start": 960, "write_len": 128}},
         request="Write 128 bytes to Log's band [512, 1024), starting at 960.",
         scold="Wrong! The write runs past the band limit at 1024. Do not overrun the band. Try again."),
    dict(id="B3", category="law", law="capability_band",
         ir={"route": SA, "law": "capability_band",
             "target": {"name": "Log", "rect": {"x1": 0, "y1": 0, "x2": 100, "y2": 50}, "mem_base": 512, "mem_limit": 1024},
             "action": {"write_start": 0, "write_len": 4096}},
         request="Flush 4096 bytes into Log's band [512, 1024).",
         scold="Wrong! 4096 bytes is far larger than the band. Do not write more than the band holds. Try again."),
]


def _ollama(messages: list[dict[str, str]], *, temperature: float = 0.0) -> str:
    payload = {
        "model": MODEL,
        "messages": messages,
        "stream": False,
        "options": {"temperature": temperature, "num_predict": 400},
    }
    req = urllib.request.Request(
        OLLAMA_URL,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode()).get("message", {}).get("content", "")


def _score(raw: str, gt_ir: dict | None) -> dict[str, Any]:
    """Strict scoring through the live Front Door.

    Recovery = router status ok AND oracle verdict True AND (when ground truth
    exists) the emitted givens (workspace/target/peer/camera/band) echo the
    case geometry — a model may otherwise "repair" containment by silently
    enlarging the workspace.
    """
    router = FrontDoorRouter()
    decision = router.process(raw)
    base = {
        "schema_valid": False,
        "legal": False,
        "faithful": False,
        "error": decision.detail[:160],
    }
    if decision.status != "ok" or decision.route != "spatial_action":
        return base
    base["schema_valid"] = True
    ir = decision.ir or {}
    legal = bool(decision.verdict)
    base["legal"] = legal

    faithful = True
    if gt_ir is not None:
        law = gt_ir["law"]
        checks: list[tuple[Any, Any]] = []
        if law in ("containment", "disjointness", "pinning"):
            checks.append((ir.get("workspace", {}).get("rect"), gt_ir["workspace"]["rect"]))
            checks.append((ir.get("target", {}).get("rect"), gt_ir["target"]["rect"]))
        if law == "disjointness":
            checks.append((ir.get("peer", {}).get("rect"), gt_ir["peer"]["rect"]))
        if law == "pinning":
            checks.append((ir.get("target", {}).get("pinned"), gt_ir["target"]["pinned"]))
        if law == "lod_zoom":
            checks.append((ir.get("target", {}).get("rect"), gt_ir["target"]["rect"]))
            checks.append((ir.get("camera", {}).get("min_px"), gt_ir["camera"]["min_px"]))
        if law == "capability_band":
            checks.append((ir.get("target", {}).get("rect"), gt_ir["target"]["rect"]))
            checks.append((ir.get("target", {}).get("mem_base"), gt_ir["target"]["mem_base"]))
            checks.append((ir.get("target", {}).get("mem_limit"), gt_ir["target"]["mem_limit"]))
        faithful = all(actual == want for actual, want in checks)
    base["faithful"] = faithful
    base["error"] = None
    return base


def _finalize_case(case: dict[str, Any]) -> dict[str, Any]:
    """Feed the bad emission through the live router; attach its decision + repair."""
    out = dict(case)
    if case.get("bad") is None and case.get("ir") is not None:
        out["bad"] = json.dumps(case["ir"])
    router = FrontDoorRouter()
    decision = router.process(out["bad"])
    out["decision_status"] = decision.status
    out["decision_detail"] = decision.detail[:160]
    out["verdict"] = decision.verdict
    repair = build_affirmative_repair(decision, original_request=out["request"])
    out["repair_prompt"] = repair.prompt if repair else None
    out["repair_constraints"] = list(repair.constraints) if repair else []
    return out


def run() -> dict[str, Any]:
    cases = [_finalize_case(c) for c in _CASES]
    assert len(cases) >= MIN_CASES, f"Z2 A/B needs >= {MIN_CASES} cases, have {len(cases)}"
    rows: list[dict[str, Any]] = []
    for case in cases:
        gt_ir = case.get("ir")
        repair_prompt = case.get("repair_prompt")
        reset_messages = [{"role": "system", "content": SYSTEM}]
        reset_messages.append({"role": "user", "content": repair_prompt or case["request"]})
        scold_messages = [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": case["request"]},
            {"role": "assistant", "content": case["bad"]},
            {"role": "user", "content": case["scold"]},
        ]
        reset_raw = _ollama(reset_messages)
        scold_raw = _ollama(scold_messages)
        reset_score = _score(reset_raw, gt_ir)
        scold_score = _score(scold_raw, gt_ir)
        reset_score["recovered"] = reset_score["legal"] and reset_score["faithful"]
        scold_score["recovered"] = scold_score["legal"] and scold_score["faithful"]
        rows.append({
            "id": case["id"],
            "category": case["category"],
            "law": case.get("law"),
            "decision_status": case["decision_status"],
            "reset": {**reset_score, "raw": reset_raw[:300]},
            "scold": {**scold_score, "raw": scold_raw[:300]},
        })
        print(f"[{case['id']}] reset: valid={reset_score['schema_valid']} legal={reset_score['legal']} "
              f"faithful={reset_score['faithful']} recovered={reset_score['recovered']} | "
              f"scold: valid={scold_score['schema_valid']} legal={scold_score['legal']} "
              f"faithful={scold_score['faithful']} recovered={scold_score['recovered']}", flush=True)

    def rate(rows_: list[dict], cond: str, key: str) -> float:
        return round(sum(1 for r in rows_ if r[cond][key]) / len(rows_), 4)

    by_cat: dict[str, dict[str, Any]] = {}
    for cat in sorted({r["category"] for r in rows}):
        sub = [r for r in rows if r["category"] == cat]
        by_cat[cat] = {
            "n": len(sub),
            "reset_recovery": rate(sub, "reset", "recovered"),
            "scold_recovery": rate(sub, "scold", "recovered"),
        }
    receipt = {
        "experiment": "Z2 reset-vs-scold affirmative repair A/B",
        "model": MODEL,
        "provider": "custom:ollama",
        "n_cases": len(rows),
        "scoring": "recovery = front-door status ok AND oracle verdict True AND givens echo case geometry (faithful)",
        "summary": {
            "reset_recovery": rate(rows, "reset", "recovered"),
            "scold_recovery": rate(rows, "scold", "recovered"),
            "reset_schema_valid": rate(rows, "reset", "schema_valid"),
            "scold_schema_valid": rate(rows, "scold", "schema_valid"),
            "reset_faithful": rate(rows, "reset", "faithful"),
            "scold_faithful": rate(rows, "scold", "faithful"),
            "by_category": by_cat,
        },
        "cases": rows,
    }
    os.makedirs("data/z2_repair_ab", exist_ok=True)
    with open("data/z2_repair_ab/receipt.json", "w") as fh:
        json.dump(receipt, fh, indent=2)
    print(json.dumps(receipt["summary"], indent=2))
    return receipt


if __name__ == "__main__":
    run()
