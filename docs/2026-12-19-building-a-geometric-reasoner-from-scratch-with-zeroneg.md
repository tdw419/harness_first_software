# Building a Geometric Reasoner From Scratch (With ZeroNeg Principles)

- **Date:** 2026-12-19
- **Status:** Architecture & Implementation Guide — Blueprint (adjudicated 2026-12-19; unreceipted rungs explicitly marked; measured baselines cited from local receipts)
- **Companions:**
  - `docs/2026-12-12-geometric-reasoning-separation-architecture.md`
  - `docs/GEOMETRIC_REASONING_ROADMAP.md`
  - `docs/box_substrate_handoff.json`
  - `../zeroneg/docs/LLM Negative Priming and ZeroNeg_RECEIPTED.md`
  - `../zeroneg/docs/RUNG_RECEIPTS.md`
- **Purpose:** Provide an end-to-end engineering blueprint for building a geometric reasoner **from random initialization** on local hardware (RTX 5090 Laptop, 24 GB VRAM), fusing our measured Separation Loop + D=32 Box Substrate results with ZeroNeg's negation-grounding, prompt-isolation, and safety-by-construction principles.

---

## 1. Evidence Foundation: What Is Already Receipted vs. What Is New

Do not re-litigate closed experiments. Any from-scratch design must respect what we have already measured locally:

### Already Receipted ✓
- **Point-vector negation collapse:** On `nomic-embed-text`, `"X is happy"` and `"X is NOT happy"` sit at **0.85–0.96 cosine similarity** (`2026-12-12-geometric-reasoning-separation-architecture.md` §3, line 88), and dot products are symmetric (`cos(dog, animal) == cos(animal, dog)`).
- **Single-grammar overfit trap:** `Sophontic-124M` held **100.0%** in-dist, **98.53%** lexical OOD, and **96.17%** depth OOD, then collapsed to **34.5%** on grammar-shift OOD (0 parse failures; pure logical failure).
- **Standalone 1.5B SFT/DPO ceiling:** On 148 audited zero-overlap blind Eval B sides, standalone 1.5B plateaued at **70.9%** (C19 SFT) and **66.9%** (C20 DPO).
- **Two-Tier Separation Loop breakthrough:** `qwen2.5-coder:14b-64k` Front Door → `spatial_oracle.render_prompt(..., "canonical")` → `geos-reasoner-v0` cleared **99.3% (147/148)** blind (front-door extraction fidelity **97.3%**).
- **D=32 Box Substrate on GPU (Track B2 Steps 1–3):** Pure-stdlib log-volume box math (`src/harness_first/pipeline/box_substrate.py`) + branch-free Hilbert RGBA WGSL kernel (`src/harness_first/pipeline/box_query.wgsl`) reached **82.6% (595/720)** on 300-concept taxonomy/antonym eval, **710/710** CPU/GPU parity (max delta `7.91e-06`, 0 NaNs), at **0.42 ms per 10,000 warm queries** on RTX 5090.
- **ZeroNeg contracts & failure modes:**
  - Three-field reasoning-first decomposition (`what_was_heard` → `distortion_analysis` → `what_was_meant`) clears **26/26** formal gate in v5 (`../zeroneg/scripts/neglib.py`).
  - **Omission-prohibition hazard (Rung 1b):** Action-prohibitions compile cleanly, while omission-prohibitions (*"Do not include comments"*) invert intent unless explicitly seeded and audited.
  - **Silent GPU CPU-fallback hazard (Rung 2):** `wgpu` silently falls back to `llvmpipe` or switches backends unless backends are explicitly pinned and `DeviceType::Cpu` triggers a hard abort.
- **Z1 witness gate — CLEARED (commits `0e1033d` + `54df0d1`):** `validate_witness_claim()` rejects `polarity == "affirms"` claims carrying banned negation tokens with `FrontDoorError("schema_rejected", …)` before any Judge call. Receipted: frozen affirmative probe `d30bba86…` (100 pairs, 280,605 bytes, seed 91401), synth-parity `084ef76…`, negation audit **0/200** (both impls), 0 fingerprint overlap with Eval B, coverage 21/18/21/20/20 with **52 flip / 48 hold**, 51 tests passing.
- **Z2 reset-vs-scold — LANDED, MEASURED (`8df76b2` + `daad283`):** on 25 deterministic injected front-door failures (`qwen2.5-coder:14b`, temp 0, strict recovery = front-door `ok` AND oracle `True` AND givens echo case geometry), **law denials reset 70.6% vs scold 52.9% (+17.6pp, n=17)**; all 3 `lod_zoom` scold failures re-locked the illegal zoom (negative-priming signature), reset failures were schema-shape slips only — reset never emitted an illegal repaired action. Honest boundaries: parse/schema recovery 0% in BOTH arms (14B model ceiling; lever is Ollama `format` JSON-schema decoding), and per-attempt reset prompts are ~2.2x heavier (~1,242 vs ~554 chars) — the scold arm's context only overtakes from the 3rd repeated failed attempt. Receipt: `docs/2026-12-19-z2-reset-vs-scold-repair-receipt.md`.

