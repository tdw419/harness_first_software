# Vector → Box Adapter — Z5 Architecture & Verification Spec

- **Date:** 2026-12-19
- **Status:** SPEC ONLY — Pre-Z5 Contract (docs-only; gated on Z3 canonical `box_query.wgsl` Vulkan/CPU-abort host runner — **Z3 LANDED `852aadd` 2026-12-20, adjudicated CLEARED**). **Z4 is DECOUPLED:** Z4 (compiler front-end A/B on spatial memos) is Domain B adjacency and runs PARALLEL to Z5, not as a blocker — §7.1's "Z4 landed" prerequisite is satisfied by parallel-lane execution, not sequencing. **Z5 LANDED under the §0 Scope Amendment (Option C, 2026-12-22) — Domain A scoped to ZeroNeg inductive polarity separation.**

---

## 0. Scope Amendment (2026-12-22, operator GO — Option C)

**Domain A is scoped to ZeroNeg inductive polarity separation** (Arm B `flag_only` promoted; Arm C `full_polar` retired after three independent collapses — latest mean_P = 0.0). The taxonomy/antonym axis of the Vector → Box Adapter is **CLOSED as a measured frozen-embedder boundary**, not an open work item:

- Commit `c138415` (union-v3, K=2, D=32 kept): the landing run failed joint calibration **pre-blind** — no `tau_contain` satisfies taxonomy FPR ≤ 0.05 AND ZeroNeg TPR ≥ 0.85 simultaneously. `sour/sweet` containment = **0.89** (near-identical in frozen nomic space; any faithful box representation must contain itself). Boundary measured on BOTH axes: overlap (blind v2, 0.800) and containment (blind v3 retired rows surfaced in cal; `mead⊂drink` c=0.006, `hornet⊂stinger` c=0.006 — note `hornet ⊂ stinger` is a **HAS-A meronym mislabeled as an IS-A inclusion** in the corpus authoring; receipted as a corpus bug, NOT fished out of the eval).
- The taxonomy blind split (`blind_v3`, reptile/watercraft/vegetable/footwear) **remains VIRGIN — never consumed**, reserved for any future B3 run (embedder fine-tune / antonym-lexicon sidecar under the Witness/Lexicon layer: lexical facts like `antonym(sour, sweet)` and `is_a(mead, drink)` belong in a swappable symbolic witness, not squeezed out of frozen distributional embeddings).
- ZeroNeg blind evidence: **1.0/1.0 (n=13) in two independent consumptions** (blind v1 and blind v2 landings), archived verbatim in `data/z5_adapter/blind_eval_v1_consumed.json` / `blind_eval_v2_consumed.json`. No new consumption under Option C.

**§7 checklist under this scope:** items 1, 3, 4, 5, 6 apply unchanged (item 3's "Arm C strictly outperforms" clause is superseded by the measured ablation — Arm B promoted on ZN separation; Arm C's degenerate attractor is the recorded negative result). Item 2 (taxonomy blind gate) is **CLOSED by scope** with the measured boundary above; it re-opens only under a future B3 GO, which would consume `blind_v3` exactly once.
- **Target Rung:** **Z5** (`docs/2026-12-19-building-a-geometric-reasoner-from-scratch-with-zeroneg.md:389`)
- **Companions:**
  - `docs/2026-12-19-building-a-geometric-reasoner-from-scratch-with-zeroneg.md`
  - `docs/2026-12-12-geometric-reasoning-separation-architecture.md`
  - `docs/FLASHX_GEOS_APPS_ROADMAP.md`
  - `docs/box_substrate_handoff.json`
  - `src/harness_first/pipeline/box_substrate.py`
  - `src/harness_first/pipeline/box_query.wgsl`
- **Purpose:** Lock the exact mathematical, data, calibration, and atlas-export contract for the **Vector → Box Adapter** before any Z5 implementation code is written—preventing three verified failure modes: domain conflation (semantic vs. exact pixel arithmetic), the frozen-embedding negation cliff (`0.85–0.96` cosine), and uncalibrated/destructive atlas exports.

---

## 1. Domain Boundary Contract (Non-Crossing Architectural Split)

The geometric substrate runs **two strictly separated deduction domains**. This spec governs **Domain A only**; it must never be asked to approximate Domain B.

