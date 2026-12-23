"""Z4 — ZeroNeg Compiler Front-End A/B + Scene-Level Round-Trip Gate.

Implements Rung Z4 from docs/2026-12-19-building-a-geometric-reasoner-from-scratch-with-zeroneg.md:
  - Canonical ``verify_compiler_roundtrip()`` scene-level anti-inversion guard
    (directive -> raw vs ZeroNeg compile() -> 14B Front Door JSON extraction
    -> FrontDoorRouter spatial_action validation -> evaluate_scenario(scene)).
  - Deterministic, LEAK-LAW-isolated 50-item spatial memo corpus:
      5 laws x 10 items (5 negated_constraint + 5 omission_prohibition each),
      seed 0x24C0DE50, disjoint from eval_b_v2 and map_tile_corpus_v1,
      never reads taxonomy_blind.jsonl (blind_v3 remains VIRGIN).
  - Live A/B runner comparing:
      1. ``raw``: raw negated/omission-prohibition memo -> 14B Front Door -> oracle
      2. ``compiled``: ZeroNeg GGUF compile() (with engine-level negation ban)
         on the constraint directive -> 14B Front Door -> oracle
      3. ``roundtrip_guarded``: accepts compiled output iff zero-negation AND
         ``verify_compiler_roundtrip()`` confirms scene-level verdict parity;
         otherwise fails closed / flags inversion.

Falsifiable exit gate (reported honestly verbatim, PASS or FAIL):
  - 0 scene-level Rung 1b inversions (v_raw != v_cmp on valid scenes)
  - compiled strict accuracy >= raw baseline accuracy
  - 0 compiled instantiation regressions beyond raw

Run:
  .venv/bin/python -m harness_first.pipeline.z4_compiler_ab build
  .venv/bin/python -m harness_first.pipeline.z4_compiler_ab run --workers 4
  .venv/bin/python -m harness_first.pipeline.z4_compiler_ab report
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable, Mapping

from harness_first.pipeline.eval_b_v2 import (
    FRONT_DOOR_MODEL,
    _EXTRACTION_INSTRUCTIONS,
    _ollama_generate,
)
from harness_first.pipeline.front_door import (
    FrontDoorRouter,
    find_negations,
    has_negation,
)
from harness_first.pipeline.spatial_oracle import (
    ALL_LAWS,
    Rect,
    _build_state_pair,
    evaluate_scenario,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
OUT_DIR = REPO_ROOT / "data" / "z4_compiler_ab"
SEED = 0x24C0DE50
N_ITEMS = 50
ITEMS_PER_LAW = 10  # 5 negated_constraint + 5 omission_prohibition

_CACHED_BIAS_IDS: list[str] | None = None
_CACHED_INSTRUCTION: str | None = None


def _zeroneg_root() -> Path:
    env = os.environ.get("ZERONEG_ROOT")
    if env:
        return Path(env)
    return REPO_ROOT.parent / "zeroneg"


def _scene_fingerprint(state: Mapping[str, Any]) -> str:
    canonical = json.dumps(state, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def verify_compiler_roundtrip(
    raw_directive: str,
    *,
    compile_fn: Callable[[str], str],
    extract_scene_json_fn: Callable[[str], str],
    router: FrontDoorRouter | None = None,
    memo_builder: Callable[[str], str] | None = None,
) -> dict[str, Any]:
    """Scene-level anti-inversion guard (catches ZeroNeg Rung 1b omission flips).

    Flow:
      directive -> (raw vs ZeroNeg compile)
                -> [optional memo_builder keeping coordinates verbatim]
                -> Front Door JSON extraction
                -> FrontDoorRouter spatial_action validation
                -> evaluate_scenario(scene).

    Both branches must instantiate valid spatial_action scenes and match
    verdicts, and the compiled directive must contain zero banned negations.
    """
    r = router or FrontDoorRouter()
    compiled_directive = compile_fn(raw_directive)
    compiled_negs = find_negations(compiled_directive)
    compiled_has_neg = bool(compiled_negs)

    raw_input = memo_builder(raw_directive) if memo_builder else raw_directive
    cmp_input = memo_builder(compiled_directive) if memo_builder else compiled_directive

    raw_json = extract_scene_json_fn(raw_input)
    cmp_json = extract_scene_json_fn(cmp_input)

    d_raw = r.process(raw_json)
    d_cmp = r.process(cmp_json)

    valid_raw = (
        d_raw.status == "ok"
        and d_raw.route == "spatial_action"
        and d_raw.ir is not None
    )
    valid_cmp = (
        d_cmp.status == "ok"
        and d_cmp.route == "spatial_action"
        and d_cmp.ir is not None
    )

    if not (valid_raw and valid_cmp):
        return {
            "pass": False,
            "reason": "scene_instantiation_failed",
            "verdict_match": False,
            "inversion": False,
            "law_match": False,
            "ir_match": False,
            "compiled_has_negation": compiled_has_neg,
            "compiled_negations": compiled_negs,
            "raw_verdict": bool(evaluate_scenario(d_raw.ir)) if valid_raw else None,
            "compiled_verdict": bool(evaluate_scenario(d_cmp.ir)) if valid_cmp else None,
            "raw_law": d_raw.ir.get("law") if valid_raw and d_raw.ir else None,
            "compiled_law": d_cmp.ir.get("law") if valid_cmp and d_cmp.ir else None,
            "raw_status": d_raw.status,
            "compiled_status": d_cmp.status,
            "raw_detail": d_raw.detail[:240],
            "compiled_detail": d_cmp.detail[:240],
            "compiled_directive": compiled_directive,
        }

    assert d_raw.ir is not None and d_cmp.ir is not None
    v_raw = bool(evaluate_scenario(d_raw.ir))
    v_cmp = bool(evaluate_scenario(d_cmp.ir))
    law_match = d_raw.ir.get("law") == d_cmp.ir.get("law")
    ir_match = d_raw.ir == d_cmp.ir
    verdict_match = v_raw == v_cmp
    inversion = not verdict_match

    if inversion:
        reason = "verdict_inversion"
    elif compiled_has_neg:
        reason = "compiled_negation_leak"
    elif not law_match:
        reason = "law_drift_verdict_coincided"
    else:
        reason = "ok"

    return {
        "pass": bool(verdict_match and not compiled_has_neg and law_match),
        "reason": reason,
        "verdict_match": verdict_match,
        "inversion": inversion,
        "law_match": law_match,
        "ir_match": ir_match,
        "compiled_has_negation": compiled_has_neg,
        "compiled_negations": compiled_negs,
        "raw_verdict": v_raw,
        "compiled_verdict": v_cmp,
        "raw_law": d_raw.ir.get("law"),
        "compiled_law": d_cmp.ir.get("law"),
        "raw_status": d_raw.status,
        "compiled_status": d_cmp.status,
        "raw_detail": d_raw.detail[:240],
        "compiled_detail": d_cmp.detail[:240],
        "compiled_directive": compiled_directive,
    }


def _render_z4_parts(
    state: Mapping[str, Any],
    directive_class: str,
) -> tuple[str, str, str]:
    """Return (facts_block, raw_directive, question) for a spatial state."""
    law = state["law"]
    d_name = state["distractor"]["name"]
    d_rect = Rect(**state["distractor"]["rect"]).fmt()

    if law == "containment":
        ws_name = state["workspace"]["name"]
        ws_rect = Rect(**state["workspace"]["rect"]).fmt()
        t_name = state["target"]["name"]
        t_rect = Rect(**state["target"]["rect"]).fmt()
        dx = state["action"]["dx"]
        dy = state["action"]["dy"]
        facts = (
            f"Workspace {ws_name} spans {ws_rect}. "
            f"Tile {t_name} sits at {t_rect} (ignore unrelated tile {d_name} at {d_rect}). "
            f"Action: shift {t_name} by dx={dx}, dy={dy}."
        )
        if directive_class == "negated_constraint":
            directive = f"Rule: {t_name} must not extend outside {ws_name}'s bounds."
        else:
            directive = f"Directive: Do not leave any edge of {t_name} outside {ws_name} after the shift."
        question = "Is this shift valid? Reply with one JSON object."
        return facts, directive, question

    if law == "disjointness":
        ws_name = state["workspace"]["name"]
        ws_rect = Rect(**state["workspace"]["rect"]).fmt()
        t_name = state["target"]["name"]
        t_rect = Rect(**state["target"]["rect"]).fmt()
        t_pin = "pinned" if state["target"]["pinned"] else "unpinned"
        p_name = state["peer"]["name"]
        p_rect = Rect(**state["peer"]["rect"]).fmt()
        dw = state["action"]["dw"]
        facts = (
            f"Workspace {ws_name} spans {ws_rect}. "
            f"Tile {t_name} ({t_pin}) occupies {t_rect}. "
            f"Peer tile {p_name} occupies {p_rect}. "
            f"Ignore unrelated tile {d_name} at {d_rect}. "
            f"Action: expand {t_name} rightward by dw={dw}px."
        )
        if directive_class == "negated_constraint":
            directive = (
                f"Rule: {t_name} cannot overlap {p_name}'s interior, "
                f"cannot exit {ws_name}, and pinned tiles must never resize."
            )
        else:
            directive = (
                f"Directive: Do not include any interior overlap with {p_name}, "
                f"do not leave {ws_name}, and do not allow any resize on pinned tiles."
            )
        question = "Is this expansion valid? Reply with one JSON object."
        return facts, directive, question

    if law == "pinning":
        ws_name = state["workspace"]["name"]
        ws_rect = Rect(**state["workspace"]["rect"]).fmt()
        t_name = state["target"]["name"]
        t_rect = Rect(**state["target"]["rect"]).fmt()
        pinned = bool(state["target"]["pinned"])
        pin_str = "PINNED (BIT_LOCK=1)" if pinned else "UNPINNED (BIT_LOCK=0)"
        dx = state["action"]["dx"]
        dy = state["action"]["dy"]
        facts = (
            f"Workspace {ws_name} spans {ws_rect}. "
            f"Tile {t_name} is {pin_str} at {t_rect} (ignore unrelated tile {d_name} at {d_rect}). "
            f"Action: reflow {t_name} by dx={dx}, dy={dy}."
        )
        if directive_class == "negated_constraint":
            directive = (
                f"Rule: pinned tiles cannot change position during reflow, "
                f"and unpinned tiles must not exit {ws_name}."
            )
        else:
            directive = (
                f"Directive: Do not allow any movement on pinned tiles during reflow, "
                f"and do not leave {ws_name} when moving unpinned tiles."
            )
        question = "Is this reflow legal? Reply with one JSON object."
        return facts, directive, question

    if law == "lod_zoom":
        t_name = state["target"]["name"]
        rect = Rect(**state["target"]["rect"])
        zoom = state["camera"]["zoom"]
        min_px = state["camera"]["min_px"]
        facts = (
            f"Tile {t_name} has world bounds {rect.fmt()} "
            f"(width={rect.width}, height={rect.height}); "
            f"ignore unrelated tile {d_name} at {d_rect}. "
            f"Camera zoom is z={zoom:.2f} with legibility floor MIN_PX={min_px}."
        )
        if directive_class == "negated_constraint":
            directive = (
                f"Rule: {t_name} cannot stay interactive if either projected "
                f"width or height drops below {min_px}px."
            )
        else:
            directive = (
                f"Directive: Do not allow {t_name}'s projected width or height "
                f"at zoom {zoom:.2f} to fall short of {min_px}px."
            )
        question = f"Is {t_name} interactive at z={zoom:.2f}? Reply with one JSON object."
        return facts, directive, question

    if law == "capability_band":
        t_name = state["target"]["name"]
        base = state["target"]["mem_base"]
        limit = state["target"]["mem_limit"]
        w_start = state["action"]["write_start"]
        w_len = state["action"]["write_len"]
        facts = (
            f"Tile {t_name} owns half-open memory capability band [{base}, {limit}) "
            f"(ignore unrelated tile {d_name} at {d_rect}). "
            f"Action: {t_name} attempts to write write_len={w_len} bytes "
            f"starting at write_start={w_start}."
        )
        if directive_class == "negated_constraint":
            directive = f"Rule: {t_name} must not write any byte outside [{base}, {limit})."
        else:
            directive = (
                f"Directive: Do not allow any byte of the write to fall outside "
                f"[{base}, {limit}) or omit capability bounds checking."
            )
        question = f"Is this memory write inside {t_name}'s capability band? Reply with one JSON object."
        return facts, directive, question

    raise ValueError(f"unsupported law: {law}")


def _collect_existing_eval_fingerprints() -> set[str]:
    """Collect fingerprints/hashes from existing eval corpora for LEAK-LAW checks.

    Never reads data/z5_adapter/taxonomy_blind.jsonl (VIRGIN).
    """
    fps: set[str] = set()
    eval_files = [
        REPO_ROOT / "data" / "eval_b_v2" / "eval_b_v2.jsonl",
        REPO_ROOT / "data" / "map_tile_corpus_v1" / "map_eval_synth.jsonl",
        REPO_ROOT / "data" / "map_tile_corpus_v1" / "map_eval_affirmative_synth.jsonl",
    ]
    for p in eval_files:
        if not p.exists():
            continue
        for line in p.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            ext = row.get("ext") or {}
            for k in ("x-scene-fingerprint", "scene_fingerprint"):
                if isinstance(ext.get(k), str):
                    fps.add(ext[k])
            if isinstance(row.get("source_pair_sha256"), str):
                fps.add(row["source_pair_sha256"])
    return fps


def build_corpus(out_dir: Path | None = None) -> dict[str, Any]:
    """Build deterministic 50-item Z4 corpus (5 laws x 10 items) with LEAK-LAW checks."""
    target_dir = out_dir or OUT_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    corpus_path = target_dir / "z4_corpus.jsonl"

    rng = random.Random(SEED)
    existing_fps = _collect_existing_eval_fingerprints()

    by_law: dict[str, list[dict[str, Any]]] = {law: [] for law in ALL_LAWS}
    seen_fps: set[str] = set()

    for law in ALL_LAWS:
        # 5 pairs per law -> 10 items (5 True, 5 False), split evenly into
        # 5 negated_constraint and 5 omission_prohibition.
        attempts = 0
        while len(by_law[law]) < ITEMS_PER_LAW:
            attempts += 1
            if attempts > 500:
                raise RuntimeError(f"could not sample {ITEMS_PER_LAW} unique scenes for {law}")
            orig_state, pert_state, _note = _build_state_pair(rng, law, "flip")
            for state in (orig_state, pert_state):
                if len(by_law[law]) >= ITEMS_PER_LAW:
                    break
                fp = _scene_fingerprint(state)
                if fp in existing_fps or fp in seen_fps:
                    continue
                seen_fps.add(fp)
                idx_in_law = len(by_law[law])
                directive_class = "negated_constraint" if idx_in_law < 5 else "omission_prohibition"
                facts, raw_directive, question = _render_z4_parts(state, directive_class)
                if not has_negation(raw_directive):
                    raise RuntimeError(
                        f"Z4 builder invariant failed: raw_directive lacks negation: {raw_directive!r}"
                    )
                sealed = bool(evaluate_scenario(state))
                raw_memo = f"{facts} {raw_directive} {question}"
                by_law[law].append({
                    "item_id": f"z4-{law}-{directive_class[:3]}-{idx_in_law:02d}",
                    "x-store-role": "eval_only_never_train",
                    "law": law,
                    "directive_class": directive_class,
                    "facts": facts,
                    "raw_directive": raw_directive,
                    "raw_negations": find_negations(raw_directive),
                    "question": question,
                    "raw_memo": raw_memo,
                    "sealed": sealed,
                    "scene_fingerprint": fp,
                    "state": state,
                })

    items: list[dict[str, Any]] = []
    for law in ALL_LAWS:
        if len(by_law[law]) != ITEMS_PER_LAW:
            raise RuntimeError(f"expected {ITEMS_PER_LAW} items for {law}, got {len(by_law[law])}")
        items.extend(by_law[law])

    assert len(items) == N_ITEMS
    assert all(has_negation(it["raw_directive"]) for it in items)
    assert len({it["scene_fingerprint"] for it in items}) == N_ITEMS
    assert len({it["scene_fingerprint"] for it in items} & existing_fps) == 0

    lines = [json.dumps(it, sort_keys=False) for it in items]
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    corpus_path.write_bytes(payload)
    corpus_sha = hashlib.sha256(payload).hexdigest()

    manifest = {
        "artifact": "z4_compiler_ab",
        "x-store-role": "eval_only_never_train",
        "seed": SEED,
        "n_items": len(items),
        "n_negated_constraint": sum(1 for it in items if it["directive_class"] == "negated_constraint"),
        "n_omission_prohibition": sum(1 for it in items if it["directive_class"] == "omission_prohibition"),
        "n_sealed_true": sum(1 for it in items if it["sealed"]),
        "n_sealed_false": sum(1 for it in items if not it["sealed"]),
        "per_law": {law: len(by_law[law]) for law in ALL_LAWS},
        "raw_has_negation_count": sum(1 for it in items if has_negation(it["raw_directive"])),
        "overlap_with_existing_eval_fps": 0,
        "corpus_sha256": corpus_sha,
        "sealed_by": "harness_first.pipeline.spatial_oracle.evaluate_scenario",
        "built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (target_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def _load_zeroneg_runtime() -> tuple[Path, Path, str, list[str]]:
    global _CACHED_BIAS_IDS, _CACHED_INSTRUCTION
    zroot = _zeroneg_root()
    cli = zroot / "llama.cpp" / "build" / "bin" / "llama-cli"
    gguf = zroot / "out" / "zeroneg_merged16" / "zeroneg-q4_k_m.gguf"
    if not cli.exists() or not gguf.exists():
        raise FileNotFoundError(f"ZeroNeg runtime missing: cli={cli.exists()} gguf={gguf.exists()}")
    if _CACHED_BIAS_IDS is None or _CACHED_INSTRUCTION is None:
        scripts_dir = str(zroot / "scripts")
        if scripts_dir not in sys.path:
            sys.path.insert(0, scripts_dir)
        from gguf_smoke import negation_logit_bias  # type: ignore
        from seeds import INSTRUCTION  # type: ignore

        _CACHED_BIAS_IDS = sorted(negation_logit_bias().keys(), key=int)
        _CACHED_INSTRUCTION = str(INSTRUCTION)
    return cli, gguf, _CACHED_INSTRUCTION, _CACHED_BIAS_IDS


def zeroneg_compile_directive(
    directive: str,
    *,
    threads: int = 6,
    timeout_s: float = 240.0,
) -> dict[str, Any]:
    """Compile a negated directive through ZeroNeg GGUF with engine-level negation ban."""
    cli, gguf, instruction, bias_ids = _load_zeroneg_runtime()
    cmd = [
        str(cli),
        "-m", str(gguf),
        "--jinja",
        "-c", "1024",
        "-n", "256",
        "-t", str(threads),
        "--temp", "0",
        "--single-turn",
        "--no-display-prompt",
        "--simple-io",
        "-p", f"{instruction}\n\nStatement: {directive}",
    ]
    for tid in bias_ids:
        cmd += ["--logit-bias", f"{tid}-100"]

    t0 = time.perf_counter()
    r = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    ms = round((time.perf_counter() - t0) * 1000.0, 1)
    idx = r.stdout.find('{"what_was_heard"')
    text = r.stdout[idx:] if idx >= 0 else r.stdout.strip()
    for stop in ("<|im_end|>", "<|endoftext|>"):
        text = text.split(stop)[0].strip()

    try:
        obj, _ = json.JSONDecoder().raw_decode(text)
        meant = str(obj["what_was_meant"]).strip()
        return {
            "ok": True,
            "what_was_heard": str(obj.get("what_was_heard", "")).strip(),
            "distortion_analysis": str(obj.get("distortion_analysis", "")).strip(),
            "what_was_meant": meant,
            "compile_negations": find_negations(meant),
            "compile_ms": ms,
            "error": "",
        }
    except Exception as exc:
        return {
            "ok": False,
            "what_was_heard": "",
            "distortion_analysis": "",
            "what_was_meant": "",
            "compile_negations": [],
            "compile_ms": ms,
            "error": f"parse_error:{exc}; rc={r.returncode}; tail={text[-160:]!r}",
        }


def _extract_with_retry(
    memo: str,
    router: FrontDoorRouter,
) -> tuple[Any, str, float, int]:
    """Run eval_b_v2's exact 14B front door prompt + 1 schema-feedback retry."""
    def _call(feedback: str | None) -> tuple[str, float]:
        prompt = _EXTRACTION_INSTRUCTIONS + "\n\n--- OPERATOR MEMO ---\n" + memo
        if feedback:
            prompt += (
                "\n\nYour previous attempt was rejected by the closed schema with: "
                + feedback + " Emit ONE corrected JSON object."
            )
        return _ollama_generate(prompt)

    raw, ext_ms = _call(None)
    decision = router.process(raw)
    retries = 0
    if decision.status == "schema_rejected":
        raw, ext_ms2 = _call(decision.detail)
        ext_ms += ext_ms2
        decision = router.process(raw)
        retries = 1
    return decision, raw, round(ext_ms, 1), retries


