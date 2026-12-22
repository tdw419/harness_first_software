"""z5_adapter.py — Z5: Vector -> Box Adapter (Domain A semantic deduction on substrate).

Implements docs/VECTOR_TO_BOX_ADAPTER_SPEC.md end to end:
  - BaseMLP(768->256->64) + gated N_psi(2304->256->64) negation-shift operator
    (spec §3.1: 213,824 + 607,040 = 820,864 params, softplus sizes);
  - two non-conflated modes (spec §2.2): meant_only (base only) and raw_polar
    (gated shift; reduces identically to meant_only when neg_flag == 0);
  - composite Gumbel soft-box loss (spec §3.2): taxonomy inclusion BCE +
    antonym disjointness BCE + PairRecord margin + ZeroNeg triple;
  - annealing beta=tau 0.10 hold 70% -> log-anneal to 0.01 (spec §3.3);
  - 3-arm ablation (bare_raw / flag_only / full_polar) on held-out cal rows (spec §2.3);
  - calibration grid-search -> calibration_receipt.json (spec §5), then blind eval ONCE;
  - Mode B export: geos_boxes_v2.rts.png (side 512) + docs/box_substrate_v2_handoff.json
    (spec §6.2) with hard-vs-soft parity assert BEFORE packing;
  - final GPU gate: exported atlas through the Z3 canonical Vulkan runner (spec §7.5).

Runs under .venv-train (torch CUDA). Embeddings come ONLY from the SHA-pinned cache
(Ollama stopped during training). LEAK LAW: weight updates see train rows only.
"""
from __future__ import annotations

import hashlib
import json
import math
import random
import struct
import sys
import time
import zlib
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

REPO_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = REPO_ROOT / "src"
sys.path.insert(0, str(SRC_DIR))

from harness_first.pipeline import box_substrate as bs  # noqa: E402
from harness_first.pipeline import z5_data  # noqa: E402
from harness_first.pipeline.z5_embed import EmbedLookup, Z5_DATA_DIR  # noqa: E402

ART = Z5_DATA_DIR
D = bs.D
E_DIM = 768
TRAIN_SEED = 20261220
EPOCHS = 700
LR = 1e-3
ZN_W = 1.0             # ZeroNeg triple weight; same budget applied to ALL arms
PSI_SHIFT_CAP = 2.0    # tanh bound on the N_psi shift: prevents runaway deltas
# Antonym loss (v2): direct overlap hinge instead of BCE. Boundary receipt diagnosis:
# gradable adjective antonyms are near-neighbors in frozen nomic space; the BCE
# gradient vanishes once overlap is small-but-nonzero, leaving residual overlap
# (sour/sweet o=0.31, fragrant/fetid o=0.33) that breaks the disjointness verdict.
# The hinge applies constant pressure until overlap <= ANT_EPS.
ANT_EPS = 0.02
ANT_W = 4.0
# Multi-box union architecture (v3, 2026-12-22): each phrase maps to UNION_K
# boxes; a concept is the UNION of its boxes. Boundary-receipt diagnosis: broad
# multi-modal categories (beverage, gem) and gradable-adjective antonyms need
# non-convex geometry that a single axis-aligned box cannot express. Keeping
# D=64 (spec §3.1 width) preserves the Mode B atlas format and the Z3 GPU-gate
# contract; only the per-text slot count grows (K=2). Judge semantics:
# containment(child, union(p)) = max over cross pairs; disjointness = max
# cross-pair overlap (unions disjoint iff every pairwise overlap is ~0).
UNION_K = 2
BETA_START, TAU_START = 0.10, 0.10
BETA_END, TAU_END = 0.01, 0.01
ANNEAL_FRACTION = 0.30  # final 30% of epochs log-anneal (spec §3.3)
PAIR_SUBSAMPLE = 1500   # full pair pool
PR_MARGIN = 0.60        # containment margin for hold pairs; (1 - margin) ceiling for flip


