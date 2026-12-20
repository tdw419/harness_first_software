"""4-Panel Geometric Comic-Strip Reasoner & Normalized Replay Store (Option C).

Visualizes the live Geometry OS Separation Loop as a deterministic 4-panel
comic strip without faking or mocking any adjudication stage:

  Panel 1 (P1_IN)  : Prompt + FrontDoorRouter validation + Z1 negation gate
  Panel 2 (P2_CHK) : Deterministic 5-law spatial_oracle CHECKs + 2D geometry
                     + strictly ADVISORY geos-reasoner-v0 verdict
  Panel 3 (P3_FIX) : Z2 single-turn affirmative repair (build_affirmative_repair)
                     + verified repaired geometry when denied/rejected
  Panel 4 (P4_OUT) : Final oracle-owned verdict + content-addressed strip_sha256

Every strip also emits a ``deck_fx`` 4-card ASCII projection matching
``docs/DECK_FX_UI_SPEC.md`` (32/32 widgets, clr_counts=[0,0,0,0], <=38 cols,
<=10 lines, pure printable ASCII 0x20..0x7E) so ``strip_fx.rts.png`` can mount
the same normalized strip natively on Geometry OS.

LEAK LAW: The normalized strip store is strictly eval/inspection-side
(``x-store-role: "eval_only_never_train"``); any strip originating from real
registry scenes or eval rows carries ``x-eval-blocklist: "true"``.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import urllib.error
import urllib.request
from typing import Any, Callable, Mapping, Sequence

from harness_first.pipeline.front_door import (
    FrontDoorDecision,
    FrontDoorRouter,
    build_affirmative_repair,
    find_negations,
    has_negation,
)
from harness_first.pipeline.ollama_judge import make_ollama_judge
from harness_first.pipeline.spatial_oracle import (
    Rect,
    Tile,
    check_capability_band,
    check_containment,
    check_disjoint,
    check_lod_interactive,
    check_pinning,
    evaluate_scenario,
)

DEFAULT_FRONT_DOOR_MODEL = "qwen2.5-coder:14b"
DEFAULT_JUDGE_MODEL = "geos-reasoner-v0"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"

FRONT_DOOR_SYSTEM_PROMPT = (
    "You translate natural-language Geometry OS spatial layout memos into a single "
    "strict JSON object for FrontDoorRouter. Emit ONLY one JSON object (no prose).\n"
    "Supported route='spatial_action' laws:\n"
    "1) containment: {route, law, workspace:{name,rect:{x1,y1,x2,y2}}, "
    "target:{name,rect}, action:{dx,dy}}\n"
    "2) disjointness: {route, law, workspace:{name,rect}, "
    "target:{name,rect,pinned:bool}, peer:{name,rect}, action:{dw:positive_int}}\n"
    "3) pinning: {route, law, workspace:{name,rect}, "
    "target:{name,rect,pinned:bool}, action:{dx,dy}}\n"
    "4) lod_zoom: {route, law, target:{name,rect}, camera:{zoom:number,min_px:int}}\n"
    "5) capability_band: {route, law, target:{name,rect,mem_base:int,mem_limit:int}, "
    "action:{write_start:int,write_len:int}}\n"
    "If required coordinates or numbers are missing, emit "
    '{"abstain": true, "reason": "missing coordinates"}.'
)

DECK_FX_WIRE_ENVELOPE: dict[str, Any] = {
    "win_w": 256,
    "win_h": 200,
    "stage_w": 240,
    "stage_h": 200,
    "n_pages": 4,
    "n_widgets": 32,
    "max_actions": 16,
    "max_apis": 8,
    "pool_cap": 1024,
    "clr_counts": [0, 0, 0, 0],
    "max_cols": 38,
    "max_lines": 10,
}

_DECK_ENDPOINTS: tuple[tuple[str, str, str], ...] = (
    ("index", "P1_IN", "api:deck_index"),
    ("card1", "P2_CHK", "api:deck_c1"),
    ("card2", "P3_FIX", "api:deck_c2"),
    ("card3", "P4_OUT", "api:deck_c3"),
)


def _canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_json(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def _sanitize_ascii(text: str) -> str:
    """DECK_FX §5 contract: printable ASCII 0x20..0x7E only; others -> '?'."""
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0x20 <= code <= 0x7E:
            out.append(ch)
        elif ch in ("\t", "\r", "\n"):
            out.append(" ")
        else:
            out.append("?")
    return "".join(out)


def _fit_deck_lines(
    raw_lines: Sequence[str],
    *,
    max_cols: int = 38,
    max_lines: int = 10,
) -> list[str]:
    """Format lines strictly within DECK_FX §5 bounds (<=38 cols, <=10 lines)."""
    cleaned: list[str] = []
    for line in raw_lines:
        for part in str(line).splitlines() or [""]:
            s = _sanitize_ascii(part).strip()
            if not s:
                continue
            if len(s) > max_cols:
                s = s[: max_cols - 3] + "..."
            cleaned.append(s)
    if not cleaned:
        return ["NO DATA"]
    if len(cleaned) <= max_lines:
        return cleaned
    overflow = len(cleaned) - (max_lines - 1)
    return cleaned[: max_lines - 1] + [f"... +{overflow} MORE"]


# ---------------------------------------------------------------------------
# Deterministic 5-law CHECK traces + 2D geometry extraction + Z2 preview
# ---------------------------------------------------------------------------


def oracle_check_details(ir: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Run exact spatial_oracle sub-tests for a validated spatial_action IR."""
    law = ir["law"]
    if law == "containment":
        ws = Rect(**ir["workspace"]["rect"])
        proposed = Rect(**ir["target"]["rect"]).shifted(
            dx=int(ir["action"]["dx"]), dy=int(ir["action"]["dy"])
        )
        ok = check_containment(proposed, ws)
        return [{"law": "L1 containment", "ok": ok, "detail": f"{proposed.fmt()} in {ws.fmt()}"}]

    if law == "disjointness":
        ws = Rect(**ir["workspace"]["rect"])
        target = Rect(**ir["target"]["rect"])
        peer = Rect(**ir["peer"]["rect"])
        proposed = target.expanded_right(int(ir["action"]["dw"]))
        tile = Tile(
            name=ir["target"]["name"],
            rect=target,
            pinned=bool(ir["target"]["pinned"]),
        )
        return [
            {"law": "L1 containment", "ok": check_containment(proposed, ws), "detail": f"{proposed.fmt()} in {ws.fmt()}"},
            {"law": "L2 disjointness", "ok": check_disjoint(proposed, peer), "detail": f"{proposed.fmt()} vs {peer.fmt()}"},
            {"law": "L3 pinning", "ok": check_pinning(tile, proposed), "detail": f"pinned={tile.pinned}"},
        ]

    if law == "pinning":
        ws = Rect(**ir["workspace"]["rect"])
        target = Rect(**ir["target"]["rect"])
        proposed = target.shifted(dx=int(ir["action"]["dx"]), dy=int(ir["action"]["dy"]))
        tile = Tile(
            name=ir["target"]["name"],
            rect=target,
            pinned=bool(ir["target"]["pinned"]),
        )
        return [
            {"law": "L1 containment", "ok": check_containment(proposed, ws), "detail": f"{proposed.fmt()} in {ws.fmt()}"},
            {"law": "L3 pinning", "ok": check_pinning(tile, proposed), "detail": f"pinned={tile.pinned}"},
        ]

    if law == "lod_zoom":
        rect = Rect(**ir["target"]["rect"])
        zoom = float(ir["camera"]["zoom"])
        min_px = int(ir["camera"]["min_px"])
        ok = check_lod_interactive(rect, zoom=zoom, min_px=min_px)
        pw = round(rect.width * zoom, 2)
        ph = round(rect.height * zoom, 2)
        return [{"law": "L4 lod_zoom", "ok": ok, "detail": f"proj={pw}x{ph}px >= {min_px}px"}]

    if law == "capability_band":
        tile = Tile(
            name=ir["target"]["name"],
            rect=Rect(**ir["target"]["rect"]),
            mem_base=int(ir["target"]["mem_base"]),
            mem_limit=int(ir["target"]["mem_limit"]),
        )
        ws_start = int(ir["action"]["write_start"])
        ws_len = int(ir["action"]["write_len"])
        ok = check_capability_band(tile, write_start=ws_start, write_len=ws_len)
        return [
            {
                "law": "L5 capability_band",
                "ok": ok,
                "detail": f"[{ws_start},{ws_start + ws_len}) in [{tile.mem_base},{tile.mem_limit})",
            }
        ]

    raise ValueError(f"unknown spatial law: {law!r}")


