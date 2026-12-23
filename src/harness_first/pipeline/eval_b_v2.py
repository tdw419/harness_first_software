"""Eval B v2 — the Z7 hybrid end-to-end bar (Z7 roadmap row: "Matches or beats
99.3% Eval B v2 at lower latency").

Corpus (deterministic, sealed, assert-verified):
  Domain B — 200 spatial sides: 5 laws x 6 phrasing families (train + held-out
  grammar-shift), seed 0xBEEF19, sealed by evaluate_scenario. The two Eval B v1
  builder defects (containment memos omitting the target rect; disjointness
  memos hiding the BIT_LOCK flag behind a hardcoded word) are structurally
  impossible here: every side is assert-checked for the decisive fields before
  it can enter the corpus, and a failing assert aborts the build.
  Domain A — 40 box_query sides built ONLY from ZeroNeg TRAIN rows (LEAK LAW:
  cal/blind rows are never read), sealed by the frozen host hard judges on the
  mounted Z5 atlas at the calibrated taus (0.21 / 0.07).

Arm under test (the Z7 hybrid door):
  open-world memo -> qwen2.5-coder:14b-64k extraction (ollama) ->
  FrontDoorRouter (closed schema + RouteMetrics) -> exact judges:
    Domain B: evaluate_scenario (exact oracle, in-process)
    Domain A: Z7Mount GPU verdict (box_query.wgsl, parity-checked per call)
  No 1.5B judge hop: Domain A is answered on the GPU substrate directly.

LEAK LAW: data/eval_b_v2/eval_b_v2.jsonl carries x-store-role
"eval_only_never_train"; it must never become a training input.
"""
from __future__ import annotations

import argparse
import json
import random
import re
import time
import urllib.request
from pathlib import Path