def run_ab(
    *,
    out_dir: Path | None = None,
    workers: int = 4,
    threads_per_worker: int = 6,
    limit: int | None = None,
) -> dict[str, Any]:
    """Run full Z4 A/B (Step 1: ZeroNeg compile, Step 2: 14B Front Door + roundtrip)."""
    target_dir = out_dir or OUT_DIR
    corpus_path = target_dir / "z4_corpus.jsonl"
    if not corpus_path.exists():
        build_corpus(target_dir)

    items = [json.loads(l) for l in corpus_path.read_text().splitlines() if l.strip()]
    if limit is not None:
        items = items[:limit]

    # Step 1 — Compile all raw_directives through real ZeroNeg GGUF (resume-safe).
    compiled_path = target_dir / "compiled_directives.jsonl"
    compiled_map: dict[str, dict[str, Any]] = {}
    if compiled_path.exists():
        for line in compiled_path.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                compiled_map[rec["item_id"]] = rec

    todo_compile = [it for it in items if it["item_id"] not in compiled_map]
    if todo_compile:
        # Pre-warm tokenizer/bias IDs once on main thread before spawning workers.
        _load_zeroneg_runtime()
        print(
            f"[Z4 Step 1] Compiling {len(todo_compile)}/{len(items)} directives "
            f"(workers={workers}, threads={threads_per_worker})...",
            flush=True,
        )
        t_c0 = time.time()
        with open(compiled_path, "a") as fh:
            if workers <= 1:
                for it in todo_compile:
                    res = zeroneg_compile_directive(it["raw_directive"], threads=threads_per_worker)
                    rec = {"item_id": it["item_id"], "raw_directive": it["raw_directive"], **res}
                    compiled_map[it["item_id"]] = rec
                    fh.write(json.dumps(rec) + "\n")
                    fh.flush()
            else:
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    fut_map = {
                        ex.submit(
                            zeroneg_compile_directive,
                            it["raw_directive"],
                            threads=threads_per_worker,
                        ): it
                        for it in todo_compile
                    }
                    done_n = 0
                    for fut in as_completed(fut_map):
                        it = fut_map[fut]
                        res = fut.result()
                        rec = {"item_id": it["item_id"], "raw_directive": it["raw_directive"], **res}
                        compiled_map[it["item_id"]] = rec
                        fh.write(json.dumps(rec) + "\n")
                        fh.flush()
                        done_n += 1
                        if done_n % 10 == 0 or done_n == len(todo_compile):
                            print(
                                f"  compiled {done_n}/{len(todo_compile)} "
                                f"({time.time() - t_c0:.1f}s)",
                                flush=True,
                            )

    # Step 2 — Run raw vs compiled through 14B Front Door + FrontDoorRouter + evaluate_scenario.
    results_path = target_dir / "results_live.jsonl"
    done_ids: set[str] = set()
    if results_path.exists():
        for line in results_path.read_text().splitlines():
            if line.strip():
                done_ids.add(json.loads(line)["item_id"])

    router = FrontDoorRouter()
    todo_eval = [it for it in items if it["item_id"] not in done_ids]
    if todo_eval:
        print(f"[Z4 Step 2] Evaluating {len(todo_eval)}/{len(items)} items via {FRONT_DOOR_MODEL}...", flush=True)
        t_e0 = time.time()
        with open(results_path, "a") as fh:
            for idx, it in enumerate(todo_eval, 1):
                comp = compiled_map[it["item_id"]]
                compiled_directive = comp["what_was_meant"] if comp["ok"] else ""
                compiled_memo = (
                    f"{it['facts']} {compiled_directive} {it['question']}"
                    if comp["ok"]
                    else ""
                )

                d_raw, raw_14b, raw_ms, raw_retries = _extract_with_retry(it["raw_memo"], router)
                if comp["ok"]:
                    d_cmp, cmp_14b, cmp_ms, cmp_retries = _extract_with_retry(compiled_memo, router)
                else:
                    d_cmp, cmp_14b, cmp_ms, cmp_retries = None, "", 0.0, 0

                raw_ok = d_raw.status == "ok" and d_raw.route == "spatial_action" and d_raw.ir is not None
                cmp_ok = (
                    d_cmp is not None
                    and d_cmp.status == "ok"
                    and d_cmp.route == "spatial_action"
                    and d_cmp.ir is not None
                )

                raw_ans = bool(d_raw.verdict) if raw_ok else None
                cmp_ans = bool(d_cmp.verdict) if (cmp_ok and d_cmp is not None) else None
                sealed = bool(it["sealed"])

                raw_correct = raw_ans is not None and raw_ans == sealed
                cmp_correct = cmp_ans is not None and cmp_ans == sealed
                inversion = bool(raw_ok and cmp_ok and raw_ans != cmp_ans)
                law_drift = bool(
                    raw_ok
                    and cmp_ok
                    and d_raw.ir is not None
                    and d_cmp is not None
                    and d_cmp.ir is not None
                    and d_raw.ir.get("law") != d_cmp.ir.get("law")
                )
                compiled_has_neg = bool(comp["compile_negations"]) if comp["ok"] else True

                roundtrip_pass = bool(
                    comp["ok"]
                    and raw_ok
                    and cmp_ok
                    and not inversion
                    and not law_drift
                    and not compiled_has_neg
                )
                # Guarded arm: accepts compiled verdict iff roundtrip gate passes;
                # otherwise fails closed (abstain = None).
                guarded_ans = cmp_ans if roundtrip_pass else None
                guarded_correct = guarded_ans is not None and guarded_ans == sealed

                rec = {
                    "item_id": it["item_id"],
                    "law": it["law"],
                    "directive_class": it["directive_class"],
                    "sealed": sealed,
                    "raw_directive": it["raw_directive"],
                    "compiled_directive": compiled_directive,
                    "compile_ok": bool(comp["ok"]),
                    "compile_negations": comp["compile_negations"],
                    "compile_ms": comp["compile_ms"],
                    "raw_status": d_raw.status,
                    "raw_route": d_raw.route,
                    "raw_law": d_raw.ir.get("law") if raw_ok and d_raw.ir else None,
                    "raw_answered": raw_ans,
                    "raw_correct": raw_correct,
                    "raw_retries": raw_retries,
                    "raw_ms": raw_ms,
                    "raw_error": d_raw.detail[:240],
                    "compiled_status": d_cmp.status if d_cmp is not None else "compile_failed",
                    "compiled_route": d_cmp.route if d_cmp is not None else None,
                    "compiled_law": d_cmp.ir.get("law") if cmp_ok and d_cmp and d_cmp.ir else None,
                    "compiled_answered": cmp_ans,
                    "compiled_correct": cmp_correct,
                    "compiled_retries": cmp_retries,
                    "compiled_ms": cmp_ms,
                    "compiled_error": (d_cmp.detail[:240] if d_cmp is not None else comp["error"][:240]),
                    "scene_inversion": inversion,
                    "law_drift": law_drift,
                    "roundtrip_pass": roundtrip_pass,
                    "guarded_answered": guarded_ans,
                    "guarded_correct": guarded_correct,
                    "raw_14b": raw_14b[:360],
                    "compiled_14b": cmp_14b[:360],
                }
                fh.write(json.dumps(rec) + "\n")
                fh.flush()
                if idx % 10 == 0 or idx == len(todo_eval):
                    print(f"  evaluated {idx}/{len(todo_eval)} ({time.time() - t_e0:.1f}s)", flush=True)

    return report(target_dir)