# ---------------------------------------------------------------- model

class BaseMLP(nn.Module):
    """Linear(768,256) -> LN -> GELU -> Linear(256, K*2*64): union raw output."""

    def __init__(self, in_dim=E_DIM):
        super().__init__()
        self.fc1 = nn.Linear(in_dim, 256)
        self.ln = nn.LayerNorm(256)
        self.fc2 = nn.Linear(256, UNION_K * 2 * D)

    def forward(self, x):
        return self.fc2(F.gelu(self.ln(self.fc1(x))))


class Npsi(nn.Module):
    """Linear(2304,256) -> LN -> GELU -> Linear(256, K*2*64): union shift output."""

    def __init__(self, in_dim=3 * E_DIM):
        super().__init__()
        self.fc1 = nn.Linear(in_dim, 256)
        self.ln = nn.LayerNorm(256)
        self.fc2 = nn.Linear(256, UNION_K * 2 * D)

    def forward(self, e_raw, e_pos, e_delta):
        return self.fc2(F.gelu(self.ln(self.fc1(torch.cat([e_raw, e_pos, e_delta], dim=-1)))))


def boxes_from_raw(raw64):
    """(N, K*2D) raw -> (lo, hi) each (N, K, D) with hi = lo + softplus(size)."""
    r = raw64.reshape(raw64.shape[0], UNION_K, 2 * D)
    lo, size = r[..., :D], r[..., D:]
    return lo, lo + F.softplus(size)


class FullPolarAdapter(nn.Module):
    """Arm C: BaseMLP(e_pos) + neg_flag * N_psi(e_raw, e_pos, e_delta)."""

    def __init__(self):
        super().__init__()
        self.base = BaseMLP()
        self.npsi = Npsi()

    def forward(self, e_pos, e_raw=None, neg_flag=None):
        base64 = self.base(e_pos)
        if e_raw is None or neg_flag is None or float(neg_flag.reshape(-1)[0]) == 0.0:
            lo, hi = boxes_from_raw(base64)
            return lo, hi, base64
        delta64 = self.npsi(e_raw, e_pos, e_raw - e_pos)
        delta64 = PSI_SHIFT_CAP * torch.tanh(delta64)  # bounded shift operator
        raw = base64 + neg_flag * delta64  # (N, K*2D); layout [lo|size] per K block
        lo, hi = boxes_from_raw(raw)
        return lo, hi, raw


class BareRawAdapter(nn.Module):
    """Arm A: BaseMLP(e_raw) only."""

    def __init__(self):
        super().__init__()
        self.base = BaseMLP()

    def forward(self, e_raw):
        return boxes_from_raw(self.base(e_raw))


class FlagOnlyAdapter(nn.Module):
    """Arm B: BaseMLP([e_raw, neg_flag])."""

    def __init__(self):
        super().__init__()
        self.base = BaseMLP(E_DIM + 1)

    def forward(self, e_raw, neg_flag):
        if not torch.is_tensor(neg_flag):
            flag = torch.full((e_raw.shape[0], 1), float(neg_flag),
                              device=e_raw.device, dtype=e_raw.dtype)
        else:
            flag = neg_flag.reshape(-1, 1).to(device=e_raw.device, dtype=e_raw.dtype)
            if flag.shape[0] == 1 and e_raw.shape[0] > 1:
                flag = flag.expand(e_raw.shape[0], 1)
        return boxes_from_raw(self.base(torch.cat([e_raw, flag.to(e_raw.dtype)], dim=-1)))


# ------------------------------------------------------- soft Gumbel box math

def soft_logaddexp_max(a, b, beta):
    """Smooth max(a, b) = beta * logaddexp(a/beta, b/beta)."""
    return beta * torch.logaddexp(a / beta, b / beta)


def soft_logaddexp_min(a, b, beta):
    """Smooth min(a, b) = -beta * logaddexp(-a/beta, -b/beta)."""
    return -beta * torch.logaddexp(-a / beta, -b / beta)