### Blueprint (Unreceipted — Must Be Gated by Rungs Below) ⚠
- Training a from-scratch **Gumbel Box Engine** jointly supervised with ZeroNeg `(said, heard, meant)` triples and `PairRecord/v1` counterfactual pair-flip losses.
- Training a from-scratch **50M–125M Box-Attention Transformer** on multi-phrasing paired oracle corpora.
- End-to-end A/B measurement of `affirmative_canonical` prompts and emission-span-only masking on the Separation Loop (reset-vs-scold repair moved to Receipted ✓ above).

---

## 2. Choose Your "From Scratch" Target Architecture

"Building a geometric reasoner from scratch" spans three distinct architectures. Pick explicitly before writing training loops:

| Path | What Trains From Random Init | Strengths | Honest Weakness | RTX 5090 Cost |
|---|---|---|---|---|
| **Path A: Pure Geometric Core** *(Gumbel Box Engine)* | Learnable D=32/64 boxes (`lo`, `hi`) + differentiable box operators (`INTERSECT`, `TRANSLATE`, `DISJOINT`) | True asymmetric inclusion ($A \subset B$), free transitivity, exact ZeroNeg disjointness, **0.42 ms / 10k queries** in `box_query.wgsl` | Cannot parse raw free-form English without an upstream parser | Minutes (10k–100k concepts) |
| **Path B: From-Scratch Sequence / Box-Attention Transformer** *(50M–125M params)* | Compact Transformer (custom tokenizer, RoPE, SwiGLU, half standard heads + half **Box-Attention** heads) trained on paired oracle traces | End-to-end text/IR → `CHECK` trace → verdict; zero borrowed weights; ~250–650 MB quantized | Knows only vocabulary/phrasing in its training corpus; no open-world idioms without general pretraining | 2–8 hours (200M–1B tokens) |
| **Path C: Hybrid Geometry OS Stack (Recommended)** | **Path A** (GPU Hilbert Box Core) + **Path B** (30M–60M multi-phrasing Front Door / Box Encoder) + deterministic safety oracles | True geometric deduction + GPU throughput + phrasing robustness without permanent 14B overhead | Requires strict IR contract & round-trip oracle invariance guard | ~1 day end-to-end |

---

## 3. Incorporating ZeroNeg Principles (Dependency-Ordered, Cheapest-First)

ZeroNeg is **not** "run a prose rewriter on everything." Applying prose rewriting blindly to `PairRecord/v1` counterfactual facts risks polarity inversion (the Rung 1b defect). Logical truth stays with `spatial_oracle.py` and `tile_mount.rs`; ZeroNeg lives strictly **upstream** (directive compilation) and **structurally** (gates, masking, recovery).

The six integration points below are ordered **cheapest / lowest-dependency first** (not by theoretical ceiling):

### 3.1 Frame Isolation (`compile()` vs. `transform()`, ZeroNeg B1) + Affirmative Witness Gate *(Immediate, stdlib-only)*
Enforce a hard boundary between the two ZeroNeg modes at `src/harness_first/pipeline/front_door.py`:
- **Transform mode** sees the negated sentence (used only inside the ZeroNeg compiler itself).
- **Compiler mode (`compile(directive) -> meant only`)** strips `said` and `what_was_heard` completely before the Front Door or Judge ever sees context—preventing pink-elephant token priming.
- **Affirmative `witness_claim` invariant:** In `validate_witness_claim()` (`src/harness_first/pipeline/front_door.py:300`), whenever `polarity == "affirms"`, deterministically reject any `claim` containing a banned negation token (`neglib.has_negation(claim) == True`).

### 3.2 Negation-Free `affirmative_canonical` Prompts *(Immediate — LEAK-LAW Gated)*
Several current templates in `src/harness_first/pipeline/spatial_oracle.py` embed negative wording inside the law statement sent to the judge (*"Nothing is allowed to stick outside"* `:330`, *"interior overlap forbidden"* `:374`, *"must never overlap, and pinned tiles cannot change size"* `:382`, `:424`).
- Add an `affirmative_canonical` phrasing family verified by `neglib.has_negation(prompt) == False` (e.g., *"Pinned tiles remain stationary at their exact bounds during reflow; unpinned tiles may move anywhere inside W"*).
- **Mandatory LEAK LAW contract:**
  1. Derive `affirmative_canonical` templates **strictly from the 5 formal law definitions** — never by inspecting or paraphrasing held-out eval records.
  2. Freeze the resulting probe **byte-stable** (reusing the synth-eval machinery) and gate exclusively on **strict `PairRecord/v1` flip-rate**.
  3. Zero-shot A/B testing on the 148 valid Eval B sides is valid; any **training** use of `affirmative_canonical` must generate strictly separate train-side pairs with `x-eval-blocklist` enforced.

