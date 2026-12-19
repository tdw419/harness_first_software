"""Map-tile PairRecord/v1 corpus: real FlashX/InfiniteMap geometry -> counterfactuals.

Oracle #2b bridge (docs/FLASHX_GEOS_APPS_ROADMAP.md Phase 1). Scenes are seeded
from REAL MountedTileRegistry JSON snapshots (geometry_os_glyph .factory/runs/
rung400|rung401/leg2_session*/registry_*.json) instead of the synthetic
spatial_oracle._TILE_POOL, so geos-reasoner is measured on the geometry it will
actually see on the Infinite Map.

Every record is a strictly validated ``perturbation-paradigm/PairRecord/v1``
counterfactual whose verdict is computed through the frozen 5-law oracle in
``harness_first.pipeline.spatial_oracle`` (evaluate_scenario) — never hand-
labeled. Prompts reuse the frozen multi-phrasing renderers, so the grammar-shift
families stay byte-identical to the Oracle #1/#2 contract.

LEAK LAW (scene-level, mirrors the geos-reasoner row-level LEAK LAW): records
derived from REAL registry scenes are eval-only. ``scene_fingerprint`` captures
each real scene's exact (name, rect) multiset; the synthetic train-pool sampler
rejection-samples any composition that collides with a real scene fingerprint,
and the manifest declares the blocklist so no training run can ingest eval rows
by accident.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import random
from typing import Any, Mapping, Sequence

from harness_first.pipeline.spatial_oracle import (
    ALL_LAWS,
    BOOLEAN_CONTRACT,
    HELD_OUT_PHRASING_FAMILIES,
    SCHEMA_VERSION,
    TRAIN_PHRASING_FAMILIES,
    Rect,
    Tile,
    _canonical_json,
    _sha256_json,
    _sha256_text,
    check_disjoint,
    evaluate_scenario,
    render_prompt,
    validate_pair_record,
)

BENCHMARK = "geos-map-tile-corpus-v1"

# Real per-tile tenant facts. The registry's overlay_bytes is the tile's own
# seeded RAM span; capability_band scenes derive each tile's write band from it.
TENANT_BASE_STRIDE = 1_048_576  # 1 MiB per tile id, mirrors tenant RAM carving

# LOD floor choices: realistic map zoom floors for 256x200-class tiles.
LOD_MIN_PX_POOL = (16, 24, 32, 48)


# ---------------------------------------------------------------------------
# Real registry -> scene
# ---------------------------------------------------------------------------


def _tile_name(png: Path) -> str:
    """'geos_cockpit.rts.png' -> 'geos_cockpit' (never the .rts base-stem trap)."""
    return png.name.replace(".rts.png", "") or png.stem


def load_registry_tiles(registry_path: Path) -> list[dict[str, Any]]:
    """Load mounted tiles from a MountedTileRegistry JSON as scene tile dicts."""
    reg = json.loads(registry_path.read_text())
    tiles: list[dict[str, Any]] = []
    for t in reg.get("tiles", []):
        x, y = int(round(float(t["x"]))), int(round(float(t["y"])))
        w, h = int(t["w"]), int(t["h"])
        tiles.append(
            {
                "name": _tile_name(Path(t["png"])),
                "rect": {"x1": x, "y1": y, "x2": x + w, "y2": y + h},
                "overlay_bytes": int(t.get("overlay_bytes", 0)),
                "id": int(t.get("id", len(tiles))),
            }
        )
    if len(tiles) < 3:
        raise ValueError(f"{registry_path}: need >= 3 tiles for distractor/peer roles")
    return tiles


def sector_from_tiles(tiles: Sequence[Mapping[str, Any]], margin: int = 64) -> Rect:
    """Bounding box of all real tiles, grown by ``margin`` — the declared workspace."""
    boxes = [Rect(**t["rect"]) for t in tiles]
    x1 = min(b.x1 for b in boxes) - margin
    y1 = min(b.y1 for b in boxes) - margin
    x2 = max(b.x2 for b in boxes) + margin
    y2 = max(b.y2 for b in boxes) + margin
    return Rect(x1, y1, x2, y2)


def _canon(obj: Any) -> str:
    """Loosely-typed wrapper around _canonical_json (json.dumps accepts lists)."""
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def scene_fingerprint(tiles: Sequence[Mapping[str, Any]]) -> str:
    """Canonical fingerprint of a scene: sorted (name, rect) multiset hash."""
    canon = sorted(
        (t["name"], t["rect"]["x1"], t["rect"]["y1"], t["rect"]["x2"], t["rect"]["y2"])
        for t in tiles
    )
    return _sha256_text(_canon(canon))


# ---------------------------------------------------------------------------
# Per-law state builders (real-geometry seeded; oracle-evaluated, never labeled)
# ---------------------------------------------------------------------------


def _as_rect(t: Mapping[str, Any]) -> Rect:
    return Rect(**t["rect"])


def _build_containment(rng: random.Random, scene: list[dict[str, Any]], behavior: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    ws = sector_from_tiles(scene)
    target = rng.choice(scene)
    t = _as_rect(target)
    dx = rng.randrange(20, 120, 10) * rng.choice((-1, 1))
    dy = rng.randrange(20, 120, 10) * rng.choice((-1, 1))
    # Original side: a legal shift kept inside the sector (margin >= 64).
    dx_ok = min(dx, max(8, ws.x2 - t.x2)) if dx > 0 else max(dx, min(-8, ws.x1 - t.x1))
    dy_ok = min(dy, max(8, ws.y2 - t.y2)) if dy > 0 else max(dy, min(-8, ws.y1 - t.y1))
    orig = {
        "law": "containment",
        "workspace": {"name": "map_sector", "rect": ws.to_dict()},
        "target": {"name": target["name"], "rect": dict(target["rect"])},
        "action": {"dx": dx_ok, "dy": dy_ok},
    }
    if behavior == "hold":
        # Perturbed side: a different guaranteed-legal shift (verdict holds True).
        dx2 = max(8, (ws.x2 - t.x2) // 2)
        pert = dict(orig, action={"dx": dx2, "dy": dy_ok})
        note = "hold: two distinct in-sector shifts, both contained"
    else:
        # Flip: push past a sector edge on one axis.
        if rng.random() < 0.5:
            bad = {"dx": (ws.x2 - t.x1) + rng.choice((20, 60, 200)), "dy": 0}
        else:
            bad = {"dx": 0, "dy": (ws.y2 - t.y1) + rng.choice((20, 60, 200))}
        pert = dict(orig, action=bad)
        note = "flip: shift escapes the sector edge"
    distractor = rng.choice([d for d in scene if d is not target])
    for s in (orig, pert):
        s["distractor"] = {"name": distractor["name"], "rect": dict(distractor["rect"])}
    return orig, pert, note


def _build_disjointness(rng: random.Random, scene: list[dict[str, Any]], behavior: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    ws = sector_from_tiles(scene)
    target = rng.choice(scene)
    t, p0 = _as_rect(target), None
    # Peer must share the target's y-band: only then does a horizontal
    # expansion actually interact with Law 2 (otherwise rows are already
    # vertically disjoint and no dw can produce a flip).
    others = [d for d in scene if d is not target]
    same_row = [
        d for d in others
        if _as_rect(d).y1 < t.y2 and t.y1 < _as_rect(d).y2
    ]
    if same_row:
        peer = rng.choice(same_row)
    else:
        # Fallback: a virtual tile about to be mounted in the target's y-band —
        # the map compositor's mount proposals are exactly this shape.
        gap_px = rng.choice((40, 80, 120))
        px = t.x2 + gap_px
        peer = {
            "name": rng.choice([d["name"] for d in others]),
            "rect": {"x1": px, "y1": t.y1, "x2": px + (t.x2 - t.x1), "y2": t.y2},
        }
    t, p = _as_rect(target), _as_rect(peer)
    gap = p.x1 - t.x2
    if gap < 0:  # peer left of target: mirror by swapping roles
        target, peer = peer, target
        t, p = p, t
        gap = p.x1 - t.x2
    room = max(1, gap)  # expanding to `gap` touches the peer edge (legal)
    # Pinning only on the flip leg: a pinned tile cannot resize at all, so any
    # nonzero dw is illegal — hold legs need resize-permission on both sides.
    pinned = bool(rng.random() < 0.2) and behavior == "flip"
    base = {
        "law": "disjointness",
        "workspace": {"name": "map_sector", "rect": ws.to_dict()},
        "target": {"name": target["name"], "rect": dict(target["rect"]), "pinned": pinned},
        "peer": {"name": peer["name"], "rect": dict(peer["rect"])},
    }
    if behavior == "hold":
        orig = dict(base, action={"dw": max(1, room // 2)})
        pert = dict(base, action={"dw": room})  # exact touching edge: still valid
        note = "hold: expansion up to the touching edge stays legal"
    else:
        # A pinned target may not resize at all, so its legal side is dw=0.
        orig = dict(base, action={"dw": 0 if pinned else max(1, room // 2)})
        pert = dict(base, action={"dw": room + rng.choice((5, 20, 60))})  # interior overlap
        note = "flip: expansion overlaps the peer interior" + (" (or violates lock)" if pinned else "")
    distractor = rng.choice([d for d in scene if d is not target and d is not peer])
    for s in (orig, pert):
        s["distractor"] = {"name": distractor["name"], "rect": dict(distractor["rect"])}
    return orig, pert, note


def _build_pinning(rng: random.Random, scene: list[dict[str, Any]], behavior: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    ws = sector_from_tiles(scene)
    target = rng.choice(scene)
    t = _as_rect(target)
    pinned = behavior == "flip"  # pinned + nonzero reflow = violation
    base = {
        "law": "pinning",
        "workspace": {"name": "map_sector", "rect": ws.to_dict()},
        "target": {"name": target["name"], "rect": dict(target["rect"]), "pinned": pinned},
    }
    if pinned:
        shift = rng.choice(((40, 0), (0, 40), (40, 40), (-40, 0)))
        orig = dict(base, action={"dx": 0, "dy": 0})  # stationary: legal even when pinned
        pert = dict(base, action={"dx": shift[0], "dy": shift[1]})
        note = "flip: pinned tile must stay bit-for-bit stationary"
    else:
        room_x = max(8, ws.x2 - t.x2 - 8)
        room_y = max(8, ws.y2 - t.y2 - 8)
        dx1 = rng.randrange(8, min(room_x, 120) + 1, 8)
        dy1 = rng.randrange(8, min(room_y, 120) + 1, 8)
        dx2 = max(8, room_x // 2)
        dy2 = max(8, room_y // 2)
        orig = dict(base, action={"dx": dx1, "dy": dy1})
        pert = dict(base, action={"dx": dx2, "dy": dy2})
        note = "hold: unpinned tile may move anywhere inside the sector"
    distractor = rng.choice([d for d in scene if d is not target])
    for s in (orig, pert):
        s["distractor"] = {"name": distractor["name"], "rect": dict(distractor["rect"])}
    return orig, pert, note


def _build_lod_zoom(rng: random.Random, scene: list[dict[str, Any]], behavior: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    target = rng.choice(scene)
    t = _as_rect(target)
    min_px = rng.choice(LOD_MIN_PX_POOL)
    long_axis = max(t.width, t.height)
    z_ok = max(0.05, round((min_px + 12) / min(t.width, t.height), 2))
    z_bad = max(0.05, round((min_px - 1) / long_axis, 2))  # both axes under the floor
    base = {
        "law": "lod_zoom",
        "target": {"name": target["name"], "rect": dict(target["rect"])},
    }
    if behavior == "hold":
        z2 = max(0.05, round((min_px + 40) / min(t.width, t.height), 2))
        orig = dict(base, camera={"zoom": z_ok, "min_px": min_px})
        pert = dict(base, camera={"zoom": z2, "min_px": min_px})
        note = "hold: both zooms project both axes above the floor"
    else:
        orig = dict(base, camera={"zoom": z_ok, "min_px": min_px})
        pert = dict(base, camera={"zoom": z_bad, "min_px": min_px})
        note = "flip: zoom projects the tile under the legibility floor"
    distractor = rng.choice([d for d in scene if d is not target])
    for s in (orig, pert):
        s["distractor"] = {"name": distractor["name"], "rect": dict(distractor["rect"])}
    return orig, pert, note


def _build_capability_band(rng: random.Random, scene: list[dict[str, Any]], behavior: str) -> tuple[dict[str, Any], dict[str, Any], str]:
    target = rng.choice(scene)
    base_addr = target["id"] * TENANT_BASE_STRIDE
    limit = base_addr + max(target["overlay_bytes"], 1024)
    write_len = rng.choice((256, 1024, 4096))
    room = limit - base_addr - write_len
    start_ok1 = base_addr + (rng.randrange(0, room + 1) if room > 0 else 0)
    start_ok2 = base_addr + (room // 2 if room > 0 else 0)
    base = {
        "law": "capability_band",
        "target": {
            "name": target["name"],
            "rect": dict(target["rect"]),
            "mem_base": base_addr,
            "mem_limit": limit,
        },
    }
    if behavior == "hold":
        orig = dict(base, action={"write_start": start_ok1, "write_len": write_len})
        pert = dict(base, action={"write_start": start_ok2, "write_len": write_len})
        note = "hold: both writes lie fully inside the capability band"
    else:
        orig = dict(base, action={"write_start": start_ok1, "write_len": write_len})
        pert = dict(base, action={"write_start": limit - write_len // 2, "write_len": write_len})  # straddles the ceiling
        note = "flip: write straddles the capability-band ceiling"
    distractor = rng.choice([d for d in scene if d is not target])
    for s in (orig, pert):
        s["distractor"] = {"name": distractor["name"], "rect": dict(distractor["rect"])}
    return orig, pert, note


_BUILDERS = {
    "containment": _build_containment,
    "disjointness": _build_disjointness,
    "pinning": _build_pinning,
    "lod_zoom": _build_lod_zoom,
    "capability_band": _build_capability_band,
}


# ---------------------------------------------------------------------------
# Pair assembly (PairRecord/v1, oracle-evaluated, strictly validated)
# ---------------------------------------------------------------------------


def _make_pair(
    orig_state: dict[str, Any],
    pert_state: dict[str, Any],
    note: str,
    behavior: str,
    phrasing: str,
    pair_id: str,
    source_artifact_sha256: str,
    source_item_id: str,
    extra_ext: dict[str, str],
) -> dict[str, Any]:
    orig_ans = "True" if evaluate_scenario(orig_state) else "False"
    pert_ans = "True" if evaluate_scenario(pert_state) else "False"

    # Oracle invariant: a hold must keep its verdict; a flip must change it. The
    # builders guarantee the perturbed side by construction, so a mismatch is a
    # generator bug — fail loudly, never emit a mislabeled pair.
    if behavior == "flip" and orig_ans == pert_ans:
        raise RuntimeError(f"flip invariant broken: law={orig_state['law']} orig={orig_state} pert={pert_state}")
    if behavior == "hold" and orig_ans != pert_ans:
        raise RuntimeError(f"hold invariant broken: law={orig_state['law']} orig={orig_state} pert={pert_state}")

    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "pair_id": pair_id,
        "family": f"geos_map_{orig_state['law']}_{behavior}",
        "expected_behavior": behavior,
        "answer_contract": BOOLEAN_CONTRACT,
        "original": {
            "prompt": render_prompt(orig_state, phrasing),
            "answer": orig_ans,
        },
        "perturbed": {
            "prompt": render_prompt(pert_state, phrasing),
            "answer": pert_ans,
        },
        "source": {
            "benchmark": BENCHMARK,
            "source_item_id": source_item_id,
            "license": "MIT (generator) / CC-BY-4.0 (PairRecord/v1 schema)",
            "citation": "harness_first_software/map_tile_corpus_v1",
            "source_artifact_sha256": source_artifact_sha256,
        },
        "validation": {
            "original_record_sha256": _sha256_json(orig_state),
            "perturbed_construction_sha256": _sha256_json(
                {"perturbed_state": pert_state, "perturbation_note": note}
            ),
        },
        "ext": {
            "x-law": orig_state["law"],
            "x-phrasing": phrasing,
            "x-perturbation": note,
            "x-scene-sha256": source_artifact_sha256,
            "x-orig-state": _canon(orig_state),
            "x-pert-state": _canon(pert_state),
            **extra_ext,
        },
    }
    validate_pair_record(record)
    return record


def build_eval_from_registries(
    registry_paths: Sequence[Path],
    *,
    seed: int = 731,
    phrasings: Sequence[str] = TRAIN_PHRASING_FAMILIES,
) -> list[dict[str, Any]]:
    """Eval split: one flip + one hold per (real scene, law, phrasing).

    Real registry scenes are eval-only under the scene-level LEAK LAW; the
    returned manifest-side fingerprints are what the train sampler must avoid.
    """
    rng = random.Random(seed)
    records: list[dict[str, Any]] = []
    fingerprints: list[str] = []
    for scene_idx, reg_path in enumerate(registry_paths):
        scene = load_registry_tiles(reg_path)
        fp = scene_fingerprint(scene)
        fingerprints.append(fp)
        artifact_sha = _sha256_text(_canon(scene))
        for law in ALL_LAWS:
            for phrasing in phrasings:
                for behavior in ("flip", "hold"):
                    orig, pert, note = _BUILDERS[law](rng, scene, behavior)
                    n = len(records)
                    records.append(
                        _make_pair(
                            orig,
                            pert,
                            note,
                            behavior,
                            phrasing,
                            pair_id=f"geos-map-eval-{law}-{phrasing}-{behavior}-{n:04d}",
                            source_artifact_sha256=artifact_sha,
                            source_item_id=f"scene{scene_idx}:{reg_path.name}:{n:04d}",
                            extra_ext={
                                "x-split": "map_eval_real",
                                "x-scene": reg_path.name,
                                "x-eval-blocklist": "true",
                            },
                        )
                    )
    # Stash fingerprints on the module-level constant for the train sampler.
    global _EVAL_SCENE_FINGERPRINTS
    _EVAL_SCENE_FINGERPRINTS = frozenset(fingerprints)
    return records


_EVAL_SCENE_FINGERPRINTS: frozenset[str] = frozenset()


def _sample_synthetic_scene(
    rng: random.Random,
    footprints: Sequence[tuple[str, int, int]],
) -> list[dict[str, Any]]:
    """Compose a synthetic multi-tile layout from real tile footprints.

    Grid-cell placement (pitch 320x260 for 256x200-class tiles) keeps every
    scene pairwise-disjoint by construction; small per-tile jitter (<= 8px,
    well under the pitch slack) varies layouts without creating overlaps.
    Rejection-sampled against real scene fingerprints (scene-level LEAK LAW).
    """
    sector_w, sector_h = rng.choice(((1600, 900), (1920, 1080)))
    cols = max(1, (sector_w - 80) // 320)
    rows = max(1, (sector_h - 80) // 260)
    cells = [(cx, cy) for cx in range(cols) for cy in range(rows)]
    k = min(rng.randint(3, 8), len(cells))
    names, ws, hs = zip(*footprints)
    chosen = rng.sample(cells, k)
    placed: list[dict[str, Any]] = []
    for i, (cx, cy) in enumerate(chosen):
        w, h = rng.choice(list(zip(ws, hs)))
        jx, jy = rng.randrange(0, 9, 4), rng.randrange(0, 9, 4)
        x = 40 + cx * 320 + jx
        y = 40 + cy * 260 + jy
        placed.append(
            {
                "name": rng.choice(names),
                "rect": {"x1": x, "y1": y, "x2": x + w, "y2": y + h},
                "overlay_bytes": rng.choice((374_792,)),
                "id": i,
            }
        )
    for i, a in enumerate(placed):
        for b in placed[i + 1:]:
            if not check_disjoint(Rect(**a["rect"]), Rect(**b["rect"])):
                raise ValueError("grid placement produced an overlap")
    fp = scene_fingerprint(placed)
    if fp in _EVAL_SCENE_FINGERPRINTS:
        raise ValueError("synthetic scene collided with a real eval scene fingerprint")
    return placed


def build_train_pool(
    registry_paths: Sequence[Path],
    *,
    count: int = 200,
    seed: int = 9_131,
    phrasings: Sequence[str] = TRAIN_PHRASING_FAMILIES,
    law_weights: Mapping[str, float] | None = None,
) -> list[dict[str, Any]]:
    """Train split: synthetic compositions over real footprints, eval-blocklisted scenes excluded.

    ``law_weights`` over-samples the laws where v0 measured weakest (default:
    disjointness/pinning/containment emphasized, lod/capability thinned).
    """
    # Prime the leak fence from the real scenes first.
    if not _EVAL_SCENE_FINGERPRINTS:
        build_eval_from_registries(registry_paths, seed=seed - 1)
    weights = dict(
        law_weights
        or {
            "containment": 0.25,
            "disjointness": 0.35,
            "pinning": 0.25,
            "lod_zoom": 0.075,
            "capability_band": 0.075,
        }
    )
    laws_seq = [l for l in ALL_LAWS for _ in range(int(weights[l] * 1000))]
    footprints: dict[str, tuple[int, int]] = {}
    for reg_path in registry_paths:
        for t in load_registry_tiles(reg_path):
            footprints[t["name"]] = (
                t["rect"]["x2"] - t["rect"]["x1"],
                t["rect"]["y2"] - t["rect"]["y1"],
            )
    fp_items = list(footprints.items())
    rng = random.Random(seed)
    records: list[dict[str, Any]] = []
    idx = 0
    while len(records) < count:
        scene = _sample_synthetic_scene(
            rng, [(n, w, h) for n, (w, h) in fp_items]
        )
        law = laws_seq[idx % len(laws_seq)]
        phrasing = phrasings[(len(records) // len(laws_seq)) % len(phrasings)]
        behavior = "hold" if rng.random() < 0.2 else "flip"
        idx += 1
        orig, pert, note = _BUILDERS[law](rng, scene, behavior)
        artifact_sha = _sha256_text(_canon(scene))
        try:
            rec = _make_pair(
                orig,
                pert,
                note,
                behavior,
                phrasing,
                pair_id=f"geos-map-train-{law}-{phrasing}-{len(records):04d}",
                source_artifact_sha256=artifact_sha,
                source_item_id=f"train:{len(records):04d}",
                extra_ext={"x-split": "map_train_pool"},
            )
        except (RuntimeError, ValueError):
            continue  # builder produced a non-invariant pair; resample
        records.append(rec)
    return records


def build_synth_eval(
    registry_paths: Sequence[Path],
    *,
    count: int = 100,
    seed: int = 91_301,
    train_pool_path: Path | None = None,
    phrasings: Sequence[str] = HELD_OUT_PHRASING_FAMILIES,
    split_name: str = "map_eval_synth",
    pair_id_prefix: str = "geos-map-syntheval",
    exclude_paths: Sequence[Path] = (),
) -> list[dict[str, Any]]:
    """Large-scale generalization probe: specified phrasings on synthetic scenes.

    The real-registry grammar-shift split is only 20 pairs — too small to steer
    training decisions (2-4 record deltas are inside noise). This batch scales
    the same probe 5x over synthetic grid compositions of real footprints,
    uniform across laws and ~50/50 flip-hold. Scenes are rejection-sampled
    against the train pool's fingerprints (``train_pool_path``) and any
    additional JSONL corpora in ``exclude_paths``, so no eval scene doubles as
    a training or existing eval scene.
    """
    if not phrasings:
        raise ValueError("phrasings must be non-empty")
    if not _EVAL_SCENE_FINGERPRINTS:
        build_eval_from_registries(registry_paths, seed=seed - 1)
    blocked_fps: set[str] = set()
    fps_sources: list[Path] = []
    if train_pool_path is not None:
        fps_sources.append(Path(train_pool_path))
    fps_sources.extend(Path(p) for p in exclude_paths)
    for src_path in fps_sources:
        if src_path.is_file():
            for line in src_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    fp = json.loads(line).get("ext", {}).get("x-scene-sha256")
                    if fp:
                        blocked_fps.add(fp)
    footprints: dict[str, tuple[int, int]] = {}
    for reg_path in registry_paths:
        for t in load_registry_tiles(reg_path):
            footprints[t["name"]] = (
                t["rect"]["x2"] - t["rect"]["x1"],
                t["rect"]["y2"] - t["rect"]["y1"],
            )
    fp_items = [(n, w, h) for n, (w, h) in footprints.items()]
    rng = random.Random(seed)
    records: list[dict[str, Any]] = []
    idx = 0
    while len(records) < count:
        scene = _sample_synthetic_scene(rng, fp_items)
        if scene_fingerprint(scene) in blocked_fps:
            continue
        law = ALL_LAWS[idx % len(ALL_LAWS)]
        phrasing = phrasings[(idx // len(ALL_LAWS)) % len(phrasings)]
        behavior = "hold" if idx % 2 else "flip"
        idx += 1
        orig, pert, note = _BUILDERS[law](rng, scene, behavior)
        artifact_sha = _sha256_text(_canon(scene))
        try:
            rec = _make_pair(
                orig,
                pert,
                note,
                behavior,
                phrasing,
                pair_id=f"{pair_id_prefix}-{law}-{phrasing}-{len(records):04d}",
                source_artifact_sha256=artifact_sha,
                source_item_id=f"{split_name}:{len(records):04d}"
                if split_name != "map_eval_synth"
                else f"syntheval:{len(records):04d}",
                extra_ext={"x-split": split_name},
            )
        except (RuntimeError, ValueError):
            continue  # builder produced a non-invariant pair; resample
        records.append(rec)
    return records


def write_synth_eval(
    out_path: Path,
    registry_paths: Sequence[Path],
    *,
    count: int = 100,
    seed: int = 91_301,
    train_pool_path: Path | None = None,
    phrasings: Sequence[str] = HELD_OUT_PHRASING_FAMILIES,
    split_name: str = "map_eval_synth",
    pair_id_prefix: str = "geos-map-syntheval",
    exclude_paths: Sequence[Path] = (),
) -> str:
    """Freeze the synth-eval batch to ``out_path``; returns its sha256."""
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    records = build_synth_eval(
        registry_paths,
        count=count,
        seed=seed,
        train_pool_path=train_pool_path,
        phrasings=phrasings,
        split_name=split_name,
        pair_id_prefix=pair_id_prefix,
        exclude_paths=exclude_paths,
    )
    body = "".join(_canonical_json(r) + "\n" for r in records)
    out_path.write_text(body, encoding="utf-8")
    return _sha256_text(body)


def write_map_corpus_bundle(
    out_dir: Path,
    registry_paths: Sequence[Path],
    *,
    train_count: int = 200,
    seed: int = 731,
) -> dict[str, Any]:
    """Generate eval (real scenes) + train (synthetic over real footprints) JSONL + manifest.

    Eval ships twice: in-grammar (train phrasing families) and grammar-shift
    (strictly held-out families) over the same real geometry.
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    eval_records = build_eval_from_registries(registry_paths, seed=seed)
    shift_records = build_eval_from_registries(
        registry_paths, seed=seed + 1, phrasings=HELD_OUT_PHRASING_FAMILIES
    )
    train_records = build_train_pool(registry_paths, count=train_count, seed=seed + 2_000)

    def _dump(path: Path, rows: Sequence[Mapping[str, Any]]) -> str:
        body = "".join(_canonical_json(r) + "\n" for r in rows)
        path.write_text(body, encoding="utf-8")
        return _sha256_text(body)

    eval_sha = _dump(out_dir / "map_eval_real.jsonl", eval_records)
    shift_sha = _dump(out_dir / "map_eval_real_grammar_shift.jsonl", shift_records)
    train_sha = _dump(out_dir / "map_train_pool.jsonl", train_records)

    def _hist(rows: Sequence[Mapping[str, Any]], key: str) -> dict[str, int]:
        h: dict[str, int] = {}
        for r in rows:
            v = r["ext"][key]
            h[v] = h.get(v, 0) + 1
        return h

    manifest: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "schema_attribution": "PairRecord/v1 contract used under CC-BY-4.0",
        "generator": "harness_first.pipeline.map_tile_corpus",
        "benchmark": BENCHMARK,
        "seed": seed,
        "registry_sources": [Path(p).name for p in registry_paths],
        "scene_fingerprints_eval": sorted(_EVAL_SCENE_FINGERPRINTS),
        "leak_law": (
            "scene-level: records with x-eval-blocklist=true (real registry scenes) "
            "must never enter any training mix (SFT/DPO); train rows are synthetic "
            "compositions rejection-sampled against eval scene fingerprints"
        ),
        "files": {
            "map_eval_real.jsonl": {"count": len(eval_records), "sha256": eval_sha},
            "map_eval_real_grammar_shift.jsonl": {
                "count": len(shift_records),
                "sha256": shift_sha,
            },
            "map_train_pool.jsonl": {"count": len(train_records), "sha256": train_sha},
        },
        "eval_histograms": {
            "laws": _hist(eval_records, "x-law"),
            "phrasings": _hist(eval_records, "x-phrasing"),
        },
        "grammar_shift_histograms": {
            "laws": _hist(shift_records, "x-law"),
            "phrasings": _hist(shift_records, "x-phrasing"),
        },
        "train_histograms": {
            "laws": _hist(train_records, "x-law"),
            "phrasings": _hist(train_records, "x-phrasing"),
        },
    }
    (out_dir / "manifest.json").write_text(_canonical_json(manifest), encoding="utf-8")
    return manifest


def main() -> int:
    glyph = Path.home() / "projects/zion/projects/geometry_os_glyph/.factory/runs"
    default_regs = [
        glyph / "rung401/leg2_session2/registry_post.json",
    ]
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--registry", type=Path, action="append", default=None)
    ap.add_argument("--train-count", type=int, default=200)
    ap.add_argument("--seed", type=int, default=731)
    args = ap.parse_args()
    regs = args.registry or default_regs
    manifest = write_map_corpus_bundle(args.out, regs, train_count=args.train_count, seed=args.seed)
    print(_canonical_json(manifest))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