| Domain | What It Decides | Authoritative Engine | Z5 Adapter Role |
|---|---|---|---|
| **Domain A — Semantic / Ontology / Witness / ZeroNeg** | Asymmetric inclusion (`poodle ⊂ dog ⊂ animal`), transitivity, antonym disjointness, witness-claim grounding, ZeroNeg polarity separation (`said ⊂ meant`, `said ∩ heard = ∅`, `meant ∩ heard = ∅`) | **Vector → Box Adapter** → D=32 Hilbert RGBA Atlas → `box_query.wgsl` (`0.42 ms / 10k` GPU queries) | **Owns deduction on substrate** |
| **Domain B — Exact 5-Law Spatial Compositor Arithmetic** | Exact integer/float bounds (`x1 + dx <= ws.x2`, `499` vs `500` touching edges, `width * zoom >= min_px`, `[write_start, write_end) ⊆ [mem_base, mem_limit)`) | **`spatial_oracle.py`** + **`wm.glyph`** Laws #1–#4 + **`tile_mount.rs`** | **ZERO role — never substitutes for exact arithmetic** |

**Formal Law:**
- `spatial_oracle.py` owns exact 5-law integer/float arithmetic; `box_substrate.py` owns log-volume semantic math (`Sum of per-axis log side lengths`, `box_substrate.py:59`). The two do not cross.
- **Z5's exit gate** is purely **Domain A** (inductive taxonomy/antonym `≥ 85%` + calibrated ZeroNeg separation + 100% WGSL parity).
- **Z7's end-to-end Eval B bar (`≥ 99.3%`)** remains grounded in Domain B exact arithmetic (`wm.glyph` + `spatial_oracle`) running alongside Domain A (`box_query.wgsl`) behind the semantic Front Door.

---

## 2. Frozen Embedding Source & Polarity-Aware Input Contract

### 2.1 Frozen Encoder (Pinned Local Baseline)
- **Default frozen encoder:** `nomic-embed-text:latest` via local Ollama (verified installed: ID `0a109f422b47`, `274 MB`, output dimension `E = 768`).
- Every embedding vector is L2-normalized (`||e||_2 = 1`) and cached in a deterministic artifact (`embeddings_cache.npz` + `sha256` manifest) prior to training so runs are reproducible with Ollama stopped during GPU training.
- Alternative `all-MiniLM-L6-v2` (`E = 384`) is permitted only as a separate recorded experiment with its own cache hash and calibration receipt.

### 2.2 Explicit Operating Frames (Z1 Compiler Alignment — Never Conflate)
In `nomic-embed-text`, `"X is happy"` and `"X is NOT happy"` sit at **`0.85–0.96` cosine similarity** (`2026-12-12-geometric-reasoning-separation-architecture.md:88`; `2026-12-19-building-a-geometric-reasoner-from-scratch-with-zeroneg.md:20`). Passing bare `emb(text)` through a small MLP and forcing `overlap(said, heard) → 0` creates an extreme high-Lipschitz decision cliff that memorizes training rows and fails inductively.

Moreover, **Z1's compiler mode already strips negations upstream**. Therefore, the adapter pins **two explicit, non-conflated input modes**:

1. **`meant_only` Mode (Default Production Path — Post-Z1 Compiler / Affirmative Witness Claims):**
   - **Precondition:** Upstream ZeroNeg compiler has already emitted grounded affirmative text (`what_was_meant`), or `FrontDoorRouter` has verified `front_door.has_negation(text) is False`.
   - **Input:** `e_pos = norm(emb(text))` $\in \mathbb{R}^{E}$ with `neg_flag = 0.0`.
   - **Execution:** Runs **only** the base projection head `BaseMLP(e_pos) → (lo_base, raw_size_base)`. The negation-shift branch is strictly bypassed (`0.0` gate), avoiding any negation-cliff risk in production.

2. **`raw_polar` Mode (Diagnostic / Raw-Negation & ZeroNeg Disjointness Path):**
   - **Precondition:** Input string `s` is raw uncompiled text (`said` or mixed polarity) where `has_negation(s)` may be `True`.
   - **Input Tuple:**
     - `e_raw = norm(emb(s))` $\in \mathbb{R}^{E}$
     - `e_pos = norm(emb(strip_negations(s)))` $\in \mathbb{R}^{E}$ (using the exact deterministic `strip_negations` contract from `../zeroneg/scripts/neglib.py`)
     - `e_delta = e_raw - e_pos` $\in \mathbb{R}^{E}$
     - `neg_flag = 1.0 if has_negation(s) else 0.0` $\in \{0.0, 1.0\}$
   - **Execution (Gated Negation-Shift Operator $N_\psi$):**
     $$\text{lo}(s) = \text{lo}_{\text{base}}(e_{\text{pos}}) + \text{neg\_flag} \cdot \Delta_{\text{lo}}\!\big(N_\psi(e_{\text{raw}}, e_{\text{pos}}, e_\Delta)\big)$$
     $$\text{raw\_size}(s) = \text{raw\_size}_{\text{base}}(e_{\text{pos}}) + \text{neg\_flag} \cdot \Delta_{\text{size}}\!\big(N_\psi(e_{\text{raw}}, e_{\text{pos}}, e_\Delta)\big)$$
     - When `neg_flag == 0.0`, `raw_polar` reduces **identically** to `meant_only`.
     - When `neg_flag == 1.0`, $N_\psi$ explicitly displaces the box away from the false affirmative `box(e_pos)` (`what_was_heard`) toward the grounded positive region `box(what_was_meant)` without forcing `BaseMLP` to learn a brittle Lipschitz cliff.