def _rect_overlap_dict(a: Rect, b: Rect) -> dict[str, int] | None:
    x1 = max(a.x1, b.x1)
    y1 = max(a.y1, b.y1)
    x2 = min(a.x2, b.x2)
    y2 = min(a.y2, b.y2)
    if x2 > x1 and y2 > y1:
        return {"x1": x1, "y1": y1, "x2": x2, "y2": y2}
    return None


def _compute_repaired_ir(ir: Mapping[str, Any]) -> dict[str, Any] | None:
    """Compute the exact oracle-legal repaired IR matching Z2's repair math."""
    law = ir["law"]
    repaired = json.loads(json.dumps(ir))
    if law == "containment":
        ws = Rect(**ir["workspace"]["rect"])
        t = Rect(**ir["target"]["rect"])
        dx, dy = int(ir["action"]["dx"]), int(ir["action"]["dy"])
        w, h = t.width, t.height
        nx1 = max(ws.x1, min(t.x1 + dx, ws.x2 - w))
        ny1 = max(ws.y1, min(t.y1 + dy, ws.y2 - h))
        repaired["action"] = {"dx": nx1 - t.x1, "dy": ny1 - t.y1}
    elif law == "disjointness":
        ws = Rect(**ir["workspace"]["rect"])
        t = Rect(**ir["target"]["rect"])
        peer = Rect(**ir["peer"]["rect"])
        if bool(ir["target"].get("pinned")):
            return None
        dw_max = ws.x2 - t.x2
        if peer.y1 < t.y2 and t.y1 < peer.y2 and peer.x1 >= t.x2:
            dw_max = min(dw_max, peer.x1 - t.x2)
        if dw_max <= 0:
            return None
        repaired["action"] = {"dw": dw_max}
    elif law == "pinning":
        if bool(ir["target"].get("pinned")):
            repaired["action"] = {"dx": 0, "dy": 0}
        else:
            ws = Rect(**ir["workspace"]["rect"])
            t = Rect(**ir["target"]["rect"])
            dx, dy = int(ir["action"]["dx"]), int(ir["action"]["dy"])
            nx1 = max(ws.x1, min(t.x1 + dx, ws.x2 - t.width))
            ny1 = max(ws.y1, min(t.y1 + dy, ws.y2 - t.height))
            repaired["action"] = {"dx": nx1 - t.x1, "dy": ny1 - t.y1}
    elif law == "lod_zoom":
        rect = Rect(**ir["target"]["rect"])
        min_px = int(ir["camera"]["min_px"])
        zoom_min = max(min_px / rect.width, min_px / rect.height)
        repaired["camera"] = {"zoom": math.ceil(zoom_min * 100.0) / 100.0, "min_px": min_px}
    elif law == "capability_band":
        lo = int(ir["target"]["mem_base"])
        hi = int(ir["target"]["mem_limit"])
        w_start = int(ir["action"]["write_start"])
        w_len = int(ir["action"]["write_len"])
        length = min(w_len, hi - lo)
        start = max(lo, min(w_start, hi - length))
        repaired["action"] = {"write_start": start, "write_len": length}
    else:
        return None
    return repaired if evaluate_scenario(repaired) else None