def soft_log_vol(lo, hi, tau):
    """log Vol_soft = sum_i log(tau * softplus((hi_i - lo_i)/tau)) (spec §3.2)."""
    return torch.sum(torch.log(tau * F.softplus((hi - lo) / tau) + 1e-30), dim=-1)


def soft_pair_stats(lo_a, hi_a, lo_b, hi_b, beta, tau):
    """Returns (logP(B|A), logOverlap(B,A)) with smooth intersection bounds.

    Reference volumes are smoothed the SAME way as the intersection (the smooth
    max/min carries a +beta*ln2 / -beta*ln2 bias at equality; comparing
    smoothed-intersection to RAW bounds compounds that bias across 32 dims and
    breaks identity, so both sides get the identical bias and it cancels).
    """
    z_lo = soft_logaddexp_max(lo_a, lo_b, beta)
    z_hi = soft_logaddexp_min(hi_a, hi_b, beta)
    log_vol_i = soft_log_vol(z_lo, z_hi, tau)
    bias = beta * math.log(2.0)
    log_vol_a = soft_log_vol(lo_a + bias, hi_a - bias, tau)
    log_vol_b = soft_log_vol(lo_b + bias, hi_b - bias, tau)
    log_p = log_vol_i - log_vol_a
    log_ov = log_vol_i - torch.minimum(log_vol_a, log_vol_b)
    return log_p, log_ov


def soft_union_containment(lo_c, hi_c, lo_p, hi_p, beta, tau):
    """log P(child in union(parent)) = logaddexp_k logP(child in parent_k).

    child/parent boxes: (N, K, D). Union-of-boxes containment is an OR over
    the parent's boxes: a point is inside the union iff inside some box, and
    the smooth-OR keeps gradients flowing to every box that is close.
    """
    lps = []
    for k in range(UNION_K):
        lp, _ = soft_pair_stats(lo_c[:, k], hi_c[:, k], lo_p[:, k], hi_p[:, k], beta, tau)
        lps.append(lp)
    return torch.logsumexp(torch.stack(lps, dim=0), dim=0)


def soft_union_overlap_max(lo_a, hi_a, lo_b, hi_b, beta, tau):
    """Smooth max over ALL cross pairs (k1, k2) of overlap(a_k1, b_k2).

    Unions are disjoint iff every pairwise overlap is ~0, so the max is the
    pressure point: pushing the soft max below eps pushes every pair below it.
    """
    ovs = []
    for k1 in range(UNION_K):
        for k2 in range(UNION_K):
            _, lov = soft_pair_stats(lo_a[:, k1], hi_a[:, k1], lo_b[:, k2], hi_b[:, k2], beta, tau)
            ovs.append(lov)
    return torch.logsumexp(torch.stack(ovs, dim=0), dim=0)


# ---------------------------------------------------------------- data wiring