### 2.3 Mandatory Inductive Ablation on $N_\psi$ (Held-Out `val.jsonl`)
To prove $N_\psi$ genuinely generalizes (and does not merely overfit the scalar `neg_flag` channel), Z5 **must** run and receipt a 3-arm inductive ablation on held-out `../zeroneg/data/val.jsonl` rows (never seen in training):
- **Arm A (`bare_raw`):** `BaseMLP(e_raw)` only (baseline expected to suffer the `0.85–0.96` cosine cliff).
- **Arm B (`flag_only`):** `BaseMLP([e_raw, neg_flag])` (scalar polarity flag without `e_pos`/`e_delta` decomposition or dedicated $N_\psi$).
- **Arm C (`full_polar`):** `BaseMLP(e_pos) + neg_flag * N_psi(e_raw, e_pos, e_delta)`.

**Promotion law:** Arm C must beat both Arm A and Arm B on held-out `said ∩ heard` disjointness **and** `P(meant | said)` containment under calibrated thresholds.

---

## 3. Box Parameterization, Training Objective & Annealing Parity

### 3.1 Architecture & Substrate Parity
- **Box dimensionality:** `D = 32` (`src/harness_first/pipeline/box_substrate.py:22`), `BYTES_PER_FLOAT = 4` (`:23`), `EPS_SIDE = 1e-30` (`:67`).
- **Strictly positive side lengths:** `hi = lo + softplus(raw_size)` matching `Box.from_params()` (`box_substrate.py:49`).
- **Parameter budget (for `E = 768`, `D = 32`):**
  - `BaseMLP`: `Linear(768, 256) → LayerNorm → GELU → Linear(256, 64)` (`213,824` params, `0.86 MB` fp32).
  - `N_psi` (gated negation-shift): `Linear(2304, 256) → LayerNorm → GELU → Linear(256, 64)` (`607,040` params, `2.43 MB` fp32).
  - Total adapter: `820,864` params (`3.28 MB` fp32); trains in minutes on RTX 5090 Laptop (24 GB VRAM).
- **Inductive requirement (no lookup-table cheating):** During training and evaluation, every box is produced **solely** by the forward pass of the adapter over frozen text embeddings—never by a per-concept ID lookup table `self.lo[concept_id]`.

### 3.2 Gumbel Box Loss & Composite Objective
Training uses the smooth LogSumExp Gumbel Box intersection math pinned in `docs/2026-12-19-building-a-geometric-reasoner-from-scratch-with-zeroneg.md` (Stage 2 & Stage 5):
- Smooth bounds: $z_{\min} = \beta\,\text{logaddexp}(a_{\min}/\beta, b_{\min}/\beta)$, $z_{\max} = -\beta\,\text{logaddexp}(-a_{\max}/\beta, -b_{\max}/\beta)$.
- Smooth log-volume: $\log \text{Vol}_{\text{soft}}(lo, hi) = \sum_{i=1}^{32} \log\!\big(\tau\,\text{softplus}((hi_i - lo_i)/\tau)\big)$.
- Guaranteed $\log P(B \mid A) = \log \text{Vol}_{\text{soft}}(A \cap B) - \log \text{Vol}_{\text{soft}}(A) < 0$ everywhere with non-zero gradients for disjoint boxes.
- **Composite Loss:**
  1. **Taxonomy Inclusion & Antonym Disjointness BCE** (asymmetric `child ⊂ parent`, symmetric `overlap(antonym_a, antonym_b) → 0`).
  2. **Counterfactual `PairRecord/v1` Margin Loss** (`flip` pairs opposite signed margins; `hold` pairs invariant margins).
  3. **ZeroNeg Triple Loss** (`raw_polar` mode on `../zeroneg/data/train.jsonl`): `said ⊂ meant` (`-log P(meant|said)`), `said ∩ heard = ∅`, and `meant ∩ heard = ∅`.