from harness_first.pipeline.front_door import FrontDoorRouter
from harness_first.pipeline.spatial_oracle import (
    HELD_OUT_PHRASING_FAMILIES,
    TRAIN_PHRASING_FAMILIES,
    generate_pairs,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
OUT_DIR = REPO_ROOT / "data" / "eval_b_v2"
SEED = 0xBEEF19
FRONT_DOOR_MODEL = "qwen2.5-coder:14b-64k"
OLLAMA_HOST = "http://127.0.0.1:11434"
BAR = 0.993

_RECT_RE = re.compile(r"\[\d+, \d+, \d+, \d+\]")

# Decisive-field contracts per law (the Eval B v1 defect class, now asserted).
# Each entry is an alternatives group; a side must satisfy EVERY group.
_LAW_CONTRACTS: dict[str, tuple[tuple[str, ...], ...]] = {
    "containment": (("rects>=3",), ("dx=", "dy=", "delta(", "translation", "slide", "shift",
                                    "move", "nudge", "drag", "by ")),
    "disjointness": (("rects>=4",), ("pinned", "unpinned", "locked")),
    "pinning": (("rects>=3",), ("dx=", "delta(", "translation", "slide", "shift", "move",
                                "nudge", "by ", "shift("),
                ("pinned", "unpinned", "locked", "LOCKED", "BIT_LOCK", "free to move")),
    "lod_zoom": (("rects>=2",), ("z=", "zoom", "scale"), ("px", "pixels", "MIN_PX", "min_px")),
    "capability_band": (("band", "byte range", "CAPABILITY_BAND", "window"), ("write", "writes", "writing")),
}

_EXTRACTION_INSTRUCTIONS = """You are the semantic front door of Geometry OS. Convert the operator memo below into EXACTLY ONE JSON object — no prose, no extra keys.

Route A — spatial geometry (pick when the memo describes desktop tiles, rects, moves, camera zoom, or memory bands):
{"route": "spatial_action", "law": "<law>", ...}
Laws and their exact keysets (closed schemas — EXTRA KEYS ARE REJECTED):
- containment: {"route","law","workspace":{"name","rect":{"x1","y1","x2","y2"}},"target":{"name","rect",...},"action":{"dx","dy"}} (rect ints; action dx/dy ints; distractor optional: {"name","rect"})
- disjointness: adds "peer":{"name","rect"} — peer carries ONLY name and rect, NEVER "pinned"; "pinned": true/false goes on the TARGET only; action is {"dw": <positive int>}
- pinning: {"route","law","workspace","target" with "pinned","action":{"dx","dy"}}
RULE: for disjointness and pinning, target MUST carry "pinned": true or false, mirroring the memo's pin state ("unpinned"/"free to move"/"BIT_LOCK=0" -> false; "pinned"/"locked"/"BIT_LOCK=1" -> true). For containment, lod_zoom, and capability_band, target must NOT carry "pinned" (extra keys are rejected).
RULE: "route" is exactly "spatial_action" or "box_query" — the law name never goes in "route".
RULE: for capability_band, if the memo gives no pixel rect for the target tile, fill target.rect with the placeholder {"x1":0,"y1":0,"x2":200,"y2":200} (the verdict never uses it). NEVER reuse the byte range as a rect — rects are screen coordinates, byte ranges go in mem_base/mem_limit/write_start/write_len.
RULE: action.write_len = end MINUS start (a half-open byte range [start=8064, end=8192) means write_start=8064, write_len=128). Never copy the end address into write_len.
LAW ROUTING (pick exactly one):
- law = "disjointness" iff the memo constrains the target against a SECOND tile: any phrasing of "remain disjoint from X", "zero interior overlap with X", "avoid overlapping X", "stay clear of X", "must not overlap X" makes X the peer ({"name","rect"}). Memos that require BOTH workspace enclosure AND no-overlap-with-a-tile are disjointness. Tiles introduced as "Ignore X" / "unrelated" are the distractor, NOT the peer.
- law = "pinning" iff the memo states the tile is pinned/locked/free-to-move/BIT_LOCK, the question is about moving/reflowing it, and NO overlap-with-a-tile constraint is stated — even if the question sounds like a fit/containment question.
- law = "containment" iff no pin state and no overlap constraint is mentioned and the question is whether the moved tile fits inside the workspace.
- law = "lod_zoom" iff the question is about projected size at a zoom level.
- law = "capability_band" iff the question is about a memory write inside a byte range.
- lod_zoom: {"route","law","target":{"name","rect"},"camera":{"zoom": <number>, "min_px": <int>}}
- capability_band: {"route","law","target":{"name","rect","mem_base","mem_limit"},"action":{"write_start","write_len"}}
"distractor" (optional, only if the memo names an unrelated tile): {"name","rect"} — no other keys.
Route B — semantic text relation (pick when the memo asks whether one QUOTED TEXT is contained in / disjoint from / overlapping another quoted text):
{"route": "box_query", "subject": "<exact quoted text A>", "relation": "contains|contained_in|disjoint|overlaps", "object": "<exact quoted text B>"}
Relation semantics: "contains" = subject contains object; "contained_in" = subject is inside object; "disjoint" = no overlap; "overlaps" = partial overlap.
Copy quoted text EXACTLY, with no rewording. Use the route that matches the memo's question. Reply with one ```json fenced block."""

# box_query memo templates, one per relation (open-world English).
_BOX_MEMO_TEMPLATES = {
    "contains": (
        'Ops channel transcript: "{a}" In a follow-up note the operator wrote what they actually '
        'meant: "{b}". Front door: is the follow-up meaning contained inside the original transcript? Reply with one JSON object.'
    ),
    "contained_in": (
        'Log entry: "{a}" Clarified intent filed by the same operator: "{b}". '
        'Front door: is the clarified intent contained in the log entry? Reply with one JSON object.'
    ),
    "disjoint": (
        'The operator typed: "{a}" The listener misheard it as: "{b}". '
        'Front door: is the intended meaning completely separate from what was heard? Reply with one JSON object.'
    ),
    "overlaps": (
        'Heard on the wire: "{a}" What was actually meant: "{b}". '
        'Front door: do the heard and meant texts partially overlap? Reply with one JSON object.'
    ),
}


def _assert_answerable(law: str, memo: str) -> None:
    """Eval B v2 builder guarantee: the memo carries every decisive field.

    Raises RuntimeError (aborting the build) rather than emitting an
    unanswerable side — this is the assert-verified replacement for the
    Eval B v1 void procedure.
    """
    for group in _LAW_CONTRACTS[law]:
        if len(group) == 1 and group[0].startswith("rects>="):
            need = int(group[0].split(">=")[1])
            got = len(_RECT_RE.findall(memo))
            if got < need:
                raise RuntimeError(f"unanswerable {law} side: {got} rects, need {need}")
        elif not any(tok in memo for tok in group):
            raise RuntimeError(f"unanswerable {law} side: none of {group} present")


def build_corpus() -> dict:
    """Build Eval B v2 (200 Domain B + 40 Domain A sides) and write the JSONL."""
    from harness_first.pipeline import z5_data as z5d

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out_path = OUT_DIR / "eval_b_v2.jsonl"

    all_families = tuple(TRAIN_PHRASING_FAMILIES) + tuple(HELD_OUT_PHRASING_FAMILIES)
    recs = generate_pairs(
        200, seed=SEED, phrasings=all_families, hold_ratio=0.25, split_name="eval_b_v2"
    )
    sides: list[dict] = []
    for r in recs:
        law = r["ext"]["x-law"]
        memo = r["original"]["prompt"]
        _assert_answerable(law, memo)
        sides.append({
            "side_id": f"b2-B-{r['pair_id']}",
            "domain": "B",
            "route": "spatial_action",
            "law": law,
            "phrasing": r["ext"]["x-phrasing"],
            "memo": memo,
            "sealed": r["original"]["answer"] == "True",
            "source_pair_sha256": r["validation"]["original_record_sha256"],
        })

    # Domain A: ZeroNeg TRAIN rows only (LEAK LAW: cal/blind never read).
    train_rows, _splits = z5d.load_zeroneg_rows()
    rng = random.Random(SEED)
    picks = rng.sample(train_rows, 40)
    from harness_first.pipeline import z7_mount as z7m

    idx_path = z7m.ART / "atlas_index.json"
    if not idx_path.exists():
        z7m.build_index(idx_path)
    mount = z7m.Z7Mount(idx_path)  # host judges only; runner stays None (no GPU here)
    rel_specs = [
        ("contains", lambda row: (row["input"], row["meant"])),
        ("contained_in", lambda row: (row["meant"], row["input"])),
        ("disjoint", lambda row: (row["meant"], row["heard"])),
        ("overlaps", lambda row: (row["heard"], row["meant"])),
    ]
    for i, row in enumerate(picks):
        relation, fields = rel_specs[i % 4]
        subj_text, obj_text = fields(row)
        ia, ib = mount._slot[subj_text], mount._slot[obj_text]
        hc, ho = mount._hard(ia, ib)
        if relation in ("contains", "contained_in"):
            sealed = hc >= mount.tau_contain
        else:
            sealed = ho <= mount.tau_overlap
        memo = _BOX_MEMO_TEMPLATES[relation].format(a=subj_text, b=obj_text)
        sides.append({
            "side_id": f"b2-A-train{i:04d}-{relation}",
            "domain": "A",
            "route": "box_query",
            "relation": relation,
            "phrasing": "open_world",
            "memo": memo,
            "sealed": sealed,
            "host_containment": round(hc, 6),
            "host_overlap": round(ho, 6),
            "source_row_sha256": row["sha"],
        })

    manifest = {
        "artifact": "eval_b_v2",
        "x-store-role": "eval_only_never_train",
        "seed": SEED,
        "n_domain_b": 200,
        "n_domain_a": 40,
        "domain_a_source": "zeroneg TRAIN rows only (leak law: cal/blind never read)",
        "phrasing_families": list(all_families),
        "laws": sorted({s["law"] for s in sides if s["domain"] == "B"}),
        "sealed_by": "evaluate_scenario (B) / frozen host hard judges at tau 0.21/0.07 (A)",
        "builder": "harness_first.pipeline.eval_b_v2.build_corpus",
        "built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    with open(out_path, "w") as f:
        for s in sides:
            f.write(json.dumps(s) + "\n")
    (OUT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def _ollama_generate(prompt: str, timeout_s: float = 120.0) -> tuple[str, float]:
    body = json.dumps({
        "model": FRONT_DOOR_MODEL,
        "prompt": prompt,
        "stream": False,
        "keep_alive": "30m",
        "format": "json",
        "options": {"temperature": 0.0, "num_predict": 400},
    }).encode()
    req = urllib.request.Request(
        f"{OLLAMA_HOST}/api/generate", data=body,
        headers={"Content-Type": "application/json"},
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        out = json.loads(resp.read().decode())
    return out.get("response", ""), (time.perf_counter() - t0) * 1000.0


def run_eval(limit: int | None = None) -> dict:
    """Run the hybrid door end-to-end. Resume-safe: completed side_ids skip."""
    from harness_first.pipeline.front_door import extract_json_object

    corpus_path = OUT_DIR / "eval_b_v2.jsonl"
    if not corpus_path.exists():
        raise FileNotFoundError("run build first")
    sides = [json.loads(l) for l in corpus_path.read_text().splitlines() if l.strip()]
    if limit:
        sides = sides[:limit]

    results_path = OUT_DIR / "results_live.jsonl"
    done: set[str] = set()
    if results_path.exists():
        for line in results_path.read_text().splitlines():
            if line.strip():
                done.add(json.loads(line)["side_id"])

    router = FrontDoorRouter()
    fh = open(results_path, "a")
    t_start = time.time()
    n_new = 0

    def _extract(memo: str, feedback: str | None):
        prompt = _EXTRACTION_INSTRUCTIONS + "\n\n--- OPERATOR MEMO ---\n" + memo
        if feedback:
            prompt += ("\n\nYour previous attempt was rejected by the closed schema with: "
                       + feedback + " Emit ONE corrected JSON object.")
        return _ollama_generate(prompt)

    try:
        for s in sides:
            if s["side_id"] in done:
                continue
            raw, ext_ms = _extract(s["memo"], None)
            t0 = time.perf_counter()
            decision = router.process(raw)
            judge_ms = (time.perf_counter() - t0) * 1000.0
            retries = 0
            # One retry with validator feedback (front door stays closed; the
            # extraction may correct itself against the exact rejection text).
            if decision.status == "schema_rejected":
                raw, ext_ms2 = _extract(s["memo"], decision.detail)
                ext_ms += ext_ms2
                t0 = time.perf_counter()
                decision = router.process(raw)
                judge_ms += (time.perf_counter() - t0) * 1000.0
                retries = 1
            verdict = decision.verdict
            answered = None
            if decision.status == "ok":
                if s["domain"] == "A" and isinstance(verdict, dict):
                    a = verdict.get("verdict")
                    # Mount contract: "true"/"false"/"abstain" — normalize,
                    # abstain scores as unanswered (honest).
                    answered = {"true": True, "false": False}.get(a) if isinstance(a, str) else None
                else:
                    answered = bool(verdict)
            correct = answered is not None and bool(answered) == bool(s["sealed"])
            rec = {
                "side_id": s["side_id"],
                "domain": s["domain"],
                "law_or_rel": s.get("law") or s.get("relation"),
                "phrasing": s["phrasing"],
                "sealed": s["sealed"],
                "answered": answered,
                "correct": correct,
                "decision_status": decision.status,
                "retries": retries,
                "error_detail": decision.detail[:300],
                "raw_14b": raw[:500],
                "extraction_ms": round(ext_ms, 1),
                "judge_ms": round(judge_ms, 1),
            }
            fh.write(json.dumps(rec) + "\n")
            fh.flush()
            n_new += 1
            if n_new % 20 == 0:
                print(f"[{n_new} new sides] elapsed {time.time()-t_start:.0f}s", flush=True)
    finally:
        fh.close()
    return report(router)


def report(router: FrontDoorRouter | None = None) -> dict:
    results_path = OUT_DIR / "results_live.jsonl"
    recs = [json.loads(l) for l in results_path.read_text().splitlines() if l.strip()]
    if not recs:
        raise RuntimeError("no results")

    def acc(sub):
        c = sum(1 for r in sub if r["correct"])
        return {"n": len(sub), "correct": c,
                "accuracy": round(c / len(sub), 4) if sub else None,
                "fa": sum(1 for r in sub if r["answered"] is True and not r["sealed"]),
                "fd": sum(1 for r in sub if r["answered"] is False and r["sealed"]),
                "abstain_or_error": sum(1 for r in sub if r["answered"] is None)}

    rep: dict = {
        "artifact": "eval_b_v2 end-to-end (Z7 hybrid door)",
        "arm": f"{FRONT_DOOR_MODEL} front door -> FrontDoorRouter -> exact judges (B: evaluate_scenario, A: Z7Mount GPU)",
        "bar": BAR,
        "overall": acc(recs),
        "domain_B": acc([r for r in recs if r["domain"] == "B"]),
        "domain_A": acc([r for r in recs if r["domain"] == "A"]),
        "per_law_B": {k: acc([r for r in recs if r["law_or_rel"] == k])
                      for k in sorted({r["law_or_rel"] for r in recs if r["domain"] == "B"})},
        "per_relation_A": {k: acc([r for r in recs if r["law_or_rel"] == k])
                           for k in sorted({r["law_or_rel"] for r in recs if r["domain"] == "A"})},
        "latency_ms": {
            "extraction_p50": sorted(r["extraction_ms"] for r in recs)[len(recs) // 2],
            "judge_p50": sorted(r["judge_ms"] for r in recs)[len(recs) // 2],
            "total_mean": round(sum(r["extraction_ms"] + r["judge_ms"] for r in recs) / len(recs), 1),
        },
        "router_metrics": router.metrics.to_dict() if router else None,
        "n_results": len(recs),
    }
    b_ok = rep["domain_B"]["n"] and rep["domain_B"]["accuracy"] is not None and rep["domain_B"]["accuracy"] >= BAR
    a_ok = rep["domain_A"]["n"] and rep["domain_A"]["accuracy"] is not None and rep["domain_A"]["accuracy"] >= BAR
    rep["bar_domain_B"] = bool(b_ok)
    rep["bar_domain_A"] = bool(a_ok)
    rep["z7_bar_pass"] = bool(b_ok and a_ok and rep["domain_B"]["n"] == 200 and rep["domain_A"]["n"] == 40)
    (OUT_DIR / "eval_b_v2_receipt.json").write_text(json.dumps(rep, indent=2) + "\n")
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["build", "run", "report"])
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    if args.cmd == "build":
        print(json.dumps(build_corpus(), indent=2))
        return 0
    if args.cmd == "run":
        print(json.dumps(run_eval(limit=args.limit), indent=2))
        return 0
    print(json.dumps(report(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
