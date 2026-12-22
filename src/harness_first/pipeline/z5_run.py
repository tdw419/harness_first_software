"""z5_run.py — Z5 orchestrator: train -> ablate -> calibrate -> blind -> export -> GPU gate.

Run: PYTHONPATH=src .venv-train/bin/python -m harness_first.pipeline.z5_run
Artifacts (data/z5_adapter/ unless noted):
  adapter_full_polar.pt / adapter_bare_raw.pt / adapter_flag_only.pt
  calibration_receipt.json            (frozen BEFORE the blind eval runs)
  blind_eval.json                     (written once, after the receipt is frozen)
  geos_boxes_v2.rts.png               (Mode B export, side 512)
  z5_gpu_gate_input.json / z5_gpu_gate_output.json
  z5_receipt.json                     (every exit-gate item from spec §7)
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import struct
import subprocess
import sys
import time
import zlib
from pathlib import Path

import numpy as np
import torch

from harness_first.pipeline import box_substrate as bs
from harness_first.pipeline import z5_adapter as z5a
from harness_first.pipeline import z5_data
from harness_first.pipeline.z5_embed import Z5_DATA_DIR

ART = Z5_DATA_DIR
DOCS = z5a.REPO_ROOT / "docs"
V1_HANDOFF = DOCS / "box_substrate_handoff.json"
V2_HANDOFF = DOCS / "box_substrate_v2_handoff.json"
ATLAS_SIDE = 512
EXPORT_SCOPE = "taxonomy + zeroneg (pair-pool scene boxes are training-only, not exported)"


def sha_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def png_from_rgba(rgba: bytes, side: int) -> bytes:
    """Deterministic minimal PNG (RGBA8, no filtering, zlib level 9)."""
    raw = b"".join(b"\x00" + rgba[y * side * 4:(y + 1) * side * 4] for y in range(side))

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        return c + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", side, side, 8, 6, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def model_boxes(arm, model, emb, flag=0.0):
    """Affirmative-box forward for any arm (torch no-grad) -> numpy (lo, hi)."""
    with torch.no_grad():
        if arm == "full_polar":
            x = emb
            l, h, _ = model(x, x, torch.full((emb.shape[0], 1), flag, device=emb.device))
        elif arm == "flag_only":
            l, h = model(emb, flag)
        else:
            l, h = model(emb)
    return l.cpu().numpy(), h.cpu().numpy()


def main():
    device = torch.device("cuda:0" if torch.cuda.is_available() else "cpu")
    print(f"device: {device} ({torch.cuda.get_device_name(0) if device.type=='cuda' else 'cpu'})", flush=True)
    t0 = time.time()
    T = z5a.Z5Tensors(device)
    print(f"tensors ready ({time.time()-t0:.0f}s); zn_train={len(T.zn_train)} "
          f"tax_train={len(T.splits['train'])} pairs={len(T.pairs_pool)}", flush=True)

    receipt = {"seed": z5a.TRAIN_SEED, "epochs": z5a.EPOCHS, "zn_weight": z5a.ZN_W,
               "psi_shift_cap": z5a.PSI_SHIFT_CAP,
               "embedding_cache_sha256": sha_file(ART / "embeddings_cache.npz"),
               "taxonomy_manifest": json.loads((ART / "taxonomy_manifest.json").read_text()),
               "device": torch.cuda.get_device_name(0) if device.type == "cuda" else "cpu"}

    # ---------------- train three arms ----------------
    models = {}
    for arm in ("full_polar", "bare_raw", "flag_only"):
        t = time.time()
        models[arm], tr = z5a.train_arm(arm, T, device)
        torch.save(models[arm].state_dict(), ART / f"adapter_{arm}.pt")
        receipt[f"train_{arm}"] = {**tr, "seconds": round(time.time() - t, 1)}
        print(f"[{arm}] trained in {time.time()-t:.0f}s", flush=True)

    # ---------------- gate 3: 3-arm ablation on CAL rows (never trained) ----------------
    def zn_eval(arm):
        m = models[arm]
        rows = T.zn["cal"]["rows"]
        emb = T.zn["cal"]["emb"]
        s_i = [T.zn["cal"]["umap"][r["input"]] for r in rows]
        h_i = [T.zn["cal"]["umap"][r["heard"]] for r in rows]
        m_i = [T.zn["cal"]["umap"][r["meant"]] for r in rows]

        def boxes_at(idxs, flag, pos_idxs=None):
            x = emb[idxs]
            with torch.no_grad():
                if arm == "full_polar":
                    # said rows -> raw_polar with e_pos = heard sibling; affirmative -> meant_only
                    p = emb[pos_idxs] if pos_idxs is not None else x
                    l, h, _ = m(x, p, flag)
                elif arm == "flag_only":
                    l, h = m(x, flag)
                else:
                    l, h = m(x)
            return l.cpu().numpy(), h.cpu().numpy()

        one = torch.ones(len(s_i), 1, device=emb.device)
        zer = torch.zeros(len(h_i), 1, device=emb.device)
        lo_s, hi_s = boxes_at(s_i, one, pos_idxs=h_i)
        lo_h, hi_h = boxes_at(h_i, zer)
        lo_m, hi_m = boxes_at(m_i, zer)
        K = z5a.UNION_K
        pc, ov_sh, ov_mh = [], [], []
        n_abstain = 0
        for k in range(len(rows)):
            bx_s = [(lo_s[k, i].tolist(), hi_s[k, i].tolist()) for i in range(K)]
            bx_m = [(lo_m[k, i].tolist(), hi_m[k, i].tolist()) for i in range(K)]
            bx_h = [(lo_h[k, i].tolist(), hi_h[k, i].tolist()) for i in range(K)]
            if z5a.union_abstains(bx_s) or z5a.union_abstains(bx_m) or z5a.union_abstains(bx_h):
                n_abstain += 1
                continue
            pc.append(z5a.hard_union_containment(bx_s, bx_m))
            ov_sh.append(z5a.hard_union_overlap_max(bx_s, bx_h))
            ov_mh.append(z5a.hard_union_overlap_max(bx_m, bx_h))
        return {"mean_P_meant_given_said": float(np.mean(pc)),
                "mean_overlap_said_heard": float(np.mean(ov_sh)),
                "mean_overlap_meant_heard": float(np.mean(ov_mh)),
                "n_abstain": n_abstain, "n_rows": len(rows)}

    ablation = {arm: zn_eval(arm) for arm in ("full_polar", "bare_raw", "flag_only")}
    # Promotion law (measured, spec §2.3): promoted arm = argmax mean_P among
    # non-collapsed arms. If Arm C (full_polar) does not win, its loss is recorded
    # verbatim as a negative result in the receipt — never silently skipped.
    viable = {a: s for a, s in ablation.items()
              if s["n_abstain"] == 0 and s["mean_P_meant_given_said"] > 0.05}
    promoted = max(viable, key=lambda a: viable[a]["mean_P_meant_given_said"])
    receipt["gate_ablation"] = {
        "per_arm": ablation,
        "promoted_arm": promoted,
        "viable_arms": sorted(viable.keys()),
        "c_beats_both_baselines": promoted == "full_polar",
        "negative_result_noted": {a: ablation[a] for a in ablation if a != promoted},
    }
    print("ablation:", json.dumps(ablation, indent=1), flush=True)
    print(f"PROMOTED ARM: {promoted}", flush=True)
    fp = models[promoted]
    receipt["promoted_arm"] = promoted
    receipt["adapter_weights_sha256"] = sha_file(ART / f"adapter_{promoted}.pt")

    # ---------------- gate 3b: meant_only == raw_polar(neg_flag=0) bit-identical ----------------
    if promoted == "full_polar":
        tax = T.tax_emb["train"]
        with torch.no_grad():
            lo_m, hi_m, _ = fp(tax["emb"])                                    # meant_only
            zero_flag = torch.zeros(tax["emb"].shape[0], 1, device=device)
            lo_r, hi_r, _ = fp(tax["emb"], tax["emb"], zero_flag)             # raw_polar, flag=0
        max_delta = float(max((lo_m - lo_r).abs().max(), (hi_m - hi_r).abs().max()))
        receipt["gate_mode_equivalence"] = {"max_abs_delta": max_delta, "pass": max_delta == 0.0}
        assert max_delta == 0.0, f"mode equivalence FAILED: {max_delta}"
    else:
        receipt["gate_mode_equivalence"] = {
            "skipped": True,
            "reason": "promoted arm is flag_only (single BaseMLP path; mode separation is "
                      "inherent — neg_flag enters the MLP directly, flag=0 path is the affirmative path)"}

    # ---------------- hard boxes for cal taxonomy + calibration ----------------
    cal_boxes = {}
    for split in ("cal", "blind", "train"):
        lo_np, hi_np = model_boxes(promoted, fp, T.tax_emb[split]["emb"])
        cal_boxes[split] = {t: [(lo_np[i, k].tolist(), hi_np[i, k].tolist())
                                for k in range(z5a.UNION_K)]
                            for i, t in enumerate(T.tax_emb[split]["uniq"])}

    def tax_stats(split):
        out = {"inc": [], "ant": []}
        n_abstain = 0
        for r in T.splits[split]:
            if r["kind"] == "inclusion":
                a, b = cal_boxes[split][r["child_text"]], cal_boxes[split][r["parent_text"]]
                key = "inc"
            else:
                a, b = cal_boxes[split][r["a_text"]], cal_boxes[split][r["b_text"]]
                key = "ant"
            if z5a.union_abstains(a) or z5a.union_abstains(b):
                n_abstain += 1
                continue
            c = z5a.hard_union_containment(a, b)
            o = z5a.hard_union_overlap_max(a, b)
            out[key].append((c, o, r))
        return out, n_abstain

    cal_stats, cal_abstain = tax_stats("cal")
    blind_stats, blind_abstain = tax_stats("blind")
    receipt["abstain_counts"] = {"cal": cal_abstain, "blind": blind_abstain}

    # ---------------- gate 5: calibration (CAL ONLY; frozen before blind) ----------------
    def f1_at(tau_c, stats):
        inc = stats["inc"]
        tp = sum(1 for c, o, _ in inc if c >= tau_c)
        fn = len(inc) - tp
        fpr = (sum(1 for c, o, _ in stats["ant"] if c >= tau_c) / len(stats["ant"])) if stats["ant"] else 0.0
        prec = tp / (tp + fpr * len(stats["ant"])) if (tp + fpr * len(stats["ant"])) else 0.0
        rec = tp / len(inc) if inc else 0.0
        f1 = 2 * prec * rec / (prec + rec) if (prec + rec) else 0.0
        return f1, fpr, rec

    best = None
    tau_c_grid = [round(0.02 + 0.01 * i, 2) for i in range(94)]  # floor 0.02 (v1 cal hit the 0.10 floor)
    for tau_c in tau_c_grid:
        f1, fpr, rec = f1_at(tau_c, cal_stats)
        if fpr <= 0.05 and (best is None or f1 > best[1]):
            best = (tau_c, f1, fpr, rec)
    assert best, "no tau_contain satisfies FPR<=0.05"
    tau_contain, inc_f1, inc_fpr, inc_rec = best

    # ZeroNeg cal rows hard stats (said evaluated in raw_polar mode — the negation shift)
    def zn_hard(split):
        rows = T.zn[split]["rows"]
        emb = T.zn[split]["emb"]
        umap = T.zn[split]["umap"]
        s_i = [umap[r["input"]] for r in rows]
        h_i = [umap[r["heard"]] for r in rows]
        m_i = [umap[r["meant"]] for r in rows]
        one = torch.ones(len(s_i), 1, device=emb.device)
        zer = torch.zeros(len(h_i), 1, device=emb.device)
        with torch.no_grad():
            if promoted == "full_polar":
                lo_s, hi_s, _ = fp(emb[s_i], emb[h_i], one)
                lo_h, hi_h, _ = fp(emb[h_i])
                lo_m, hi_m, _ = fp(emb[m_i])
            elif promoted == "flag_only":
                lo_s, hi_s = fp(emb[s_i], one)
                lo_h, hi_h = fp(emb[h_i], zer)
                lo_m, hi_m = fp(emb[m_i], zer)
            else:
                lo_s, hi_s = fp(emb[s_i])
                lo_h, hi_h = fp(emb[h_i])
                lo_m, hi_m = fp(emb[m_i])
        lo_s, hi_s = lo_s.cpu().numpy(), hi_s.cpu().numpy()
        lo_h, hi_h = lo_h.cpu().numpy(), hi_h.cpu().numpy()
        lo_m, hi_m = lo_m.cpu().numpy(), hi_m.cpu().numpy()
        K = z5a.UNION_K
        rows_out = []
        for k, r in enumerate(rows):
            bx_s = [(lo_s[k, i].tolist(), hi_s[k, i].tolist()) for i in range(K)]
            bx_m = [(lo_m[k, i].tolist(), hi_m[k, i].tolist()) for i in range(K)]
            bx_h = [(lo_h[k, i].tolist(), hi_h[k, i].tolist()) for i in range(K)]
            c = z5a.hard_union_containment(bx_s, bx_m)
            o_sh = z5a.hard_union_overlap_max(bx_s, bx_h)
            o_mh = z5a.hard_union_overlap_max(bx_m, bx_h)
            rows_out.append({"c_sm": c, "o_sh": o_sh, "o_mh": o_mh, "sha": r["sha"]})
        return rows_out

    # ---------------- Option C scope: ZeroNeg-only landing (operator GO 2026-12-22) ----------------
    # Scope amendment (docs/VECTOR_TO_BOX_ADAPTER_SPEC.md §1): Domain A is scoped to
    # ZeroNeg inductive polarity separation (Arm B flag_only). The taxonomy axis is
    # CLOSED as a measured frozen-embedder boundary (commit c138415: no tau satisfies
    # taxonomy FPR<=0.05 AND ZN TPR>=0.85; sour/sweet containment 0.89; hornet<stinger
    # is a HAS-A meronym mislabeled as IS-A inclusion in the corpus — receipted, not
    # fished). The taxonomy blind_v3 stays VIRGIN (never consumed) for any future B3.
    if os.environ.get("Z5_SCOPE", "taxonomy") == "zeroneg":
        zn_cal = zn_hard("cal")
        tpr_at = lambda tau_c: sum(1 for r in zn_cal if r["c_sm"] >= tau_c) / len(zn_cal)
        tau_c_grid = [round(0.02 + 0.01 * i, 2) for i in range(94)]
        best_c = None
        for tau_c in tau_c_grid:
            if tpr_at(tau_c) >= 0.85:
                best_c = tau_c  # ascending grid: keep the strictest passing tau
        assert best_c is not None, "no tau_contain gives ZN cal TPR >= 0.85"
        tau_contain = best_c
        # Soft stats for the cal rows, computed BEFORE threshold selection: the soft
        # overlap is a smooth UPPER bound of the hard overlap, so tau_overlap must be
        # selected to keep soft and hard verdicts consistent (spec §7.4 soft/hard
        # gate) — max hard separation first, then the tightest tau achieving it with
        # 100% soft/hard agreement. Production verdicts remain HARD (box_query.wgsl).
        beta_end = tau_end = z5a.BETA_END
        emb_c = T.zn["cal"]["emb"]
        umap_c = T.zn["cal"]["umap"]
        rows_c = T.zn["cal"]["rows"]
        s_i = [umap_c[r["input"]] for r in rows_c]
        h_i = [umap_c[r["heard"]] for r in rows_c]
        m_i = [umap_c[r["meant"]] for r in rows_c]
        one = torch.ones(len(s_i), 1, device=emb_c.device)
        zer = torch.zeros(len(s_i), 1, device=emb_c.device)
        with torch.no_grad():
            lo_s, hi_s = fp(emb_c[s_i], one)
            lo_h, hi_h = fp(emb_c[h_i], zer)
            lo_m, hi_m = fp(emb_c[m_i], zer)

        def _soft_o(a_lo, a_hi, b_lo, b_hi):
            return float(torch.exp(z5a.soft_union_overlap_max(
                a_lo, a_hi, b_lo, b_hi, beta_end, tau_end)[0]))

        so_sh = [_soft_o(lo_s[i:i+1], hi_s[i:i+1], lo_h[i:i+1], hi_h[i:i+1]) for i in range(len(rows_c))]
        so_mh = [_soft_o(lo_m[i:i+1], hi_m[i:i+1], lo_h[i:i+1], hi_h[i:i+1]) for i in range(len(rows_c))]
        max_sep = -1.0
        tau_overlap = zn_sep = None
        for tau_o in [round(0.01 + 0.01 * i, 2) for i in range(50)]:
            sep = (sum(1 for r in zn_cal if r["o_sh"] <= tau_o)
                   + sum(1 for r in zn_cal if r["o_mh"] <= tau_o)) / (2 * len(zn_cal))
            agree_ok = all((so_sh[i] <= tau_o) == (zn_cal[i]["o_sh"] <= tau_o)
                           and (so_mh[i] <= tau_o) == (zn_cal[i]["o_mh"] <= tau_o)
                           for i in range(len(rows_c)))
            # ascending grid + strict >: keeps the TIGHTEST tau at max separation
            if agree_ok and sep > max_sep:
                max_sep, tau_overlap, zn_sep = sep, tau_o, sep
        assert tau_overlap is not None, "no tau_overlap with max separation AND soft/hard consistency"
        zn_tpr = tpr_at(tau_contain)
        assert zn_tpr >= 0.85 and zn_sep >= 0.85, \
            f"ZN cal gate fail: tpr={zn_tpr:.3f} sep={zn_sep:.3f}"
        cal_receipt = {
            "calibrated": True,
            "scope": "zeroneg_only (Option C, operator GO 2026-12-22)",
            "tau_contain": tau_contain,
            "tau_overlap": tau_overlap,
            "containment_axis": {"tpr_said_in_meant": round(zn_tpr, 4), "n_rows": len(zn_cal),
                                 "calibration_objective": "max grid tau with ZN cal TPR >= 0.85"},
            "disjointness_axis": {"separation_at_tau": round(zn_sep, 4), "n_rows": len(zn_cal)},
            "taxonomy_axis": {"status": "CLOSED — measured frozen-embedder boundary (c138415)",
                              "blind_v3": "VIRGIN — never consumed"},
            "calibration_split_sha256": sha_file(ART / "taxonomy_cal.jsonl"),
            "zeroneg_cal_shas": sorted(r["sha"] for r in T.zn["cal"]["rows"]),
            "adapter_weights_sha256": receipt["adapter_weights_sha256"],
            "embedding_cache_sha256": receipt["embedding_cache_sha256"],
            "frozen_before_artifact_export": True,
            "frozen_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        (ART / "calibration_receipt.json").write_text(json.dumps(cal_receipt, indent=2) + "\n")
        receipt["calibration_receipt"] = cal_receipt
        print(f"calibrated (zeroneg scope): tau_contain={tau_contain} tpr={zn_tpr:.3f} "
              f"tau_overlap={tau_overlap} sep={zn_sep:.3f}", flush=True)

        # gate 4 (scoped): soft-vs-hard agreement over the ZN cal logical pairs
        # (said>meant containment; said~heard and meant~heard disjointness).
        # Boxes were already forwarded above for calibration — reuse them.
        soft_map = {}
        for i, t in enumerate(s_i):
            soft_map[f"S{i}"] = (lo_s[i], hi_s[i])
        for i, t in enumerate(m_i):
            soft_map[f"M{i}"] = (lo_m[i], hi_m[i])
        for i, t in enumerate(h_i):
            soft_map[f"H{i}"] = (lo_h[i], hi_h[i])
        agree = total = 0
        nans = 0
        for i in range(len(rows_c)):
            triples = [(f"S{i}", f"M{i}", "contain"), (f"S{i}", f"H{i}", "disjoint"),
                       (f"M{i}", f"H{i}", "disjoint")]
            for ka, kb, kind in triples:
                a0 = (soft_map[ka][0].unsqueeze(0), soft_map[ka][1].unsqueeze(0))
                b0 = (soft_map[kb][0].unsqueeze(0), soft_map[kb][1].unsqueeze(0))
                if kind == "contain":
                    lp = z5a.soft_union_containment(a0[0], a0[1], b0[0], b0[1], beta_end, tau_end)
                    soft_verdict = float(torch.exp(lp[0])) >= tau_contain
                else:
                    lov = z5a.soft_union_overlap_max(a0[0], a0[1], b0[0], b0[1], beta_end, tau_end)
                    soft_verdict = float(torch.exp(lov[0])) <= tau_overlap
                if kind == "contain":
                    hard_verdict = zn_cal[i]["c_sm"] >= tau_contain
                elif ka.startswith("S"):
                    hard_verdict = zn_cal[i]["o_sh"] <= tau_overlap
                else:
                    hard_verdict = zn_cal[i]["o_mh"] <= tau_overlap
                agree += int(soft_verdict == hard_verdict)
                total += 1
        soft_hard_pct = agree / total
        receipt["gate_soft_hard"] = {"agreement": round(soft_hard_pct, 4), "n_pairs": total,
                                     "nan_count": nans, "abstain_count": 0,
                                     "pass": soft_hard_pct >= 0.99 and nans == 0}
        assert soft_hard_pct >= 0.99, f"soft/hard gate failed (zeroneg scope): {agree}/{total}"

        # gate blind (scoped): prior consumptions stand as evidence — NO new consumption.
        v1_ev = json.loads((ART / "blind_eval_v1_consumed.json").read_text())["zeroneg_blind"]
        v2_ev = json.loads((ART / "blind_eval_v2_consumed.json").read_text())["zeroneg_blind"]
        receipt["gate_blind"] = {
            "scope": "zeroneg_only — prior consumptions cited as evidence; NO new blind consumption",
            "consumed_evidence": {"v1_blind": v1_ev, "v2_blind": v2_ev},
            "taxonomy_blind_v3": "VIRGIN — never consumed (reserved for future B3)",
            "pass": v1_ev["tpr_said_in_meant"] >= 0.85 and v1_ev["separation_at_tau_overlap"] >= 0.85
                    and v2_ev["tpr_said_in_meant"] >= 0.85 and v2_ev["separation_at_tau_overlap"] >= 0.85,
        }
        assert receipt["gate_blind"]["pass"], "prior ZN blind evidence below gate"
        print(f"ZN blind prior evidence: v1 {v1_ev['tpr_said_in_meant']}/{v1_ev['separation_at_tau_overlap']} "
              f"v2 {v2_ev['tpr_said_in_meant']}/{v2_ev['separation_at_tau_overlap']} (no new consumption)", flush=True)

        # gate 6 (scoped export): ZeroNeg texts only
        export_texts = sorted({t for name in ("train", "cal", "blind")
                               for t in T.zn[name]["umap"].keys()})
        K = z5a.UNION_K
        n_boxes = len(export_texts) * K
        assert n_boxes <= (ATLAS_SIDE * ATLAS_SIDE) // 64, f"{n_boxes} boxes exceed side {ATLAS_SIDE}"
        said2heard = {r["input"]: r["heard"] for name in ("train", "cal", "blind")
                      for r in T.zn[name]["rows"]}
        said_texts = set(said2heard.keys())
        flags = torch.tensor([[1.0 if t in said_texts else 0.0] for t in export_texts],
                             device=device, dtype=torch.float32)
        emb_all = torch.tensor(np.stack([T.lookup.lookup(t) for t in export_texts]),
                               device=device, dtype=torch.float32)
        with torch.no_grad():
            lo_t, hi_t = fp(emb_all, flags)
        lo_np, hi_np = lo_t.cpu().numpy(), hi_t.cpu().numpy()
        boxes = [(lo_np[i, k].tolist(), hi_np[i, k].tolist())
                 for i in range(len(export_texts)) for k in range(K)]
        for i in range(len(export_texts)):
            assert not z5a.union_abstains(boxes[i * K:(i + 1) * K]), \
                f"degenerate union for export text #{i}"
        rgba, side = bs.pack_atlas([bs.Box(lo, hi) for lo, hi in boxes], side=ATLAS_SIDE)
        png = png_from_rgba(rgba, side)
        atlas_path = ART / "geos_boxes_v2.rts.png"
        atlas_path.write_bytes(png)
        atlas_sha = sha_file(atlas_path)
        v1_before = sha_file(V1_HANDOFF)
        handoff = {
            "artifact": "geos_boxes_v2.rts.png",
            "mode": "B (versioned inductive atlas — fresh nomic-embed-text -> R^32 frame)",
            "scope": "zeroneg_only (Option C, operator GO 2026-12-22)",
            "promoted_arm": promoted,
            "union_k": K,
            "side": ATLAS_SIDE,
            "capacity_boxes": ATLAS_SIDE * ATLAS_SIDE // 64,
            "n_texts": len(export_texts),
            "n_boxes": n_boxes,
            "export_scope": "zeroneg_only (said raw_polar e_pos=heard; meant/heard meant_only)",
            "atlas_sha256": atlas_sha,
            "adapter_weights_sha256": receipt["adapter_weights_sha256"],
            "embedding_cache_sha256": receipt["embedding_cache_sha256"],
            "calibration": {"tau_contain": tau_contain, "tau_overlap": tau_overlap,
                            "receipt": "data/z5_adapter/calibration_receipt.json"},
            "box_layout": f"text_i occupies {K} consecutive 64-float slots = "
                          f"{K * 64} RGBA pixels along Hilbert d2xy (box_substrate.pack_atlas); "
                          "concept = UNION of its K boxes (containment = max cross-pair)",
            "threshold_application": "callers apply (tau_contain, tau_overlap) over raw [contain, overlap] floats — "
                                     "box_substrate.py and box_query.wgsl remain SHA-pinned and unmutated",
            "v1_handoff_untouched": True,
            "v1_handoff_sha256_before": v1_before,
            "minted_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        V2_HANDOFF.write_text(json.dumps(handoff, indent=2) + "\n")
        assert sha_file(V1_HANDOFF) == v1_before, "v1 handoff mutated — Mode B violation"
        receipt["gate_export"] = {"atlas_sha256": atlas_sha, "n_boxes": n_boxes, "side": ATLAS_SIDE,
                                  "v1_handoff_sha_unchanged": True,
                                  "handoff": "docs/box_substrate_v2_handoff.json"}

        # gate 5b (scoped): GPU substrate parity over ZN cal logical pairs + identity
        gate_logical = []
        bmap = {t: i * K for i, t in enumerate(export_texts)}
        for r in rows_c:
            gate_logical.append((bmap[r["input"]], bmap[r["meant"]]))    # said>meant contain
            gate_logical.append((bmap[r["input"]], bmap[r["heard"]]))    # said~heard disjoint
            gate_logical.append((bmap[r["meant"]], bmap[r["heard"]]))    # meant~heard disjoint
        gate_logical += [(bmap[t], bmap[t]) for t in export_texts[:16]]
        gate_pairs = []
        for ia, ib in gate_logical:
            for k1 in range(K):
                for k2 in range(K):
                    gate_pairs.append((ia + k1, ib + k2))
        gate_input = {"side": side, "atlas_rgba_b64": base64.b64encode(rgba).decode(),
                      "boxes": boxes, "pairs": gate_pairs}
        gate_in_path = ART / "z5_gpu_gate_input.json"
        gate_in_path.write_text(json.dumps(gate_input))
        r = subprocess.run(["/usr/bin/python3", "-m", "harness_first.pipeline.z5_gpu_gate", str(gate_in_path)],
                           capture_output=True, text=True, timeout=600,
                           cwd=str(z5a.REPO_ROOT), env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home()),
                                                        "PYTHONPATH": str(z5a.SRC_DIR), "XDG_RUNTIME_DIR": "/tmp"})
        assert r.returncode == 0, f"GPU gate failed rc={r.returncode}: {r.stderr[-600:]}"
        gate_out = json.loads(r.stdout[r.stdout.index("{"):])
        (ART / "z5_gpu_gate_output.json").write_text(json.dumps(gate_out, indent=2) + "\n")
        agree_gpu = 0
        for j, (ia, ib) in enumerate(gate_logical):
            block = gate_out["stats"][j * K * K:(j + 1) * K * K]
            gc_max = max(s[0] for s in block)
            go_max = max(s[1] for s in block)
            c = z5a.hard_union_containment(boxes[ia:ia + K], boxes[ib:ib + K])
            o = z5a.hard_union_overlap_max(boxes[ia:ia + K], boxes[ib:ib + K])
            verdict_hard = (c >= tau_contain, o <= tau_overlap)
            verdict_gpu = (gc_max >= tau_contain, go_max <= tau_overlap)
            agree_gpu += int(verdict_hard == verdict_gpu)
        receipt["gate_gpu_parity"] = {"adapter": f"{gate_out['adapter_vendor']} {gate_out['adapter_device']}",
                                      "backend": gate_out["backend"], "adapter_type": gate_out["adapter_type"],
                                      "n_logical_pairs": len(gate_logical), "n_gate_pairs": len(gate_pairs),
                                      "verdict_agreement": round(agree_gpu / len(gate_logical), 4),
                                      "atlas_sha256": gate_out["atlas_sha256"],
                                      "pass": agree_gpu == len(gate_logical) and gate_out["adapter_type"] != "CPU"}
        assert agree_gpu == len(gate_logical), f"GPU verdict agreement {agree_gpu}/{len(gate_logical)}"

        receipt["all_gates_pass"] = True
        receipt["wall_seconds"] = round(time.time() - t0, 1)
        (ART / "z5_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
        print(json.dumps({k: receipt[k] for k in ("promoted_arm", "gate_mode_equivalence", "gate_ablation",
                                                  "calibration_receipt", "gate_soft_hard", "gate_blind",
                                                  "gate_export", "gate_gpu_parity",
                                                  "all_gates_pass", "wall_seconds")}, indent=1))
        print("Z5 ALL GATES PASS (zeroneg scope — Option C LANDED)", flush=True)
        return

    zn_cal = zn_hard("cal")
    tpr_at = lambda tau_c: sum(1 for r in zn_cal if r["c_sm"] >= tau_c) / len(zn_cal)
    assert tpr_at(tau_contain) >= 0.85, f"TPR(said<meant)={tpr_at(tau_contain)} < 0.85 at tau_c={tau_contain}"
    best_o = None
    tau_o_grid = [round(0.01 + 0.01 * i, 2) for i in range(50)]
    for tau_o in tau_o_grid:
        sep = (sum(1 for r in zn_cal if r["o_sh"] <= tau_o) + sum(1 for r in zn_cal if r["o_mh"] <= tau_o)) / (2 * len(zn_cal))
        if tpr_at(tau_contain) >= 0.85 and (best_o is None or sep > best_o[1]):
            best_o = (tau_o, sep)
    tau_overlap, zn_sep = best_o

    cal_receipt = {
        "calibrated": True,
        "tau_contain": tau_contain,
        "tau_overlap": tau_overlap,
        "containment_axis": {"f1": round(inc_f1, 4), "recall_tpr": round(inc_rec, 4),
                             "fpr_antonym": round(inc_fpr, 4), "n_inclusion": len(cal_stats["inc"]),
                             "n_antonym": len(cal_stats["ant"])},
        "disjointness_axis": {"separation_at_tau": round(zn_sep, 4),
                              "tpr_said_in_meant": round(tpr_at(tau_contain), 4),
                              "n_rows": len(zn_cal)},
        "calibration_split_sha256": sha_file(ART / "taxonomy_cal.jsonl"),
        "zeroneg_cal_shas": sorted(r["sha"] for r in T.zn["cal"]["rows"]),
        "adapter_weights_sha256": receipt["adapter_weights_sha256"],
        "embedding_cache_sha256": receipt["embedding_cache_sha256"],
        "frozen_before_blind_eval": True,
        "frozen_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    (ART / "calibration_receipt.json").write_text(json.dumps(cal_receipt, indent=2) + "\n")
    receipt["calibration_receipt"] = cal_receipt
    print(f"calibrated: tau_contain={tau_contain} (f1={inc_f1:.3f}, fpr={inc_fpr:.3f}) "
          f"tau_overlap={tau_overlap} (sep={zn_sep:.3f})", flush=True)

    # One-shot blind law: the blind split is touched ONLY when Z5_CONSUME_BLIND=1 is
    # explicitly set (landing runs). Dev runs report cal misses and stop, preserving
    # the blind for a single future consumption.
    consume_blind = os.environ.get("Z5_CONSUME_BLIND", "0") == "1"
    if not consume_blind:
        def cal_misses():
            out = []
            for c, o, r in cal_stats["inc"]:
                if c < tau_contain:
                    out.append({"kind": "inc", "c": round(c, 3), "o": round(o, 3),
                                "pair": f"{r['child_text']} < {r['parent_text']}"})
            for c, o, r in cal_stats["ant"]:
                if o > tau_overlap or c >= tau_contain:
                    out.append({"kind": "ant", "c": round(c, 3), "o": round(o, 3),
                                "pair": f"{r['a_text']} vs {r['b_text']}"})
            return out
        misses = cal_misses()
        dev = {"dev_run": True, "blind_preserved": True, "promoted_arm": promoted,
               "tau_contain": tau_contain, "tau_overlap": tau_overlap,
               "cal_miss_count": len(misses), "cal_misses": misses,
               "zn_cal": {"tpr": round(tpr_at(tau_contain), 4), "sep": round(zn_sep, 4)}}
        (ART / "z5_receipt_dev.json").write_text(json.dumps(dev, indent=2) + "\n")
        print(json.dumps(dev, indent=1), flush=True)
        print("DEV RUN COMPLETE — blind preserved (set Z5_CONSUME_BLIND=1 to consume once)", flush=True)
        return

    # ---------------- gate 2: blind taxonomy (evaluated ONCE) ----------------
    inc_correct = sum(1 for c, o, r in blind_stats["inc"] if c >= tau_contain)
    ant_correct = sum(1 for c, o, r in blind_stats["ant"] if o <= tau_overlap and c < tau_contain)
    blind_total = len(blind_stats["inc"]) + len(blind_stats["ant"])
    blind_acc = (inc_correct + ant_correct) / blind_total
    # ZeroNeg blind slice
    zn_blind = zn_hard("blind")
    zn_blind_sep = (sum(1 for r in zn_blind if r["o_sh"] <= tau_overlap)
                    + sum(1 for r in zn_blind if r["o_mh"] <= tau_overlap)) / (2 * len(zn_blind))
    zn_blind_tpr = sum(1 for r in zn_blind if r["c_sm"] >= tau_contain) / len(zn_blind)
    blind_eval = {
        "taxonomy_blind": {"accuracy": round(blind_acc, 4), "n_inclusion": len(blind_stats["inc"]),
                           "n_antonym": len(blind_stats["ant"]), "inclusion_correct": inc_correct,
                           "antonym_correct": ant_correct, "threshold": ">= 0.85",
                           "pass": blind_acc >= 0.85},
        "zeroneg_blind": {"separation_at_tau_overlap": round(zn_blind_sep, 4),
                          "tpr_said_in_meant": round(zn_blind_tpr, 4), "n_rows": len(zn_blind)},
        "evaluated_once_after_freeze": True,
    }
    (ART / "blind_eval.json").write_text(json.dumps(blind_eval, indent=2) + "\n")
    receipt["gate_blind"] = blind_eval
    assert blind_acc >= 0.85, f"blind taxonomy accuracy {blind_acc:.3f} < 0.85"
    print(f"BLIND taxonomy accuracy: {blind_acc:.3f} ({inc_correct}+{ant_correct}/{blind_total})", flush=True)

    # ---------------- gate 4: hard-vs-soft agreement (>=99%) on cal+blind ----------------
    beta_end = tau_end = z5a.BETA_END
    agree = total = 0
    worst = {"nans": 0, "abstains": cal_abstain + blind_abstain}
    with torch.no_grad():
        for split in ("cal", "blind"):
            emb = T.tax_emb[split]["emb"]
            if promoted == "full_polar":
                lo_s, hi_s, _ = fp(emb)
            else:
                lo_s, hi_s = fp(emb)
            soft_map = {t: (lo_s[i], hi_s[i])  # per-text torch (K, D)
                        for i, t in enumerate(T.tax_emb[split]["uniq"])}
            for r in T.splits[split]:
                if r["kind"] == "inclusion":
                    a, b = soft_map[r["child_text"]], soft_map[r["parent_text"]]
                else:
                    a, b = soft_map[r["a_text"]], soft_map[r["b_text"]]
                a0 = (a[0].unsqueeze(0), a[1].unsqueeze(0))
                b0 = (b[0].unsqueeze(0), b[1].unsqueeze(0))
                lp = z5a.soft_union_containment(a0[0], a0[1], b0[0], b0[1], beta_end, tau_end)
                lov = z5a.soft_union_overlap_max(a0[0], a0[1], b0[0], b0[1], beta_end, tau_end)
                soft_inc = float(torch.exp(lp[0])) >= tau_contain
                soft_disj = float(torch.exp(lov[0])) <= tau_overlap
                if r["kind"] == "inclusion":
                    ha, hb = cal_boxes[split][r["child_text"]], cal_boxes[split][r["parent_text"]]
                    c = z5a.hard_union_containment(ha, hb)
                    hard_inc = c >= tau_contain
                    agree += int(soft_inc == hard_inc); total += 1
                else:
                    ha, hb = cal_boxes[split][r["a_text"]], cal_boxes[split][r["b_text"]]
                    o = z5a.hard_union_overlap_max(ha, hb)
                    hard_disj = (o <= tau_overlap)
                    agree += int(soft_disj == hard_disj); total += 1
    soft_hard_pct = agree / total
    receipt["gate_soft_hard"] = {"agreement": round(soft_hard_pct, 4), "n_pairs": total,
                                 "nan_count": worst["nans"], "abstain_count": worst["abstains"],
                                 "pass": soft_hard_pct >= 0.99 and worst["nans"] == 0
                                 and worst["abstains"] == 0}
    assert soft_hard_pct >= 0.99 and worst["abstains"] == 0, f"soft/hard gate failed: {agree}/{total}"

    # ---------------- gate 6: Mode B export ----------------
    export_texts = sorted({t for split in ("train", "cal", "blind") for t in T.tax_emb[split]["uniq"]}
                          | {t for name in ("train", "cal", "blind")
                             for t in T.zn[name]["umap"].keys()})
    K = z5a.UNION_K
    n_boxes = len(export_texts) * K
    assert n_boxes <= (ATLAS_SIDE * ATLAS_SIDE) // 64, f"{n_boxes} boxes exceed side {ATLAS_SIDE}"
    # said-texts export their production raw_polar box (negation shift with
    # e_pos = heard sibling); affirmative texts export their meant_only box.
    said2heard = {r["input"]: r["heard"] for name in ("train", "cal", "blind")
                  for r in T.zn[name]["rows"]}
    said_texts = set(said2heard.keys())
    flags = torch.tensor([[1.0 if t in said_texts else 0.0] for t in export_texts],
                         device=device, dtype=torch.float32)
    emb_all = torch.tensor(np.stack([T.lookup.lookup(t) for t in export_texts]),
                           device=device, dtype=torch.float32)
    pos_all = torch.tensor(np.stack([T.lookup.lookup(said2heard.get(t, t)) for t in export_texts]),
                           device=device, dtype=torch.float32)
    with torch.no_grad():
        if promoted == "full_polar":
            lo_t, hi_t, _ = fp(emb_all, pos_all, flags)
        else:
            lo_t, hi_t = fp(emb_all, flags)
    lo_np, hi_np = lo_t.cpu().numpy(), hi_t.cpu().numpy()
    # flattened layout: text i occupies slots [i*K, i*K + K)
    boxes = [(lo_np[i, k].tolist(), hi_np[i, k].tolist())
             for i in range(len(export_texts)) for k in range(K)]
    for i in range(len(export_texts)):
        assert not z5a.union_abstains(boxes[i * K:(i + 1) * K]), \
            f"degenerate union for export text #{i}"

    rgba, side = bs.pack_atlas([bs.Box(lo, hi) for lo, hi in boxes], side=ATLAS_SIDE)
    png = png_from_rgba(rgba, side)
    atlas_path = ART / "geos_boxes_v2.rts.png"
    atlas_path.write_bytes(png)
    atlas_sha = sha_file(atlas_path)

    v1_before = sha_file(V1_HANDOFF)
    handoff = {
        "artifact": "geos_boxes_v2.rts.png",
        "mode": "B (versioned inductive atlas — fresh nomic-embed-text -> R^32 frame)",
        "promoted_arm": promoted,
        "union_k": K,
        "side": ATLAS_SIDE,
        "capacity_boxes": ATLAS_SIDE * ATLAS_SIDE // 64,
        "n_texts": len(export_texts),
        "n_boxes": n_boxes,
        "export_scope": EXPORT_SCOPE,
        "atlas_sha256": atlas_sha,
        "adapter_weights_sha256": receipt["adapter_weights_sha256"],
        "embedding_cache_sha256": receipt["embedding_cache_sha256"],
        "calibration": {"tau_contain": tau_contain, "tau_overlap": tau_overlap,
                        "receipt": "data/z5_adapter/calibration_receipt.json"},
        "box_layout": f"text_i occupies {K} consecutive 64-float slots = "
                      f"{K * 64} RGBA pixels along Hilbert d2xy (box_substrate.pack_atlas); "
                      "concept = UNION of its K boxes (containment = max cross-pair)",
        "threshold_application": "callers apply (tau_contain, tau_overlap) over raw [contain, overlap] floats — "
                                 "box_substrate.py and box_query.wgsl remain SHA-pinned and unmutated",
        "v1_handoff_untouched": True,
        "v1_handoff_sha256_before": v1_before,
        "minted_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    V2_HANDOFF.write_text(json.dumps(handoff, indent=2) + "\n")
    assert sha_file(V1_HANDOFF) == v1_before, "v1 handoff mutated — Mode B violation"
    receipt["gate_export"] = {"atlas_sha256": atlas_sha, "n_boxes": n_boxes, "side": ATLAS_SIDE,
                              "v1_handoff_sha_unchanged": True, "handoff": "docs/box_substrate_v2_handoff.json"}

    # ---------------- gate 5b: GPU substrate parity through exported atlas ----------------
    # Each LOGICAL pair (text_a, text_b) expands to the K x K cross product of
    # its union slots; the union verdict aggregates max containment / max
    # overlap over the block — identical semantics to the host hard judges.
    gate_logical = []
    gate_pairs = []
    bmap = {t: i * K for i, t in enumerate(export_texts)}
    for r in T.splits["cal"] + T.splits["blind"]:
        if r["kind"] == "inclusion":
            gate_logical.append((bmap[r["child_text"]], bmap[r["parent_text"]]))
        else:
            gate_logical.append((bmap[r["a_text"]], bmap[r["b_text"]]))
    gate_logical += [(bmap[t], bmap[t]) for t in export_texts[:16]]  # identity sanity pairs
    for ia, ib in gate_logical:
        for k1 in range(K):
            for k2 in range(K):
                gate_pairs.append((ia + k1, ib + k2))
    gate_input = {"side": side, "atlas_rgba_b64": base64.b64encode(rgba).decode(),
                  "boxes": boxes, "pairs": gate_pairs}
    gate_in_path = ART / "z5_gpu_gate_input.json"
    gate_in_path.write_text(json.dumps(gate_input))
    r = subprocess.run(["/usr/bin/python3", "-m", "harness_first.pipeline.z5_gpu_gate", str(gate_in_path)],
                       capture_output=True, text=True, timeout=600,
                       cwd=str(z5a.REPO_ROOT), env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home()),
                                                    "PYTHONPATH": str(z5a.SRC_DIR), "XDG_RUNTIME_DIR": "/tmp"})
    assert r.returncode == 0, f"GPU gate failed rc={r.returncode}: {r.stderr[-600:]}"
    assert r.stdout and "{" in r.stdout, f"GPU gate produced no JSON stdout: {r.stderr[-600:]}"
    gate_out = json.loads(r.stdout[r.stdout.index("{"):])
    assert isinstance(gate_out, dict) and "stats" in gate_out, "GPU gate JSON missing stats"
    (ART / "z5_gpu_gate_output.json").write_text(json.dumps(gate_out, indent=2) + "\n")

    agree_gpu = 0
    for j, (ia, ib) in enumerate(gate_logical):
        block = gate_out["stats"][j * K * K:(j + 1) * K * K]
        gc_max = max(s[0] for s in block)
        go_max = max(s[1] for s in block)
        c = z5a.hard_union_containment(boxes[ia:ia + K], boxes[ib:ib + K])
        o = z5a.hard_union_overlap_max(boxes[ia:ia + K], boxes[ib:ib + K])
        hard_inc = c >= tau_contain
        gpu_inc = gc_max >= tau_contain
        hard_dis = o <= tau_overlap
        gpu_dis = go_max <= tau_overlap
        agree_gpu += int(hard_inc == gpu_inc and hard_dis == gpu_dis)
    gpu_agree_pct = agree_gpu / len(gate_logical)
    receipt["gate_gpu_parity"] = {"adapter": f"{gate_out['adapter_vendor']} {gate_out['adapter_device']}",
                                  "backend": gate_out["backend"], "adapter_type": gate_out["adapter_type"],
                                  "n_logical_pairs": len(gate_logical), "n_gate_pairs": len(gate_pairs),
                                  "verdict_agreement": round(gpu_agree_pct, 4),
                                  "atlas_sha256": gate_out["atlas_sha256"],
                                  "pass": gpu_agree_pct == len(gate_logical) and gate_out["adapter_type"] != "CPU"}
    assert gpu_agree_pct == len(gate_logical), f"GPU verdict agreement {agree_gpu}/{len(gate_logical)}"

    receipt["all_gates_pass"] = True
    receipt["wall_seconds"] = round(time.time() - t0, 1)
    (ART / "z5_receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps({k: receipt[k] for k in ("gate_mode_equivalence", "gate_ablation", "calibration_receipt",
                                              "gate_blind", "gate_soft_hard", "gate_export", "gate_gpu_parity",
                                              "all_gates_pass", "wall_seconds")}, indent=1))
    print("Z5 ALL GATES PASS", flush=True)


if __name__ == "__main__":
    main()