### 3.3 Reset-vs-Scold Recovery (ZeroNeg Rung 4) *(Cheap, measurable)*
- When `FrontDoorRouter` or `spatial_oracle` rejects a move, **do not append a multi-turn negative reprimand** (*"Wrong! Do not overlap Peer!"*). Reset to a fresh single-turn call carrying a deterministic affirmative constraint computed from the oracle delta (e.g., *"Place Terminal with `x2 <= 640` inside `Work_Alpha [0, 0, 1920, 1080]`"*).

### 3.4 Safety vs. Liveness Split (Alpern–Schneider) + GPU Fallback Guard (ZeroNeg Rung 2) *(Zero risk, proven pattern)*
- **Safety ("bad state never occurs") stays deterministic by construction:** `FrontDoorRouter` closed schemas, `spatial_oracle.evaluate_scenario()`, `wm.glyph` Laws #1–#4, and hard `ABSTAIN` on zero-volume degenerate boxes.
- **Liveness ("propose a valid positive layout/translation") belongs to the neural model.**
- **Hardware Safety (ZeroNeg Rung 2):** Every WGPU host runner executing `box_query.wgsl` must pin its backend explicitly (`Vulkan`) and **abort immediately if `adapter_info.device_type == DeviceType::Cpu`** before running any further Track B2 GPU work, so silent `llvmpipe` or GL fallback can never corrupt GPU geometry execution or timing receipts.