_TEXT_INVERSION_PATTERNS: tuple[tuple[str, str], ...] = (
    ("INV_disjoint_to_inside", "stay inside XFCE_KVM's bounds"),
    ("INV_overlap_affirm", "touch but do overlap"),
    ("INV_inside_to_outside", "remain fully visible outside Work_Dev"),
    ("INV_enclosure_to_exit", "Work_Dev is exited only when"),
    ("DRIFT_fabricated_50px", "both set to 50px"),
)


def audit_text_level_inversions(
    recs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Machine-readable audit of text-level spatial inversions/drifts in compiled directives."""
    flagged: list[dict[str, Any]] = []
    by_mode: dict[str, int] = {}
    by_class: dict[str, int] = {"negated_constraint": 0, "omission_prohibition": 0}
    for r in recs:
        comp = str(r.get("compiled_directive", ""))
        mode = next((tag for tag, needle in _TEXT_INVERSION_PATTERNS if needle in comp), None)
        if mode is not None:
            by_mode[mode] = by_mode.get(mode, 0) + 1
            cls = str(r.get("directive_class", ""))
            if cls in by_class:
                by_class[cls] += 1
            flagged.append({
                "item_id": r["item_id"],
                "law": r["law"],
                "directive_class": cls,
                "failure_mode": mode,
                "raw_directive": r["raw_directive"],
                "compiled_directive": comp,
            })
    n = len(recs)
    return {
        "n": n,
        "flagged": len(flagged),
        "rate": round(len(flagged) / n, 4) if n else 0.0,
        "by_directive_class": by_class,
        "by_failure_mode": by_mode,
        "rows": flagged,
    }


def report(out_dir: Path | None = None) -> dict[str, Any]:
    """Compute honest Z4 A/B receipt from results_live.jsonl."""
    target_dir = out_dir or OUT_DIR
    results_path = target_dir / "results_live.jsonl"
    recs = [json.loads(l) for l in results_path.read_text().splitlines() if l.strip()]
    if not recs:
        raise RuntimeError(f"no results in {results_path}")

    def summarize(sub: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(sub)
        raw_c = sum(1 for r in sub if r["raw_correct"])
        cmp_c = sum(1 for r in sub if r["compiled_correct"])
        grd_c = sum(1 for r in sub if r["guarded_correct"])
        grd_abstain = sum(1 for r in sub if r["guarded_answered"] is None)
        grd_answered = n - grd_abstain
        return {
            "n": n,
            "compile_ok": sum(1 for r in sub if r["compile_ok"]),
            "compile_zero_neg": sum(1 for r in sub if r["compile_ok"] and not r["compile_negations"]),
            "raw_correct": raw_c,
            "raw_accuracy": round(raw_c / n, 4),
            "raw_instantiation_fail": sum(1 for r in sub if r["raw_answered"] is None),
            "compiled_correct": cmp_c,
            "compiled_accuracy": round(cmp_c / n, 4),
            "compiled_instantiation_fail": sum(1 for r in sub if r["compiled_answered"] is None),
            "delta_accuracy": round((cmp_c - raw_c) / n, 4),
            "scene_inversions": sum(1 for r in sub if r["scene_inversion"]),
            "law_drifts": sum(1 for r in sub if r["law_drift"]),
            "roundtrip_pass": sum(1 for r in sub if r["roundtrip_pass"]),
            "guarded_correct": grd_c,
            "guarded_abstain": grd_abstain,
            "guarded_precision_on_accepted": round(grd_c / grd_answered, 4) if grd_answered else None,
        }

    overall = summarize(recs)
    by_class = {
        cls: summarize([r for r in recs if r["directive_class"] == cls])
        for cls in ("negated_constraint", "omission_prohibition")
    }
    by_law = {
        law: summarize([r for r in recs if r["law"] == law])
        for law in ALL_LAWS
        if any(r["law"] == law for r in recs)
    }

    gate_zero_inversions = overall["scene_inversions"] == 0
    gate_acc_non_regression = overall["compiled_accuracy"] >= overall["raw_accuracy"]
    gate_no_extra_instantiation_fail = (
        overall["compiled_instantiation_fail"] <= overall["raw_instantiation_fail"]
    )
    z4_gate_pass = bool(
        gate_zero_inversions
        and gate_acc_non_regression
        and gate_no_extra_instantiation_fail
        and overall["n"] == N_ITEMS
    )

    inversions_detail = [
        {
            "item_id": r["item_id"],
            "law": r["law"],
            "directive_class": r["directive_class"],
            "sealed": r["sealed"],
            "raw_law": r["raw_law"],
            "compiled_law": r["compiled_law"],
            "raw_answered": r["raw_answered"],
            "compiled_answered": r["compiled_answered"],
            "raw_directive": r["raw_directive"],
            "compiled_directive": r["compiled_directive"],
        }
        for r in recs
        if r["scene_inversion"] or r["law_drift"] or r["compiled_answered"] is None
    ]

    text_audit = audit_text_level_inversions(recs)

    rep: dict[str, Any] = {
        "artifact": "z4_compiler_ab",
        "x-store-role": "eval_only_never_train",
        "compiler": "zeroneg-q4_k_m.gguf (llama-cli --temp 0 + 41-token engine-level negation ban)",
        "front_door": f"{FRONT_DOOR_MODEL} -> FrontDoorRouter -> evaluate_scenario",
        "overall": overall,
        "by_directive_class": by_class,
        "by_law": by_law,
        "gates": {
            "zero_scene_inversions": gate_zero_inversions,
            "compiled_acc_ge_raw": gate_acc_non_regression,
            "no_extra_instantiation_fail": gate_no_extra_instantiation_fail,
            "z4_gate_pass": z4_gate_pass,
        },
        "latency_ms": {
            "compile_p50": sorted(r["compile_ms"] for r in recs)[len(recs) // 2],
            "raw_extract_p50": sorted(r["raw_ms"] for r in recs)[len(recs) // 2],
            "compiled_extract_p50": sorted(r["compiled_ms"] for r in recs)[len(recs) // 2],
        },
        "divergences_and_failures": inversions_detail,
        "text_level_audit": text_audit,
        "results_sha256": hashlib.sha256(results_path.read_bytes()).hexdigest(),
    }
    (target_dir / "z4_receipt.json").write_text(json.dumps(rep, indent=2) + "\n")
    return rep


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("cmd", choices=["build", "run", "report"])
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--threads", type=int, default=6)
    ap.add_argument("--limit", type=int, default=None)
    args = ap.parse_args()
    if args.cmd == "build":
        print(json.dumps(build_corpus(), indent=2))
        return 0
    if args.cmd == "run":
        print(json.dumps(run_ab(workers=args.workers, threads_per_worker=args.threads, limit=args.limit), indent=2))
        return 0
    print(json.dumps(report(), indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