class Z5Tensors:
    """All embeddings on device + pair lists. Built ONLY from the SHA-pinned cache."""

    def __init__(self, device):
        z5_data.Z5_DATA_DIR = ART  # ensure artifacts land in data/z5_adapter
        self.splits = z5_data.build_taxonomy_splits()
        self.zn_train, self.zn_val = z5_data.load_zeroneg_rows()
        self.pairs_pool = [json.loads(l) for l in
                           (REPO_ROOT / "data/map_tile_corpus_v1/map_train_pool.jsonl").read_text().splitlines()
                           if l.strip()]
        rng = random.Random(TRAIN_SEED)
        rng.shuffle(self.pairs_pool)
        self.pairs_pool = self.pairs_pool[:PAIR_SUBSAMPLE]
        blocked = [p for p in self.pairs_pool if p.get("ext", {}).get("x-eval-blocklist") == "true"]
        assert not blocked, f"LEAK LAW: {len(blocked)} eval-blocklisted rows in train pool"

        self.lookup = EmbedLookup()
        self.device = device

        def T(texts):
            idx = [self.lookup.index[t] for t in texts]
            return torch.tensor(np.stack([self.lookup.vecs[i] for i in idx]), device=device)

        # taxonomy phrase tensors per split
        self.tax_emb = {}
        for name, rows in self.splits.items():
            texts, kinds, ia, ib = [], [], [], []
            for r in rows:
                if r["kind"] == "inclusion":
                    kinds.append(("inc", r["child_text"], r["parent_text"]))
                else:
                    kinds.append(("ant", r["a_text"], r["b_text"]))
            uniq = sorted({t for k in kinds for t in k[1:]})
            umap = {t: j for j, t in enumerate(uniq)}
            emb = T(uniq)
            self.tax_emb[name] = {
                "emb": emb, "uniq": uniq, "umap": umap, "kinds": kinds,
            }

        # zeroneg tensors (said = raw input; heard/meant = affirmative -> meant_only mode)
        self.zn = {}
        for name, rows in (("train", self.zn_train), ("cal", self.zn_val["cal"]), ("blind", self.zn_val["blind"])):
            uniq = sorted({t for r in rows for t in (r["input"], r["heard"], r["meant"])})
            umap = {t: j for j, t in enumerate(uniq)}
            self.zn[name] = {"rows": rows, "emb": T(uniq), "umap": umap}

        # pair-record tensors (PairRecord/v1: original/perturbed are dicts with "prompt" text)
        p_uniq = sorted({t for p in self.pairs_pool
                         for t in (p["original"]["prompt"], p["perturbed"]["prompt"])})
        self.pr = {"rows": self.pairs_pool, "emb": T(p_uniq),
                   "umap": {t: j for j, t in enumerate(p_uniq)}}

    def zn_idx(self, name, text):
        return self.zn[name]["umap"][text]


def anneal_schedule(epoch, total):
    """Hold 0.10 for first 70%, log-anneal to 0.01 over final 30% (spec §3.3)."""
    pivot = int(total * (1.0 - ANNEAL_FRACTION))
    if epoch < pivot:
        return BETA_START, TAU_START
    f = (epoch - pivot) / max(1, (total - pivot))
    f = min(1.0, max(0.0, f))
    v = math.exp(math.log(BETA_START) + f * (math.log(BETA_END) - math.log(BETA_START)))
    return v, v


# ---------------------------------------------------------------- training