### 3.5 Reasoning-First Order + Emission-Span-Only Masking (Contract #3 & Rung 3)
- Preserve reasoning-first output order (`CHECK` sub-tests first, final verdict last — matching `ollama_judge.py` and ZeroNeg's `what_was_heard → distortion_analysis → what_was_meant`).
- Leave the intermediate `CHECK` scratchpad completely unconstrained; apply decoding constraints **only on the emission span**, matched to the actual runtime capability:
  - **Ollama (`/api/generate`, `/api/chat`):** Ollama does **not** expose `logit_bias` (`../zeroneg/README.md`). Constrain emissions via Ollama's structured **`format` JSON schema** (for Front Door IR) or **GBNF grammar** where supported.
  - **`llama.cpp` (`llama-cli` / `llama-server`) / XGrammar / llguidance:** Use span-scoped **GBNF/CFG grammars** (constraining only the final `True | False | ABSTAIN` line or JSON block) and token-level **`--logit-bias`** strictly on the `what_was_meant` emission span in ZeroNeg compiler mode.
- **GBNF float-bounds gotcha (measured class):** GBNF grammars do **not** enforce numeric range semantics (`min <= max`, `zoom > 0`, `mem_base < mem_limit`, finite values) — a grammar can force well-*formed* JSON whose numbers are still law-illegal. Keep ALL numeric bounds in deterministic `FrontDoorRouter` validation downstream of the grammar; never try to encode float inequalities in the grammar itself. (Corollary of Z2: the 14B front door needs the `format` schema for *shape* and the router for *legality* — neither alone suffices.)

### 3.6 Scene-Level Round-Trip Anti-Inversion Guard (Rung 1b)
Any ZeroNeg directive compilation upstream of spatial extraction must be validated at the **instantiated scene level** (not by passing raw directive dicts to `evaluate_scenario`, which expects a validated tile scene with bounds/pins):

```text
raw directive ──► FrontDoorRouter ──► raw_scene (spatial_action IR) ──► evaluate_scenario(raw_scene)
                                                                                    ==  (must match!)
raw directive ──► ZeroNeg compile ──► FrontDoorRouter ──► compiled_scene ──► evaluate_scenario(compiled_scene)
```

Both branches must pass strict `FrontDoorRouter` validation (`status == "ok"`, `route == "spatial_action"`) **and** produce identical `evaluate_scenario()` verdicts—explicitly tested against omission-prohibition spatial phrasing (*"never leave gaps"*, *"do not omit pinning"*).

### 3.7 Geometric Dual of ZeroNeg in the D=32 Box Substrate *(Longest Lead-Time — Gated on Vector→Box Adapter)*
ZeroNeg's core thesis—*dropping negation produces a false affirmative (`what_was_heard`), whereas `what_was_meant` is a grounded positive reality*—maps 1-to-1 to box geometry:

| ZeroNeg Pair | Geometric Constraint in $\mathbb{R}^D$ | Structural Effect |
|---|---|---|
| `(said, what_was_meant)` | $P(\text{meant} \mid \text{said}) \to 1.0$ (`said ⊂ meant`) | Anchors negated phrasing to its positive ground truth |
| `(said, what_was_heard)` | $\text{overlap}(\text{said}, \text{heard}) \to 0.0$ (`said ∩ heard = ∅`) | **Directly breaks the 0.85–0.96 cosine-collapse trap** |
| `(what_was_meant, what_was_heard)` | $\text{overlap}(\text{meant}, \text{heard}) \to 0.0$ (`meant ∩ heard = ∅`) | Forces positive truth and stripped false affirmative into disjoint regions |

**Prerequisite & domain note:** `../zeroneg/data/train.jsonl` contains **511 general-language triples** (*"chair not sturdy"*, etc.) with **zero spatial content**, and the **Vector→Box adapter** (`2026-12-12-geometric-reasoning-separation-architecture.md` line 98) has not been built yet (only the Track B2 Step 1 pure-stdlib substrate and Step 2 synthetic 300-concept boxes exist). Therefore, this step runs **last**, once the Vector→Box adapter exists—at which point ZeroNeg's 511 rows serve as high-signal natural-language disjointness pairs alongside spatial/taxonomy pairs.

---

## 4. Six-Stage From-Scratch Build Guide

### Stage 1 — Deterministic Oracles & Leak-Free Paired Corpora
Never train on single static Q&A or LLM-invented truth labels. Build your training stream strictly as `perturbation-paradigm/PairRecord/v1` pairs (`flip` + `hold` controls) from three deterministic sources:

1. **Oracle #1 (Symbolic / Horn / Taxonomy):** `sileod/reasoning-core` (MIT) + clean-room Horn/syllogism solver covering hop depths `L1 → L12+`.
2. **Oracle #2 (Spatial Compositor):** `src/harness_first/pipeline/spatial_oracle.py` + `src/harness_first/pipeline/map_tile_corpus.py` (5 exact spatial laws).
3. **Oracle #3 (ZeroNeg Grounding):** Verified `(said, what_was_heard, what_was_meant)` triples from `../zeroneg/data/train.jsonl` plus domain-specific spatial omission-prohibitions.

**Non-Negotiable Dataset Laws:**
- **Multi-Phrasing Mandate:** Render every oracle graph into **≥5 structurally distinct phrasing families** (`canonical`, `affirmative_canonical`, `conversational`, `declarative_spec`, `procedural`) plus randomized entity names and coordinate scales.
- **LEAK LAW:** Strictly reserve **≥2 unseen grammar families** (`imperative_audit`, `nested_clause`), **unseen hop depths** (`L11–L14`), and **real MountedTileRegistry scenes** (`x-eval-blocklist=true`) exclusively for evaluation. Never train on Sophontic Part III recorded eval packets.

---

### Stage 2 — Differentiable Geometry: Gumbel Boxes in $\mathbb{R}^D$
Hard boxes (`max(0, min(ah, bh) - max(al, bl))` in `box_substrate.py`) have **zero gradient whenever two boxes do not overlap**, causing dead boxes during random-init training.

Train with **Gumbel Boxes** (smooth LogSumExp intersection bounds with temperatures $\beta > 0$, $\tau > 0$):

$$z_{\min,i} = \beta \log\!\left(e^{a_{\min,i}/\beta} + e^{b_{\min,i}/\beta}\right), \qquad z_{\max,i} = -\beta \log\!\left(e^{-a_{\max,i}/\beta} + e^{-b_{\max,i}/\beta}\right)$$

$$\log \text{Vol}_{\text{soft}}(x_{\min}, x_{\max}) = \sum_{i=1}^{D} \log\!\Big(\tau \cdot \text{softplus}\!\big((x_{\max,i} - x_{\min,i}) / \tau\big)\Big)$$

$$\log P(B \mid A) = \log \text{Vol}_{\text{soft}}(z_{\min}, z_{\max}) - \log \text{Vol}_{\text{soft}}(a_{\min}, a_{\max})$$

**Mathematical guarantee:** For all $\beta > 0$, $z_{\min,i} > \max(a_{\min,i}, b_{\min,i}) \ge a_{\min,i}$ and $z_{\max,i} < \min(a_{\max,i}, b_{\max,i}) \le a_{\max,i}$. Since $\text{softplus}$ is strictly increasing, $\log P(B \mid A) < 0$ everywhere without clamping, gradients stay smooth even for disjoint boxes, and annealing $\beta, \tau \to 0.01$ converges directly to the exact hard-box layout in `box_substrate.py` and `box_query.wgsl`.

---

### Stage 3 — Core Model Architecture

#### Option A: Pure Geometric Engine (Path A)
- **Parameters:** `lo[N, D]` and `raw_size[N, D]` (`hi = lo + softplus(raw_size)`), with `D = 32` matching `box_substrate.py`.
- **Optional Vector→Box Encoder:** 2-layer MLP projecting frozen embeddings or entity features into `(lo, raw_size)` for open-vocabulary concepts.
- **Differentiable Operators:**
  - `INTERSECT(A, B)` → Gumbel box `(z_lo, z_hi)` for conjunction ($A \land B$).
  - `TRANSLATE(A, Δ)` → `(lo + Δ, hi + Δ)` for spatial shifts and relational edges.
  - `ABSTAIN` → deterministic trigger if `min_side(A) <= EPS_SIDE` (`1e-30`).

#### Option B: From-Scratch Box-Attention Transformer (Path B, 50M–125M)
If training a standalone sequence reasoner from random init on RTX 5090:
- **Backbone:** 12 layers, $d_{\text{model}} = 768$, 12 heads (GQA optional), SwiGLU FFN, RoPE, `bf16` + FlashAttention (~85M–120M params; fits in <10 GB VRAM with AdamW).
- **Custom Tokenizer (8k–16k vocab):** Dedicated single tokens for coordinates/digits, `[`, `]`, `<=`, `>=`, `CHECK`, `OK`, `FAIL`, `True`, `False`, `ABSTAIN`, and law symbols—eliminating BPE arithmetic fragmentation.
- **Geometric Upgrade (Box-Attention Heads):** On half the heads per layer, project tokens into query/key boxes $(Q_{\min}, Q_{\max})$ and $(K_{\min}, K_{\max})$ of dimension $d_h/2$ and replace symmetric dot products $QK^T/\sqrt{d_h}$ with **asymmetric log-containment logits** $\log P(K \mid Q)$. This builds directional hierarchy and disjointness directly into self-attention.

---

### Stage 4 — Three-Phase Training Objective

Independent-row SFT allows models to memorize surface cues instead of tracking load-bearing premises. Train in three phases:

1. **Phase 1 — Reasoning-First Trace Supervision:**
   Train on deterministic oracle `CHECK` traces followed by the final verdict (`oracle_check_trace()` in `src/harness_first/pipeline/train_v1_map_lora.py`).
2. **Phase 2 — Counterfactual Pair-Flip & Hold-Invariance Loss (Load-Bearing):**
   Always batch `(original, perturbed)` together. Let $m(\cdot)$ be the signed verdict logit margin (`logit(True) - logit(False)` or `log_P(B|A) - log(0.5)`):
   - **Per-side truth:** standard BCE / cross-entropy on both sides.
   - **Flip consistency (`expected_behavior == "flip"`):** penalize $\text{ReLU}(\delta + m_{\text{orig}} \cdot m_{\text{pert}})$ so opposite ground truths must produce opposite signed margins separated by margin $\delta$.
   - **Distractor invariance (`expected_behavior == "hold"`):** penalize $(m_{\text{orig}} - m_{\text{pert}})^2$ so distractor edits cannot shift the model's confidence.
3. **Phase 3 — Verifiable Oracle RL (GRPO / GCPO):**
   Sample $K$ rollouts per pair; award reward `1.0` **iff both sides match the frozen deterministic oracle AND every `CHECK` sub-test matches** (`0.0` otherwise).

---

### Stage 5 — Reference Implementation (PyTorch + ZeroNeg + Hilbert Export)

> **Pin hygiene:** `src/harness_first/pipeline/box_substrate.py` and `src/harness_first/pipeline/box_query.wgsl` are SHA256-pinned in `docs/box_substrate_handoff.json`. Keep new training/bridge code in separate modules unless you intentionally re-mint the handoff manifest.

```python
"""From-scratch Gumbel Box Reasoner + ZeroNeg Grounding + Counterfactual Pair Loss.

Exports trained D=32 boxes bit-exact into the existing Hilbert RGBA atlas
consumed by src/harness_first/pipeline/box_query.wgsl.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

import torch
import torch.nn as nn
import torch.nn.functional as F

from harness_first.pipeline.box_substrate import Box, D, containment, overlap_frac, pack_atlas
from harness_first.pipeline.front_door import FrontDoorError, FrontDoorRouter
from harness_first.pipeline.spatial_oracle import evaluate_scenario

_BANNED_RE = re.compile(
    r"\b(?:no|not|never|none|nobody|nothing|nowhere|neither|nor|cannot|without|no\s+one|no-one)\b"
    r"|\w+n't\b",
    re.IGNORECASE,
)


def has_negation(text: str) -> bool:
    """ZeroNeg form check (protects uppercase digital-logic gates)."""
    cleaned = re.sub(r"\bN(?:OR|AND)\b|\bNOT(?=\s+gates?\b)", "LOGICTERM", text)
    return bool(_BANNED_RE.search(cleaned))


def enforce_affirmative_witness_claim(ir: Mapping[str, Any]) -> None:
    """Reject hidden negations inside an 'affirms' witness_claim."""
    if ir.get("route") == "witness_claim" and ir.get("polarity") == "affirms":
        claim = str(ir.get("claim", ""))
        if has_negation(claim):
            raise FrontDoorError(
                "schema_rejected",
                f"affirmative witness_claim contains negation token: {claim!r}",
                route="witness_claim",
            )


def verify_compiler_roundtrip(
    raw_directive: str,
    *,
    compile_fn: Callable[[str], str],
    extract_scene_json_fn: Callable[[str], str],
    router: FrontDoorRouter | None = None,
) -> dict[str, Any]:
    """Scene-level anti-inversion guard (catches ZeroNeg Rung 1b omission flips).

    Flow: directive -> (raw vs ZeroNeg compile) -> Front Door JSON extraction
          -> FrontDoorRouter spatial_action validation -> evaluate_scenario(scene).
    Both branches must instantiate valid spatial_action scenes and match verdicts.
    """
    r = router or FrontDoorRouter()
    compiled_directive = compile_fn(raw_directive)
    d_raw = r.process(extract_scene_json_fn(raw_directive))
    d_cmp = r.process(extract_scene_json_fn(compiled_directive))

    valid_both = (
        d_raw.status == "ok"
        and d_cmp.status == "ok"
        and d_raw.route == "spatial_action"
        and d_cmp.route == "spatial_action"
        and d_raw.ir is not None
        and d_cmp.ir is not None
    )
    if not valid_both:
        return {
            "pass": False,
            "reason": "scene_instantiation_failed",
            "raw_status": d_raw.status,
            "compiled_status": d_cmp.status,
            "compiled_directive": compiled_directive,
        }

    v_raw = evaluate_scenario(d_raw.ir)
    v_cmp = evaluate_scenario(d_cmp.ir)
    return {
        "pass": v_raw == v_cmp,
        "raw_verdict": v_raw,
        "compiled_verdict": v_cmp,
        "compiled_directive": compiled_directive,
    }


class GumbelBoxReasoner(nn.Module):
    """Differentiable D-dimensional Gumbel Box substrate trained from random init."""

    def __init__(self, num_concepts: int, dim: int = D, beta: float = 0.1, tau: float = 0.1) -> None:
        super().__init__()
        self.dim = dim
        self.beta = beta  # anneal -> 0.01 before hard-box export
        self.tau = tau
        self.lo = nn.Parameter(torch.empty(num_concepts, dim).uniform_(-0.5, 0.5))
        self.raw_size = nn.Parameter(torch.full((num_concepts, dim), 0.5))

    def boxes(self, idx: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        lo = self.lo[idx]
        hi = lo + F.softplus(self.raw_size[idx])
        return lo, hi

    def _log_vol(self, lo: torch.Tensor, hi: torch.Tensor) -> torch.Tensor:
        side = self.tau * F.softplus((hi - lo) / self.tau)
        return torch.log(side.clamp_min(1e-30)).sum(dim=-1)

    def log_containment(
        self, a_lo: torch.Tensor, a_hi: torch.Tensor, b_lo: torch.Tensor, b_hi: torch.Tensor
    ) -> torch.Tensor:
        """log P(B | A) <= 0 everywhere; smooth gradients even for disjoint boxes."""
        z_lo = self.beta * torch.logaddexp(a_lo / self.beta, b_lo / self.beta)
        z_hi = -self.beta * torch.logaddexp(-a_hi / self.beta, -b_hi / self.beta)
        return self._log_vol(z_lo, z_hi) - self._log_vol(a_lo, a_hi)

    def pair_margin_loss(
        self,
        orig_a: torch.Tensor, orig_b: torch.Tensor, orig_y: torch.Tensor,
        pert_a: torch.Tensor, pert_b: torch.Tensor, pert_y: torch.Tensor,
        is_flip: torch.Tensor,
        margin: float = 1.5,
    ) -> torch.Tensor:
        """Joint truth BCE + PairRecord/v1 flip-consistency & hold-invariance loss."""
        log_half = -0.6931472
        m_orig = self.log_containment(*self.boxes(orig_a), *self.boxes(orig_b)) - log_half
        m_pert = self.log_containment(*self.boxes(pert_a), *self.boxes(pert_b)) - log_half

        bce = (
            F.binary_cross_entropy_with_logits(m_orig, orig_y.float())
            + F.binary_cross_entropy_with_logits(m_pert, pert_y.float())
        )
        flip_pen = F.relu(margin + m_orig * m_pert) * is_flip.float()
        hold_pen = (m_orig - m_pert).pow(2) * (1.0 - is_flip.float())
        return bce + 0.5 * (flip_pen.mean() + hold_pen.mean())

    def zeroneg_triple_loss(
        self, said: torch.Tensor, heard: torch.Tensor, meant: torch.Tensor
    ) -> torch.Tensor:
        """ZeroNeg geometric separation: said ⊂ meant, said ∩ heard = ∅, meant ∩ heard = ∅."""
        s_lo, s_hi = self.boxes(said)
        h_lo, h_hi = self.boxes(heard)
        m_lo, m_hi = self.boxes(meant)

        loss_ground = -self.log_containment(s_lo, s_hi, m_lo, m_hi).mean()
        p_sh = self.log_containment(s_lo, s_hi, h_lo, h_hi).exp().clamp_max(1.0 - 1e-6)
        p_mh = self.log_containment(m_lo, m_hi, h_lo, h_hi).exp().clamp_max(1.0 - 1e-6)
        return loss_ground - torch.log1p(-p_sh).mean() - torch.log1p(-p_mh).mean()

    @torch.no_grad()
    def export_hilbert_atlas(self) -> tuple[bytes, int]:
        """Pack trained boxes bit-exact into the power-of-2 Hilbert RGBA atlas."""
        lo = self.lo.detach().cpu().tolist()
        hi = (self.lo + F.softplus(self.raw_size)).detach().cpu().tolist()
        return pack_atlas([Box(l, h) for l, h in zip(lo, hi)])


def audit_zeroneg_box_triple(
    b_said: Box,
    b_heard: Box,
    b_meant: Box,
    *,
    min_contain: float = 0.80,  # UNCALIBRATED placeholder — requires calibration receipt
    max_overlap: float = 0.05,  # UNCALIBRATED placeholder — requires calibration receipt
) -> dict[str, Any]:
    """Hard-box post-export audit matching box_substrate.py / box_query.wgsl semantics.

    NOTE: Default thresholds (0.80 / 0.05) are unmeasured starting placeholders.
    Replace with ROC/quantile-calibrated bounds from a held-out Vector->Box
    calibration receipt before treating them as promotion gates.
    """
    p_sm = containment(b_said, b_meant)
    ov_sh = overlap_frac(b_said, b_heard)
    ov_mh = overlap_frac(b_meant, b_heard)
    return {
        "pass": p_sm >= min_contain and ov_sh <= max_overlap and ov_mh <= max_overlap,
        "calibrated": False,
        "P(meant|said)": round(p_sm, 6),
        "overlap(said,heard)": round(ov_sh, 6),
        "overlap(meant,heard)": round(ov_mh, 6),
    }
```

---

### Stage 6 — GPU Export, Handoff, and 4-Axis Falsification Gate

1. **Anneal & Export:** Anneal `beta, tau` from `0.1 → 0.01`, call `export_hilbert_atlas()`, write the power-of-2 `.rts.png`, and verify with `harness-first-box-handoff` (`src/harness_first/pipeline/box_handoff.py`).
2. **GPU Parity + Hardware Guard:** Execute `src/harness_first/pipeline/box_query.wgsl` on Vulkan with explicit `DeviceType::Cpu` abort; assert `0` verdict mismatches and `0` NaNs against `box_substrate.query()`.
3. **4-Axis OOD Falsification Gate (mandatory before promoting any trained core):**

| Axis | Pass Bar | What It Prevents |
|---|---:|---|
| In-Distribution `PairRecord/v1` Strict Flip | **≥ 95%** | Basic failure to learn the laws |
| Lexical-OOD (unseen nouns / tile names) | **≥ 95%** | Token memorization |
| Depth-OOD (`L11–L12` untrained hop chains) | **≥ 90%** | Fixed-depth shortcutting |
| **Grammar-Shift OOD (2 held-out phrasings)** | **≥ 90%** | **The 34.5% template-overfit collapse** |
| ZeroNeg Disjointness (`said ∩ heard`, `meant ∩ heard`) | **Calibrated threshold** *(start: overlap ≤ 0.05; lock via calibration receipt)* | Cosine-collapse / pink-elephant priming |
| Omission-Prohibition Scene-Level Round-Trip Invariance | **100%** | Rung 1b polarity inversion |

---

## 5. Falsifiable Implementation Ladder (Cheapest-First, Rungs Z1–Z7)

| Rung | Scope | Concrete Artifact / Experiment | Falsifiable Exit Gate |
|---|---|---|---|
| **Z1** *(RECEIPTED ✓ — `0e1033d`, `54df0d1`)* | Witness gate + `affirmative_canonical` | Wire `enforce_affirmative_witness_claim()` into `front_door.py`; add `affirmative_canonical` derived strictly from law text (train-side family + new byte-frozen held-out synth probe) | **CLEARED:** pure-stdlib unit tests pass (51); `has_negation(prompt) == False` audited 0/200 across all 5 laws; zero fingerprint overlap with frozen Eval B; 52 flip / 48 hold |
| **Z2** *(RECEIPTED ✓ — `8df76b2`, `daad283`)* | Reset-vs-Scold repair in Front Door | Injected `spatial_oracle` violations (`n ≥ 20`): single-turn affirmative reset vs. multi-turn reprimand | **MEASURED:** law-denial fix rate reset **70.6%** vs scold **52.9%** (+17.6pp, n=17, temp 0). Token-bloat gate resolved honestly: NOT a single-attempt reduction (reset ~2.2x heavier; scold overtakes from the 3rd repeated failed attempt) — see receipt doc |
| **Z3** *(RECEIPTED ✓ — `852aadd`)* | GPU `DeviceType::Cpu` abort guard | Pin explicit Vulkan backend + abort on `DeviceType::Cpu` in `box_query_runner.py` (per ZeroNeg Rung 2 receipt) | **CLEARED:** forced `llvmpipe` exits non-zero; RTX 5090 Vulkan 710/710 parity (worst err `7.1e-15`) |
| **Z4** *(RECEIPTED ✓)* | Compiler Front-End A/B + Scene Round-Trip | 50-item negated + omission-prohibition spatial memo slice (`data/z4_compiler_ab/`): raw vs. ZeroNeg `compile()` → 14B Front Door → `evaluate_scenario`, gated by `verify_compiler_roundtrip()` | **MEASURED (PASS on Separation scene gate; proof-limiting text audit recorded):** `50/50` zero-negation, `50/50` raw = `50/50` compiled (`+0.0%`), `0/50` scene inversions, `0/50` law drifts; **however** direct text audit caught `9/50` (`18%`, `7/25` omission-prohibitions) text-level spatial inversions masked by the oracle (`34.5 s` p50 compile cost) — Z1 deterministic `affirmative_canonical` templates strictly dominate for spatial laws (`docs/2026-12-23-z4-compiler-ab-receipt.md`) |
| **Z5** *(gated on Vector→Box adapter)* | Path A: Vector→Box Adapter + Gumbel Box + ZeroNeg | Build Vector→Box adapter first, then train `GumbelBoxReasoner` on taxonomy + `../zeroneg/data/train.jsonl` (511 language triples) + paired flips; mint calibration receipt for `min_contain`/`max_overlap`; export Hilbert atlas | Held-out ≥ 85% taxonomy/antonym; calibrated `said ∩ heard` separation; 100% WGSL parity |
| **Z6** | Path B: From-Scratch Box-Attention Core (50M–85M) | Train from random init on Oracle #1 + #2 + #3 with multi-phrasing + Phase 1–3 objective | Clears **≥ 90%** on held-out Grammar-Shift OOD + **≥ 95%** in-dist |
| **Z7** | Path C: Hybrid End-to-End Mount | Connect trained Box Core + Front Door + `wm.glyph` safety laws on live tile corpus | Matches or beats 99.3% Eval B v2 at lower latency; all receipts hash-pinned |

### 5.1 Adjacent Architecture Takeaways (adjudicated 2026-12-19 from research-doc relay)

- **Content-addressed Merkle sub-trees for `MountedTileRegistry`** *(roadmap evolution, actionable as tiles scale 8 → 100+):* evolve the current whole-scene `scene_fingerprint` into incremental per-tile hashes so the Front Door ingests only changed regions. Reference point: a 1M-node scene graph at ~61–122 MiB host-side vs. the same state serialized into a 30B-class KV cache at 1M tokens ≈ 244–274 GiB VRAM (dense 32B, FP16; q4_0 KV-only is 72 GiB) — viewport-scoped subgraph queries, never full-scene context.
- **MTSDF font atlas** *(parked — future pixel_page v1+ / LOD Zoom Law 4):* a single offline `msdf-atlas-gen` atlas would replace fixed font5x7 with resolution-independent text across zoom factors. No current rung needs it; do not schedule ahead of the Z-ladder.
- **Decoupled Transform + OBB narrow-phase** *(parked — only if rotated tiles are ever added):* the axis-aligned `Rect` in `spatial_oracle.py` is exact today; naive AABB recomputation under rotation inflates area up to **3.60× at 45°** (200×40 → 169.71² = 28,800 vs 8,000, verified). If rotation ever enters the tile model, add the two-phase broad/narrow pipeline rather than widening the oracle's `Rect` law.
- **Embedding-space safety fragility (context for the placement law):** peer-reviewed embedding-space attacks reach **100% C-ASR** on open-source models by shifting harmful activations across refusal boundaries — reinforcing that geometric/OS capabilities (`spatial_oracle`, `wm.glyph`, closed schemas, Landlock/seccomp, `tick.lock`) own execution safety, never embedding distance or LLM alignment alone.

---

## 6. Honest Boundaries & Non-Negotiable Constraints

1. **Open-world English boundary:** A 50M–125M model trained from scratch on synthetic logic/spatial corpora will **not** know arbitrary unseen English idioms (e.g., *"welded" → pinned*, *"ferried" → shift*). Keep language translation (Front Door / pretrained encoder) separated from geometric deduction until general-English vocabulary is explicitly covered.
2. **Evidence discipline:** Never report rescued/post-hoc parsing scores in place of strict `PairRecord/v1` flip rates; always log `parse_failures`, `schema_rejections`, and `abstention_rate` alongside accuracy (`RouteMetrics`).
3. **License hygiene:**
   - `PairRecord/v1`: **CC-BY-4.0** (attribution required).
   - `sileod/reasoning-core`: **MIT**.
   - `Sophontic` Part III recorded eval packets: **never train on them**.
4. **Handoff & Factory discipline:** Never modify `box_substrate.py` or `box_query.wgsl` without updating `docs/box_substrate_handoff.json`, and never auto-promote cross-lane `DRAFT` tickets outside their owning lane.