### 3.3 Temperature Annealing & Hard-vs-Soft Parity Assert
- **Schedule:** Hold `beta = tau = 0.10` for the first 70% of epochs; log-anneal smoothly `0.10 → 0.01` over the final 30%.
- **Mandatory Pre-Export Parity Gate:** Before packing any RGBA atlas bytes for `box_query.wgsl`, evaluate the entire calibration and test pair sets under both:
  1. Soft Gumbel boxes (`beta = tau = 0.01`), and
  2. Exact hard boxes via `box_substrate.containment()` / `box_substrate.overlap_frac()` (`box_substrate.py:90, :104`).
- **Pass bar:** `≥ 99.0%` verdict agreement between soft and hard boxes, `0` NaNs, and `0` degenerate-premise abstentions (`min_side <= 1e-30`) on valid concepts.

---

## 4. Data Splits & Inductive LEAK LAW

All data splits are **strictly disjoint at the concept / input-sentence level** (verified by SHA-256 fingerprint set intersection = `∅`):

| Split | Taxonomy / Antonym Source | ZeroNeg Source (`../zeroneg/data/`) | Allowed Use |
|---|---|---|---|
| **Train** | Synthetic/curated taxonomy train concepts (unseen by calibration & test) | `train.jsonl` (**511 rows**, verified live) | Weight updates only |
| **Calibration** | Dedicated held-out unseen taxonomy/antonym concepts | Deterministic 50% slice (**13 rows**) of `val.jsonl` (selected by sorted `sha256(input)`) | Threshold selection (`tau_contain`, `tau_overlap`) **only** — zero weight updates |
| **Final Blind Test** | Dedicated held-out unseen taxonomy/antonym concepts (disjoint from Train & Calibration) | Remaining **13 rows** of `val.jsonl` *(note small-n CI caveat: supplement with an optional fresh held-out 50-row ZeroNeg eval slice when available)* | Evaluated **once** after thresholds are frozen in `calibration_receipt.json` |

**Hard LEAK LAW & License Boundaries:**
- Zero `Sophontic` Part III recorded eval packets.
- Zero `x-eval-blocklist=true` real `MountedTileRegistry` scenes.
- `../zeroneg/data/rejected.jsonl` (37 rows) is audit-only and **never** enters training, calibration, or test.

---

## 5. Calibration Receipt Protocol (Replaces Uncalibrated `0.80 / 0.05` Placeholders)

The default `min_contain = 0.80` / `max_overlap = 0.05` values in `docs/2026-12-19-building-a-geometric-reasoner-from-scratch-with-zeroneg.md:355` are **uncalibrated placeholders** (`"calibrated": False`). Z5 must replace them via a deterministic calibration receipt (`data/z5_adapter/calibration_receipt.json`):

1. Run the annealed hard-box adapter over the **Calibration split only** (never train, never blind test).
2. **Containment threshold `tau_contain`:** Grid-search `[0.10, 0.95]` (step `0.01`) maximizing taxonomy inclusion F1 subject to `FPR <= 0.05` on antonym/negative pairs.
3. **Disjointness threshold `tau_overlap`:** Grid-search `[0.01, 0.50]` (step `0.01`) maximizing ZeroNeg `said ∩ heard` & `meant ∩ heard` disjointness separation subject to `TPR(said ⊂ meant) >= 0.85`.
4. **Freeze receipt before blind test:** Write `calibration_receipt.json` containing:
   - `calibrated: true`
   - `tau_contain`, `tau_overlap`
   - calibration `roc_auc`, `f1`, `tpr`, `fpr` per axis
   - `calibration_split_sha256`, `adapter_weights_sha256`, `embedding_cache_sha256`
   - soft-vs-hard annealing agreement percentage
5. **Pin-respecting inference hook:** `box_substrate.query()` (`box_substrate.py:126`) hardcodes `p >= 0.5 and q >= 0.5`, and `box_substrate.py` is SHA256-pinned in `docs/box_substrate_handoff.json`. Callers using calibrated thresholds MUST apply `(tau_contain, tau_overlap)` over the raw `[contain, overlap]` floats returned by `box_query.wgsl` / `box_substrate.containment()` & `overlap_frac()` rather than modifying `box_substrate.py` without re-minting `docs/box_substrate_handoff.json`.

---

## 6. Atlas Compatibility, Zero-Forgetting & Handoff Pinning