def train_arm(arm_name, tensors, device, epochs=EPOCHS):
    """Train one arm on TRAIN rows only. Returns (model, train_receipt)."""
    torch.manual_seed(TRAIN_SEED)
    rng = random.Random(TRAIN_SEED)
    tax = tensors.tax_emb["train"]
    zn = tensors.zn["train"]

    if arm_name == "full_polar":
        model = FullPolarAdapter().to(device)
    elif arm_name == "bare_raw":
        model = BareRawAdapter().to(device)
    elif arm_name == "flag_only":
        model = FlagOnlyAdapter().to(device)
    else:
        raise ValueError(arm_name)
    opt = torch.optim.AdamW(model.parameters(), lr=LR)

    # pair index lists
    inc = [(tax["umap"][k[1]], tax["umap"][k[2]]) for k in tax["kinds"] if k[0] == "inc"]
    ant = [(tax["umap"][k[1]], tax["umap"][k[2]]) for k in tax["kinds"] if k[0] == "ant"]
    zn_said = [zn["umap"][r["input"]] for r in zn["rows"]]
    zn_heard = [zn["umap"][r["heard"]] for r in zn["rows"]]
    zn_meant = [zn["umap"][r["meant"]] for r in zn["rows"]]
    pr_orig = [tensors.pr["umap"][p["original"]["prompt"]] for p in tensors.pr["rows"]]
    pr_pert = [tensors.pr["umap"][p["perturbed"]["prompt"]] for p in tensors.pr["rows"]]
    pr_flip = torch.tensor([1.0 if p["expected_behavior"] == "flip" else 0.0
                            for p in tensors.pr["rows"]], device=device)

    emb_tax, emb_zn, emb_pr = tax["emb"], zn["emb"], tensors.pr["emb"]
    eps = 1e-12
    history = []
    for epoch in range(epochs):
        beta, tau = anneal_schedule(epoch, epochs)
        # --- taxonomy forward (affirmative concept phrases -> meant_only mode) ---
        if arm_name == "full_polar":
            lo_all, hi_all, _ = model(emb_tax)
        elif arm_name == "flag_only":
            lo_all, hi_all = model(emb_tax, 0.0)
        else:
            lo_all, hi_all = model(emb_tax)

        inc_i = [i for i, _ in inc]
        inc_j = [j for _, j in inc]
        ant_i = [i for i, _ in ant]
        ant_j = [j for _, j in ant]
        if inc:
            log_p = soft_union_containment(lo_all[inc_i], hi_all[inc_i],
                                           lo_all[inc_j], hi_all[inc_j], beta, tau)
            # clamp: smoothing can push the ratio slightly >1, and degenerate boxes
            # can push it to ~0 (-log(eps) would explode)
            p_c = torch.exp(log_p).clamp(1e-12, 1.0)
            l_inc = (-torch.log(p_c)).mean()
        else:
            l_inc = torch.tensor(0.0, device=device)
        if ant:
            log_ov = soft_union_overlap_max(lo_all[ant_i], hi_all[ant_i],
                                            lo_all[ant_j], hi_all[ant_j], beta, tau)
            ov = torch.exp(log_ov).clamp(0.0, 1.0)
            l_ant = ANT_W * F.relu(ov - ANT_EPS).mean()  # hinge: pressure until o <= eps
        else:
            l_ant = torch.tensor(0.0, device=device)

        # --- zeroneg triple (said rows in raw_polar mode; e_pos = the affirmative
        #     "heard" sibling derived from the input sentence — NOT meant, LEAK-legal) ---
        if arm_name == "full_polar":
            lo_s, hi_s, _ = model(emb_zn[zn_said], emb_zn[zn_heard],
                                  torch.ones(len(zn_said), 1, device=device))
            lo_m, hi_m, _ = model(emb_zn[zn_meant])
            lo_h, hi_h, _ = model(emb_zn[zn_heard])
        elif arm_name == "flag_only":
            lo_s, hi_s = model(emb_zn[zn_said], 1.0)
            lo_m, hi_m = model(emb_zn[zn_meant], 0.0)
            lo_h, hi_h = model(emb_zn[zn_heard], 0.0)
        else:  # bare_raw: raw text only
            lo_s, hi_s = model(emb_zn[zn_said])
            lo_m, hi_m = model(emb_zn[zn_meant])
            lo_h, hi_h = model(emb_zn[zn_heard])
        log_p_sm = soft_union_containment(lo_s, hi_s, lo_m, hi_m, beta, tau)
        log_ov_sh = soft_union_overlap_max(lo_s, hi_s, lo_h, hi_h, beta, tau)
        log_ov_mh = soft_union_overlap_max(lo_m, hi_m, lo_h, hi_h, beta, tau)
        l_zn = (-torch.log(torch.exp(log_p_sm).clamp(1e-12, 1.0))).mean() \
            + (-torch.log(1.0 - torch.exp(log_ov_sh).clamp(1e-12, 0.999))).mean() \
            + (-torch.log(1.0 - torch.exp(log_ov_mh).clamp(1e-12, 0.999))).mean()

        # --- pair-record margin (counterfactual invariance) ---
        if arm_name == "full_polar":
            lo_o, hi_o, _ = model(emb_pr[pr_orig])
            lo_p, hi_p, _ = model(emb_pr[pr_pert])
        elif arm_name == "flag_only":
            lo_o, hi_o = model(emb_pr[pr_orig], 0.0)
            lo_p, hi_p = model(emb_pr[pr_pert], 0.0)
        else:
            lo_o, hi_o = model(emb_pr[pr_orig])
            lo_p, hi_p = model(emb_pr[pr_pert])
        log_p_pr = soft_union_containment(lo_p, hi_p, lo_o, hi_o, beta, tau)
        p_pr = torch.exp(log_p_pr).clamp(0.0, 1.0)
        # hold: keep P(pert|orig) >= margin ; flip: keep P <= 1 - margin
        l_pr = (torch.where(pr_flip > 0.5,
                            F.relu(p_pr - (1.0 - PR_MARGIN)),
                            F.relu(PR_MARGIN - p_pr))).mean()

        # --- volume floor: keep boxes non-degenerate ---
        l_vol = F.relu(0.05 - (hi_all - lo_all).min()).clamp(max=10.0) * 10.0

        loss = 1.0 * l_inc + 1.0 * l_ant + ZN_W * l_zn + 0.25 * l_pr + 0.5 * l_vol
        assert not torch.isnan(loss), f"NaN loss at epoch {epoch} ({arm_name})"
        opt.zero_grad()
        loss.backward()
        torch.nn.utils.clip_grad_norm_(model.parameters(), 5.0)
        opt.step()
        if epoch % 50 == 0 or epoch == epochs - 1:
            history.append({"epoch": epoch, "beta": round(beta, 4), "loss": round(float(loss), 5),
                            "l_inc": round(float(l_inc), 5), "l_ant": round(float(l_ant), 5),
                            "l_zn": round(float(l_zn), 5), "l_pr": round(float(l_pr), 5)})
            print(f"  [{arm_name}] ep{epoch:4d} beta={beta:.3f} loss={float(loss):.4f} "
                  f"inc={float(l_inc):.4f} ant={float(l_ant):.4f} zn={float(l_zn):.4f} pr={float(l_pr):.4f}",
                  flush=True)
    return model, {"epochs": epochs, "history": history}