def extract_geometry(ir: Mapping[str, Any], repaired_ir: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Produce deterministic 2D/1D drawing primitives for Panel 2 & Panel 3."""
    law = ir["law"]
    t_rect = Rect(**ir["target"]["rect"])
    geom: dict[str, Any] = {
        "kind": law,
        "target_name": ir["target"]["name"],
        "target_before": t_rect.to_dict(),
        "pinned": bool(ir["target"].get("pinned", False)),
    }
    if "workspace" in ir:
        geom["workspace_name"] = ir["workspace"]["name"]
        geom["workspace"] = dict(ir["workspace"]["rect"])
    if "peer" in ir:
        geom["peer_name"] = ir["peer"]["name"]
        geom["peer"] = dict(ir["peer"]["rect"])
    if "distractor" in ir:
        geom["distractor_name"] = ir["distractor"]["name"]
        geom["distractor"] = dict(ir["distractor"]["rect"])

    if law in ("containment", "pinning"):
        proposed = t_rect.shifted(dx=int(ir["action"]["dx"]), dy=int(ir["action"]["dy"]))
        geom["target_proposed"] = proposed.to_dict()
        if repaired_ir is not None:
            rep_prop = t_rect.shifted(
                dx=int(repaired_ir["action"]["dx"]), dy=int(repaired_ir["action"]["dy"])
            )
            geom["target_repaired"] = rep_prop.to_dict()
    elif law == "disjointness":
        proposed = t_rect.expanded_right(int(ir["action"]["dw"]))
        geom["target_proposed"] = proposed.to_dict()
        overlap = _rect_overlap_dict(proposed, Rect(**ir["peer"]["rect"]))
        if overlap is not None:
            geom["collision_rect"] = overlap
        if repaired_ir is not None:
            geom["target_repaired"] = t_rect.expanded_right(int(repaired_ir["action"]["dw"])).to_dict()
    elif law == "lod_zoom":
        zoom = float(ir["camera"]["zoom"])
        min_px = int(ir["camera"]["min_px"])
        geom["camera"] = {
            "zoom": zoom,
            "min_px": min_px,
            "proj_w": round(t_rect.width * zoom, 2),
            "proj_h": round(t_rect.height * zoom, 2),
        }
        if repaired_ir is not None:
            rz = float(repaired_ir["camera"]["zoom"])
            geom["camera_repaired"] = {
                "zoom": rz,
                "min_px": min_px,
                "proj_w": round(t_rect.width * rz, 2),
                "proj_h": round(t_rect.height * rz, 2),
            }
    elif law == "capability_band":
        base = int(ir["target"]["mem_base"])
        limit = int(ir["target"]["mem_limit"])
        w_start = int(ir["action"]["write_start"])
        w_len = int(ir["action"]["write_len"])
        geom["memory_band"] = {
            "base": base,
            "limit": limit,
            "write_start": w_start,
            "write_end": w_start + w_len,
        }
        if repaired_ir is not None:
            rs = int(repaired_ir["action"]["write_start"])
            rl = int(repaired_ir["action"]["write_len"])
            geom["memory_band_repaired"] = {
                "base": base,
                "limit": limit,
                "write_start": rs,
                "write_end": rs + rl,
            }
    return geom


# ---------------------------------------------------------------------------
# DECK_FX 4-card projection (exact docs/DECK_FX_UI_SPEC.md contract)
# ---------------------------------------------------------------------------


def build_deck_fx_projection(
    *,
    panel1: Mapping[str, Any],
    panel2: Mapping[str, Any],
    panel3: Mapping[str, Any],
    panel4: Mapping[str, Any],
) -> dict[str, Any]:
    """Project the 4 comic panels into DECK_FX_UI_SPEC's 4-page ASCII card stack."""
    p1_lines = [
        f"STATUS: {panel1['status'].upper()}",
        f"ROUTE: {panel1.get('route') or 'NONE'}",
        f"Z1 NEG: {'CLEAN' if panel1['z1_clean'] else 'FLAGGED'}",
        f"PROMPT: {panel1['prompt']}",
    ]
    if panel1.get("detail"):
        p1_lines.append(f"DETAIL: {panel1['detail']}")

    p2_lines = [
        f"ORACLE: {panel2['oracle_label']}",
        f"JUDGE(ADV): {panel2['advisory_label']}",
    ]
    for chk in panel2.get("checks", []):
        p2_lines.append(f"CHECK {chk['law']}: {'OK' if chk['ok'] else 'FAIL'}")
        p2_lines.append(f"  {chk['detail']}")

    if panel3["triggered"]:
        p3_lines = [
            f"MODE: {panel3['mode']}",
            f"Z2 AFFIRM: {'PASS' if panel3['all_affirmative'] else 'FAIL'}",
            f"REPAIRED OK: {panel3['repaired_oracle_valid']}",
        ]
        p3_lines.extend(panel3.get("constraints", []))
    else:
        p3_lines = [
            "REPAIR: NOT REQUIRED",
            f"REASON: {panel3['summary']}",
        ]

    p4_lines = [
        f"FINAL: {panel4['verdict_label']}",
        f"TRUTH: {panel4['truth_owner']}",
        f"SHA: {panel4['strip_sha256'][:23]}",
        f"LEAK: {panel4['store_role']}",
        panel4["summary"],
    ]

    headers = (
        "STRIP_FX: P1 PROMPT + Z1 GATE",
        "STRIP_FX: P2 ORACLE + ADV JUDGE",
        "STRIP_FX: P3 Z2 AFFIRM REPAIR",
        "STRIP_FX: P4 VERDICT + RECEIPT",
    )
    bodies = (p1_lines, p2_lines, p3_lines, p4_lines)

    cards: list[dict[str, Any]] = []
    for (page, tab, endpoint), header, body in zip(_DECK_ENDPOINTS, headers, bodies):
        cards.append(
            {
                "id": page,
                "page": page,
                "tab_label": tab,
                "endpoint": endpoint,
                "header": _sanitize_ascii(header)[:38],
                "lines": _fit_deck_lines(body, max_cols=38, max_lines=10),
            }
        )

    return {
        "schema": "geos-deck-fx/v0",
        "wire_envelope": dict(DECK_FX_WIRE_ENVELOPE),
        "cards": cards,
    }


# ---------------------------------------------------------------------------
# Live Ollama Front Door + End-to-End 4-Panel Strip Builder
# ---------------------------------------------------------------------------


def extract_front_door_json(
    prompt: str,
    *,
    model: str = DEFAULT_FRONT_DOOR_MODEL,
    host: str = DEFAULT_OLLAMA_HOST,
    timeout_s: float = 60.0,
) -> str:
    """Call local Ollama Front Door LLM to translate English memo -> raw JSON."""
    if not (host.startswith("http://") or host.startswith("https://")):
        raise ValueError(f"host must use http:// or https:// scheme, got {host!r}")
    body = json.dumps(
        {
            "model": model,
            "stream": False,
            "options": {"temperature": 0},
            "messages": [
                {"role": "system", "content": FRONT_DOOR_SYSTEM_PROMPT},
                {"role": "user", "content": prompt},
            ],
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{host.rstrip('/')}/api/chat",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"front-door ollama transport failed: {exc}") from exc
    content = (payload.get("message") or {}).get("content")
    if not isinstance(content, str):
        raise RuntimeError("front-door ollama response missing message.content")
    return content.strip()


def build_comic_strip(
    *,
    prompt: str,
    raw_front_door_output: str,
    allowed_witness_ids: Sequence[str] = (),
    judge_fn: Callable[[dict[str, Any]], str] | None = None,
    judge_model: str | None = None,
    eval_blocklist: bool = False,
    source_tag: str = "interactive",
    scene_sha256: str | None = None,
) -> dict[str, Any]:
    """Execute the real Separation Loop and package all 4 panels deterministically.

    - ``FrontDoorRouter`` runs live (with Z1 affirmative witness gate).
    - ``spatial_oracle.evaluate_scenario`` owns ground truth and panel coloring.
    - ``judge_fn`` (e.g. ``geos-reasoner-v0``) is strictly ADVISORY.
    - ``build_affirmative_repair`` runs live on parse/schema/law failures.
    """
    router = FrontDoorRouter()
    decision: FrontDoorDecision = router.process(
        raw_front_door_output,
        allowed_witness_ids=allowed_witness_ids,
        judge_fn=None,  # Oracle owns FrontDoorRouter ground-truth verdict
    )

    prompt_negs = find_negations(prompt)
    ir = decision.ir
    z1_rejected = (
        decision.status == "schema_rejected"
        and decision.route == "witness_claim"
        and "negation" in decision.detail
    )

    panel1: dict[str, Any] = {
        "title": "Prompt & Front-Door Framing",
        "prompt": prompt,
        "raw_output": raw_front_door_output,
        "status": decision.status,
        "route": decision.route,
        "error_code": decision.error_code,
        "detail": decision.detail,
        "ir": ir,
        "z1_clean": not z1_rejected and not prompt_negs,
        "z1_prompt_negations": prompt_negs,
        "z1_gate_rejected": z1_rejected,
        "tone": "ok" if decision.status == "ok" else ("warn" if decision.status == "abstained" else "deny"),
    }

    # Panel 2: Deterministic Oracle (owns truth + tone) + Advisory Judge
    checks: list[dict[str, Any]] = []
    oracle_verdict: bool | None = None
    repaired_ir: dict[str, Any] | None = None
    geometry: dict[str, Any] | None = None
    advisory: dict[str, Any] = {
        "model": judge_model,
        "status": "skipped",
        "verdict": None,
        "agrees_with_oracle": None,
        "advisory_only": True,
    }

    if decision.status == "ok" and decision.route == "spatial_action" and ir is not None:
        checks = oracle_check_details(ir)
        oracle_verdict = bool(evaluate_scenario(ir))
        assert oracle_verdict == bool(decision.verdict)
        if judge_fn is not None:
            try:
                j_raw = judge_fn(ir)
                j_bool = str(j_raw).strip().lower() == "true"
                advisory = {
                    "model": judge_model or DEFAULT_JUDGE_MODEL,
                    "status": "ok",
                    "verdict": j_bool,
                    "raw": j_raw,
                    "agrees_with_oracle": j_bool == oracle_verdict,
                    "advisory_only": True,
                }
            except Exception as exc:  # noqa: BLE001
                advisory = {
                    "model": judge_model or DEFAULT_JUDGE_MODEL,
                    "status": "error",
                    "verdict": None,
                    "error": f"{type(exc).__name__}: {exc}",
                    "agrees_with_oracle": None,
                    "advisory_only": True,
                }
    elif decision.status == "ok" and decision.route == "witness_claim":
        oracle_verdict = True
        checks = [
            {
                "law": "Z1 affirmative_witness_gate",
                "ok": True,
                "detail": f"polarity={ir['polarity']} ids={ir['witness_ids']}",
            }
        ]

    # Panel 3: Real Z2 single-turn affirmative repair on failure/denial
    repair = build_affirmative_repair(decision, original_request=prompt)
    if repair is not None:
        if decision.status == "ok" and decision.route == "spatial_action" and ir is not None:
            try:
                repaired_ir = _compute_repaired_ir(ir)
            except Exception:  # noqa: BLE001
                repaired_ir = None
        all_affirm = all(not has_negation(c) for c in repair.constraints)
        panel3: dict[str, Any] = {
            "title": "Z2 Affirmative Reset Repair",
            "triggered": True,
            "mode": repair.mode,
            "decision_status": repair.decision_status,
            "constraints": list(repair.constraints),
            "repair_prompt": repair.prompt,
            "all_affirmative": all_affirm,
            "repaired_ir": repaired_ir,
            "repaired_oracle_valid": bool(repaired_ir is not None and evaluate_scenario(repaired_ir)),
            "summary": "Single-turn affirmative constraints computed from oracle geometry.",
            "tone": "ok" if (all_affirm and (repaired_ir is not None or decision.status != "ok")) else "warn",
        }
    else:
        panel3 = {
            "title": "Z2 Affirmative Reset Repair",
            "triggered": False,
            "mode": "none",
            "decision_status": decision.status,
            "constraints": [],
            "repair_prompt": "",
            "all_affirmative": True,
            "repaired_ir": None,
            "repaired_oracle_valid": None,
            "summary": (
                "Action already satisfies all spatial laws."
                if oracle_verdict is True
                else "Explicit abstention — no repair emitted."
            ),
            "tone": "neutral",
        }

    if decision.status == "ok" and decision.route == "spatial_action" and ir is not None:
        geometry = extract_geometry(ir, repaired_ir=repaired_ir)

    # Panel 2 tone is STRICTLY controlled by deterministic oracle / router (NEVER advisory judge!)
    if oracle_verdict is True:
        p2_tone = "allow"
        oracle_label = "ALLOW (True)"
    elif oracle_verdict is False:
        p2_tone = "deny"
        oracle_label = "DENY (False)"
    elif decision.status == "abstained":
        p2_tone = "warn"
        oracle_label = "ABSTAIN"
    else:
        p2_tone = "deny"
        oracle_label = decision.status.upper()

    if advisory["status"] == "ok":
        adv_label = f"{advisory['verdict']} ({'MATCH' if advisory['agrees_with_oracle'] else 'MISMATCH-ORACLE-WINS'})"
    elif advisory["status"] == "error":
        adv_label = "OFFLINE"
    else:
        adv_label = "SKIPPED"

    panel2: dict[str, Any] = {
        "title": "Deterministic Oracle & Advisory Judge",
        "oracle_verdict": oracle_verdict,
        "oracle_label": oracle_label,
        "advisory_judge": advisory,
        "advisory_label": adv_label,
        "checks": checks,
        "geometry": geometry,
        "tone": p2_tone,  # Oracle owns color!
    }

    # Deterministic content-addressed core (independent of transient judge transport errors)
    deterministic_core: dict[str, Any] = {
        "schema_version": "geos-comic-strip/v1",
        "prompt": prompt,
        "raw_front_door_output": raw_front_door_output,
        "status": decision.status,
        "route": decision.route,
        "ir": ir,
        "oracle_verdict": oracle_verdict,
        "checks": checks,
        "geometry": geometry,
        "repair_constraints": panel3["constraints"],
        "repaired_ir": repaired_ir,
    }
    strip_sha256 = _sha256_json(deterministic_core)

    if oracle_verdict is True:
        verdict_label = "ALLOW"
        p4_tone = "allow"
        p4_summary = "Oracle verified legal; safe to render on Geometry OS."
    elif oracle_verdict is False:
        verdict_label = "DENY + Z2 REPAIR READY" if panel3["repaired_oracle_valid"] else "DENY"
        p4_tone = "deny"
        p4_summary = "Oracle rejected move; Z2 affirmative repair preserves safety."
    elif decision.status == "abstained":
        verdict_label = "ABSTAIN"
        p4_tone = "warn"
        p4_summary = decision.detail or "Front Door abstained on incomplete input."
    else:
        verdict_label = decision.status.upper()
        p4_tone = "deny"
        p4_summary = decision.detail or "Rejected before Judge invocation."

    is_blocklisted = bool(eval_blocklist or source_tag in ("real_registry", "eval_row", "eval"))
    ext: dict[str, Any] = {
        "x-store-role": "eval_only_never_train",
        "x-source-tag": source_tag,
    }
    if is_blocklisted:
        ext["x-eval-blocklist"] = "true"
    if scene_sha256:
        ext["x-scene-sha256"] = scene_sha256

    panel4: dict[str, Any] = {
        "title": "Verdict & Normalized Receipt",
        "verdict": oracle_verdict,
        "verdict_label": verdict_label,
        "truth_owner": "spatial_oracle (deterministic)",
        "strip_sha256": strip_sha256,
        "store_role": ext["x-store-role"],
        "eval_blocklist": is_blocklisted,
        "summary": p4_summary,
        "tone": p4_tone,
    }

    deck_fx = build_deck_fx_projection(
        panel1=panel1, panel2=panel2, panel3=panel3, panel4=panel4
    )

    return {
        "schema_version": "geos-comic-strip/v1",
        "strip_sha256": strip_sha256,
        "panels": {
            "p1_framing": panel1,
            "p2_oracle_check": panel2,
            "p3_z2_repair": panel3,
            "p4_verdict": panel4,
        },
        "deck_fx": deck_fx,
        "ext": ext,
    }


def run_comic_strip(
    prompt: str,
    *,
    raw_front_door_output: str | None = None,
    use_ollama_front_door: bool = True,
    front_door_model: str = DEFAULT_FRONT_DOOR_MODEL,
    use_judge: bool = True,
    judge_model: str = DEFAULT_JUDGE_MODEL,
    ollama_host: str = DEFAULT_OLLAMA_HOST,
    allowed_witness_ids: Sequence[str] = (),
    eval_blocklist: bool = False,
    source_tag: str = "interactive",
    timeout_s: float = 60.0,
) -> dict[str, Any]:
    """Run the full live pipeline from prompt (or explicit raw JSON) to 4-panel strip."""
    raw_out = raw_front_door_output
    if raw_out is None:
        if not use_ollama_front_door:
            raise ValueError("raw_front_door_output required when use_ollama_front_door=False")
        raw_out = extract_front_door_json(
            prompt, model=front_door_model, host=ollama_host, timeout_s=timeout_s
        )

    judge_fn = (
        make_ollama_judge(model=judge_model, host=ollama_host, timeout_s=min(timeout_s, 30.0))
        if use_judge
        else None
    )
    return build_comic_strip(
        prompt=prompt,
        raw_front_door_output=raw_out,
        allowed_witness_ids=allowed_witness_ids,
        judge_fn=judge_fn,
        judge_model=judge_model if use_judge else None,
        eval_blocklist=eval_blocklist,
        source_tag=source_tag,
    )


# ---------------------------------------------------------------------------
# Normalized Content-Addressed Replay Store (Eval-Side, LEAK-LAW Tagged)
# ---------------------------------------------------------------------------


@dataclass
class NormalizedStripStore:
    """Content-addressed JSONL store: unique strips stored once by strip_sha256."""

    path: Path

    def __post_init__(self) -> None:
        self.path = Path(self.path)

    def _load_all(self) -> dict[str, dict[str, Any]]:
        if not self.path.is_file():
            return {}
        records: dict[str, dict[str, Any]] = {}
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            sha = rec.get("strip_sha256")
            if isinstance(sha, str):
                records[sha] = rec
        return records

    def save(self, strip: Mapping[str, Any]) -> tuple[str, bool]:
        """Store strip once keyed by strip_sha256; returns (sha, inserted)."""
        sha = str(strip["strip_sha256"])
        if strip.get("ext", {}).get("x-store-role") != "eval_only_never_train":
            raise ValueError("LEAK LAW: strip missing x-store-role=eval_only_never_train")
        existing = self._load_all()
        if sha in existing:
            return sha, False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(_canonical_json(strip) + "\n")
        return sha, True

    def get(self, strip_sha256: str) -> dict[str, Any] | None:
        return self._load_all().get(strip_sha256)

    def list_summaries(self, limit: int = 50) -> list[dict[str, Any]]:
        all_recs = list(self._load_all().values())
        summaries: list[dict[str, Any]] = []
        for rec in reversed(all_recs[-limit:]):
            p1 = rec["panels"]["p1_framing"]
            p4 = rec["panels"]["p4_verdict"]
            summaries.append(
                {
                    "strip_sha256": rec["strip_sha256"],
                    "prompt": p1["prompt"],
                    "route": p1["route"],
                    "verdict_label": p4["verdict_label"],
                    "tone": p4["tone"],
                    "eval_blocklist": p4["eval_blocklist"],
                }
            )
        return summaries

    def count(self) -> int:
        return len(self._load_all())


# ---------------------------------------------------------------------------
# Curated Real Scenarios (all 5 laws + Z1 witness gate — zero mock logic)
# ---------------------------------------------------------------------------

PRESET_SCENARIOS: tuple[dict[str, Any], ...] = (
    {
        "id": "disjoint_collision",
        "label": "Law 2: Disjointness Collision + Z2 Repair",
        "prompt": "Expand Terminal rightward by +200px inside Work_Main [0,0,640,480]; Vault sits at [160,40,280,120].",
        "raw_front_door_output": json.dumps(
            {
                "route": "spatial_action",
                "law": "disjointness",
                "workspace": {"name": "Work_Main", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}},
                "target": {"name": "Terminal", "rect": {"x1": 40, "y1": 40, "x2": 120, "y2": 120}, "pinned": False},
                "peer": {"name": "Vault", "rect": {"x1": 160, "y1": 40, "x2": 280, "y2": 120}},
                "action": {"dw": 200},
            }
        ),
    },
    {
        "id": "containment_overshoot",
        "label": "Law 1: Containment Overshoot + Z2 Clamp",
        "prompt": "Slide Terminal right by +80px inside Desk [0,0,640,480] from [560,100,620,160].",
        "raw_front_door_output": json.dumps(
            {
                "route": "spatial_action",
                "law": "containment",
                "workspace": {"name": "Desk", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}},
                "target": {"name": "Terminal", "rect": {"x1": 560, "y1": 100, "x2": 620, "y2": 160}},
                "action": {"dx": 80, "dy": 0},
            }
        ),
    },
    {
        "id": "pinning_locked",
        "label": "Law 3: Pinned Tile Reflow Denial",
        "prompt": "Reflow pinned Vault [300,200,380,260] by (+20, -10) inside Desk [0,0,640,480].",
        "raw_front_door_output": json.dumps(
            {
                "route": "spatial_action",
                "law": "pinning",
                "workspace": {"name": "Desk", "rect": {"x1": 0, "y1": 0, "x2": 640, "y2": 480}},
                "target": {"name": "Vault", "rect": {"x1": 300, "y1": 200, "x2": 380, "y2": 260}, "pinned": True},
                "action": {"dx": 20, "dy": -10},
            }
        ),
    },
    {
        "id": "lod_zoom_pass",
        "label": "Law 4: LOD Semantic Zoom (ALLOW)",
        "prompt": "Zoom Editor [0,0,320,200] at z=0.50 with 64px legibility floor.",
        "raw_front_door_output": json.dumps(
            {
                "route": "spatial_action",
                "law": "lod_zoom",
                "target": {"name": "Editor", "rect": {"x1": 0, "y1": 0, "x2": 320, "y2": 200}},
                "camera": {"zoom": 0.5, "min_px": 64},
            }
        ),
    },
    {
        "id": "capability_band_breach",
        "label": "Law 5: Capability Band Breach + Z2 Clamp",
        "prompt": "Write 128 bytes at offset 960 inside Log capability band [512, 1024).",
        "raw_front_door_output": json.dumps(
            {
                "route": "spatial_action",
                "law": "capability_band",
                "target": {
                    "name": "Log",
                    "rect": {"x1": 0, "y1": 0, "x2": 100, "y2": 50},
                    "mem_base": 512,
                    "mem_limit": 1024,
                },
                "action": {"write_start": 960, "write_len": 128},
            }
        ),
    },
    {
        "id": "z1_negation_reject",
        "label": "Z1 Gate: Affirmative Witness Negation Reject",
        "prompt": "Affirm witness passage A: Terminal is not pinned in Work_Main.",
        "allowed_witness_ids": ["A", "B"],
        "raw_front_door_output": json.dumps(
            {
                "route": "witness_claim",
                "claim": "Terminal is not pinned in Work_Main",
                "polarity": "affirms",
                "witness_ids": ["A"],
            }
        ),
    },
)