### 6.1 Exact Atlas Geometry (Verified)
- `geos_boxes.rts.png` (`docs/box_substrate_handoff.json`, `72,766` bytes, SHA `362e8da7...`):
  - Grid side = `256` → `256 × 256 = 65,536` RGBA pixels.
  - Packing = `1 f32 (4 bytes) = 1 RGBA pixel` along Hilbert `d2xy` (`box_substrate.py:158`).
  - Per-box footprint = `2 × D = 64` floats = `64` pixels.
  - Total capacity = `65,536 ÷ 64 = 1,024` boxes = **`300` pinned Step-2 concepts + `724` empty headroom slots** (`docs/FLASHX_GEOS_APPS_ROADMAP.md:33, :76`).

### 6.2 Two Strictly Governed Export Modes (Pick Explicitly Per Artifact)

| Mode | Artifact Target | When Used | Verification Law |
|---|---|---|---|
| **Mode A — Append-Only into 724 Headroom** *(extends Roadmap `:76`)* | `geos_boxes.rts.png` (side `256`, slots `[300..1023]`) | Adding `≤ 724` concepts/UI-hierarchy nodes into the existing 300-concept coordinate space (references `FLASHX_GEOS_APPS_ROADMAP.md:76` *"Track B2 UI Containment Harvest"*) | **Bit-identical zero-forgetting proof:** `unpack_atlas(new_rgba, 256, 300*64) == unpack_atlas(pinned_rgba, 256, 300*64)` byte-for-byte **AND** all 710 Step-3 queries over `[0..299]` reproduce `710/710` verdicts via the Z3 canonical Vulkan host runner |
| **Mode B — Versioned Inductive Atlas** *(default for fresh Z5 adapter space)* | `geos_boxes_v2.rts.png` (side `512` = `4,096` boxes, or `1024` = `16,384` boxes) + `docs/box_substrate_v2_handoff.json` | Full inductive Z5 adapter trained in its own `nomic-embed-text → R^32` space (or `> 724` new concepts) | **Never overwrites** `docs/box_substrate_handoff.json` or mutates `box_substrate.py` / `box_query.wgsl` (`2026-12-19-building-a-geometric-reasoner-from-scratch-with-zeroneg.md:410`); mints a new hash-pinned v2 handoff manifest |

**Mandatory rule:** Because a fresh `nomic-embed-text → R^32` adapter learns its own global coordinate frame (unless explicitly distilled onto the 300 frozen Step-2 box coordinates), Z5 **defaults to Mode B (`geos_boxes_v2.rts.png`)** and uses **Mode A** only when the adapter is explicitly anchored to the frozen 300-box frame and passes the bit-identical prefix check.

---

## 7. Falsifiable Z5 Exit Gate Checklist

Z5 is **NOT** cleared until every item below produces a live, reproducible receipt:

1. **Prerequisites Cleared:**
   - **Z3 landed:** canonical `box_query.wgsl` Vulkan host runner with forced-`llvmpipe` RED abort and `710/710` hardware-Vulkan GREEN receipt.
   - **Z4 landed:** compiler front-end A/B + scene-level round-trip receipt.
2. **Inductive Taxonomy / Antonym Gate (Blind Test):**
   - Held-out unseen-concept taxonomy/antonym accuracy **`≥ 85.0%`** using frozen calibrated thresholds from `calibration_receipt.json`.
3. **ZeroNeg Inductive Ablation Gate (`val.jsonl` Blind Slice):**
   - Arm C (`BaseMLP + neg_flag * N_psi`) strictly outperforms Arm A (`bare_raw`) and Arm B (`flag_only`) on both `said ∩ heard` disjointness and `P(meant | said)` containment.
   - Mode 1 (`meant_only`) and Mode 2 (`raw_polar` with `neg_flag = 0`) produce **bit-identical** boxes on affirmative inputs (`max_abs_delta == 0.0`).
4. **Annealing & Degeneracy Gate:**
   - Hard-vs-soft box agreement **`≥ 99.0%`**, `0` NaNs, `0` spurious `ABSTAIN` (`min_side <= 1e-30`) on valid concepts.
5. **GPU Substrate Parity Gate (via Z3 Canonical Vulkan Runner):**
   - **100% CPU/GPU verdict agreement** between `box_substrate.py` and `box_query.wgsl` over the exported Z5 atlas on RTX 5090 Vulkan, `0` NaNs, `DeviceType::Cpu` abort guard active.
6. **Atlas & Handoff Integrity Gate:**
   - Mode A passes bit-identical `300`-box prefix SHA + `710/710` legacy parity, **or** Mode B mints and verifies `docs/box_substrate_v2_handoff.json` with zero mutation to `docs/box_substrate_handoff.json`, `box_substrate.py`, or `box_query.wgsl`.