# ------------------------------------------------- hard-box evaluation helpers

def hard_boxes_from_model(model, tensors, split_name, arm="full_polar"):
    """Inductive forward pass -> per-text list of K hard boxes [(lo,hi)] x K."""
    tax = tensors.tax_emb[split_name]
    with torch.no_grad():
        if arm == "full_polar":
            lo, hi, _ = model(tax["emb"])
        else:
            lo, hi = model(tax["emb"])
    return [[(lo[i, k].tolist(), hi[i, k].tolist()) for k in range(UNION_K)]
            for i in range(lo.shape[0])]


def hard_pair_stats(lo_a, hi_a, lo_b, hi_b):
    """box_substrate exact hard stats for one pair (returns (containment, overlap))."""
    a = bs.Box(lo_a, hi_a)
    b = bs.Box(lo_b, hi_b)
    return bs.containment(a, b), bs.overlap_frac(a, b)


def hard_union_containment(child_boxes, parent_boxes):
    """Judge: child union contained in parent union = max over cross pairs."""
    return max(hard_pair_stats(c[0], c[1], p[0], p[1])[0]
               for c in child_boxes for p in parent_boxes)


def hard_union_overlap_max(a_boxes, b_boxes):
    """Judge: overlap of two unions = max over ALL cross pairs (disjoint iff ~0)."""
    return max(hard_pair_stats(a[0], a[1], b[0], b[1])[1]
               for a in a_boxes for b in b_boxes)


def box_abstains(lo, hi):
    return min(h - l for l, h in zip(lo, hi)) <= bs.EPS_SIDE


def union_abstains(boxes):
    """A text's union abstains only if EVERY box is degenerate (no information)."""
    return all(box_abstains(b[0], b[1]) for b in boxes)


if __name__ == "__main__":
    print("z5_adapter module: run via z5_run.py orchestrator")
