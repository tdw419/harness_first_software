# Geometric Reasoning & The Separation Hypothesis: How a Small Local "Logic Judge" Works

- **Date:** 2026-12-12
- **Status:** Architecture Explainer & Measured Evaluation Record
- **Companion Docs:**
  - `docs/Two-Tier Agentic Harness Architecture.md`
  - `docs/2026-12-09-self-diagnosing-self-patching-software.md`
- **Purpose:** Explain in plain English — backed by measured local benchmarks — how a tiny (~650 MB) geometric reasoning model works, why it beat a 113× larger LLM on unseen-vocabulary logic pairs, how local LLMs (Ollama) pair with it for fluent English and training, and where its hard boundaries sit.

---

## 1. Plain-English Summary: What Just Happened

Most AI today relies on **size**: giant models with tens or hundreds of billions of parameters memorize patterns across trillions of web tokens. That makes them fluent in English, but surprisingly fragile on strict logic — change **one word** in a prompt (`"Jrells are happy"` → `"Jrells are NOT happy"`) and standard models often fail to flip their answer consistently.

In our local RTX 5090 benchmark using the **Perturbation Paradigm (`PairRecord/v1`)**, a tiny **124M-parameter (~652 MB) geometric reasoning checkpoint** (`SophonticAI/Geometric-Reasoner-124M`) was tested head-to-head against a **113× larger local coding LLM** (`qwen2.5-coder:14b-64k`):

| Benchmark Arm | What It Tests | `Sophontic-124M` (652 MB) | `qwen2.5-coder:14b` (~9 GB) |
|---|---|---:|---:|
| **In-Distribution (MiniBench)** | Canonical vs. minimally perturbed syllogisms (synthetic tokens) | **100.0%** | 29.2% strict / 76.7% *(rescued parsing)* |
| **Lexical OOD (unseen English words)** | Same grammar and logic, brand-new real English nouns never seen in training | **98.53%** | 18.3% strict / 69.2% *(rescued parsing)* |
| **Structural OOD (unseen depth)** | Same grammar, deeper hop chains (L11–L12, oracle-verified) | **96.17%** (L11 99.67 / L12 92.67) | 28.5% strict / 56.3% *(rescued floor, truncation-penalized)* |
| **Grammar-Shift OOD (unseen sentence style)** | Same vocabulary, logic, and answers; only phrasing re-rendered outside the canonical grammar (3,000 pairs, pair-id aligned) | **34.5%** (flat ~35% at every level incl. single-hop L1, 0 parse failures) | 2.5% strict / 64.2% *(rescued; 219/240 answers prose-format, 3 unrescuable)* |

*Scoring regimes: **strict** = Sophontic's own `PairRecord/v1` parser (`parse_failures` count as incorrect — qwen answers in lowercase prose, which the canonical-label contract rejects); **rescued** = diagnostic post-hoc parse (markdown-stripped, case-folded, last verdict token) reported separately and never substituted for strict numbers. Receipts: `~/.hermes/cache/scratch/sophontic-eval/PROBE_RECEIPT.md`.*

### What this result proves — FINAL 4-AXIS VERDICT (probes complete 2026-12-13)
- **Proven (lexical):** The 124M model did **not** merely memorize made-up tokens (`trell`, `jrell`). When every content word was swapped for unseen English vocabulary, it held **98.53% strict flip coherence**, proving a 652 MB local model can learn real **variable binding and dependency tracking**.
- **Proven (depth):** The checkpoint holds **96.17%** on untrained hop depths (L11 99.67%, degrading gracefully to 92.67% at L12, hops 14–16, oracle-verified fixtures).
- **Proven (grammar-bound — THE DECISIVE RESULT):** With vocabulary, logic, and answers held byte-identical and only sentence phrasing re-rendered, the checkpoint collapses to **34.5%**, flat at every level including single-hop L1, with **zero parse failures** (pure logical failure: it answers identically across counterfactual sides, ignoring flipped premises). The checkpoint is a **canonical-grammar pattern matcher**, not a general reasoner.
- **qwen inverts on this axis:** format-rescued qwen holds **64.2%** on grammar-shift (vs. 76.7/69.2/≤56.3 in-dist/lexical/depth) — grammar-robust but logically weaker everywhere. **Neither model is a judge on its own:** 124M has logic sharpness without grammar generality; qwen has grammar generality without logical sharpness.
- **FINAL DECISION — BUILD, do not adopt (Branch B):** Adopting the 124M as a general Logic Judge is falsified. It is retained at most as a canonical-template reference. Our own compact core must be trained on multi-phrasing oracle data (deterministic oracle owns labels; LLM verbalizer owns phrasing diversity) with the exit gate ≥90% strict flips on a held-out grammar-shift split — the bar the 124M failed. Roadmap: `docs/GEOMETRIC_REASONING_ROADMAP.md`.

---

## 2. The Two-Part Local Brain (The Separation Hypothesis)

Standard monolithic LLMs force one set of weights to do **three conflicting jobs** at once: memorize encyclopedic facts, speak fluent natural English, and execute strict multi-step logic.

The **Separation Hypothesis** splits those jobs into clean layers — matching the exact architecture already built in `harness_first`:

```text
  YOU (Plain Natural English Prompt)
       │
       ▼
  ┌─────────────────────────────────────────────────────────────────────┐
  │  1. FRONT DOOR — Local LLM (Ollama: qwen2.5-coder / gpt-oss)        │
  │     Translates messy natural English into clean canonical premises  │
  │     and a structured query. Handles idioms, grammar, and context.   │
  └───────────────────────────────┬─────────────────────────────────────┘
                                  │
         ┌────────────────────────┴────────────────────────┐
         ▼                                                 ▼
  ┌──────────────────────────────┐         ┌──────────────────────────────┐
  │  2. WITNESS (Swappable)      │         │  3. JUDGE (Compact Core)     │
  │  External factual memory —   │────────▶│  • ~650 MB Geometric Reasoner│
  │  updates instantly without   │ context │    or Vector→Box Adapter     │
  │  retraining weights:         │         │    (strict flip coherence)   │
  │  • RAG vector DB             │         │  • Deterministic Code Gates  │
  │  • FTS5 Rule Memory (r6/r10) │         │    (WorktreeVerifier +       │
  │  • Lexicon / Wordbase graph  │         │     Landlock ABI v8)         │
  │  • Code dependency graph     │         │                              │
  └──────────────────────────────┘         └──────────────┬───────────────┘
                                                          │ Exact verdict +
                                                          │ proof chain
                                                          ▼
  ┌─────────────────────────────────────────────────────────────────────┐
  │  4. BACK DOOR — Local LLM (Ollama)                                  │
  │     Renders the exact verdict + proof chain + Witness definitions   │
  │     back into smooth, natural English (cannot contradict the Judge).│
  └─────────────────────────────────────────────────────────────────────┘
```

**Why this split works:**
- **Facts stay fresh:** Updating your codebase, RAG docs, or lexicon updates the **Witness** immediately — no expensive weight retraining.
- **Logic stays sharp:** The compact **Judge** focuses purely on structural tracking and deterministic verification rather than memorizing web text.
- **English stays fluent:** Existing local LLMs already excel at English I/O; they don't have to be replaced to get geometric rigor.

---

## 3. Why Standard Vector LLMs Struggle With Negation & Hierarchy

A vector LLM's hidden states are *already* geometry — points/rays on a high-dimensional hypersphere where attention computes dot products (angles). That standard point-vector geometry has **two structural blind spots**:

1. **Dot products are symmetric:**
   `cos(dog, animal) == cos(animal, dog)`. A plain point vector has no built-in way to represent **asymmetric inclusion** (`dog ⊂ animal`, NOT `animal ⊂ dog`).
2. **Negation collapses:**
   Measured locally on `nomic-embed-text`, `"X is happy"` and `"X is NOT happy"` sit at **`0.85–0.96` cosine similarity** because they share almost the same words. When a model guesses by surface similarity, flipping `"happy"` to `"not happy"` often fails to flip the answer.

### Spelling Shapes vs. Semantic Geometry
It is important to distinguish two different uses of "geometric shapes for words":

| Approach | What It Captures | Best Use |
|---|---|---|
| **26-gon letter polygon** *(1 vertex per letter A–Z)* | Spelling path (`C → A → T`). `CAT`, `CAR`, and `BAT` look nearly identical while `DOG` and `PUPPY` look unrelated. | **Visual orthographic glyphs** & compact UI fingerprinting — *not* semantic deduction. |
| **High-D Box Embeddings / Hyperbolic Cones / VSA** | Meaning & logical relations derived from definitions, taxonomies, and entailment pairs. | **Real geometric deduction:** volume = generality (`poodle ⊂ dog ⊂ animal`), inclusion = transitivity (`A ⊂ B ∧ B ⊂ C ⇒ A ⊂ C`), disjointness = negation (`happy ∩ not_happy = ∅`). |

**Vector → Box Adapter (fast local bridge):** You don't need to train an LLM from scratch to get asymmetric geometry. A tiny 2-layer projection head (`box_min`, `box_max = box_min + softplus(size)`) trained on top of frozen embeddings (`nomic-embed-text` / `all-MiniLM-L6-v2`) converts point vectors into containment boxes in minutes on a single GPU.

---

## 4. How the Perturbation Paradigm (`PairRecord/v1`) Measures Real Reasoning

Single-question accuracy hides shortcuts: a model can guess right on 70% of static items by matching surface words without tracking the logical chain.

The **Perturbation Paradigm** (`PairRecord/v1`, licensed **CC-BY-4.0**) grades **paired counterfactual records** instead:

1. **Canonical item:** premises lead to answer `A` (e.g., *"Every trell is a jrell. Jrells are happy. Pip is a trell. Is Pip not happy?"* → **False**).
2. **Perturbed item:** alter **one load-bearing premise** (*"Jrells are not happy"*) while keeping all distractors identical → answer **must flip** to **True**.
3. **Strict Flip Rate:** credit is awarded **only** when the model answers **both** sides coherently (plus separate **hold / negative controls** where changing a distractor must *not* flip the answer).

### Applying `PairRecord/v1` to `harness_first` (Code Verification)
The same contract upgrades coding-model evaluation on top of `WorktreeVerifier`:
- **Canonical bug (`a`):** one load-bearing defect in a fixture repo → requires patch `X` passing RED → GREEN → SUITE.
- **Perturbed bug (`b`):** flip the load-bearing defect in the same repo with the same surrounding distractors → requires opposite patch `Y` passing RED → GREEN → SUITE.
- A model that memorized common patches passes `a` and fails `b`; a model actually reading the receipt and code passes both.

---

## 5. How Local LLMs (Ollama) Help Train a Compact Geometric Core

Local Ollama models (`qwen2.5-coder:14b`, `gpt-oss-64k`, `nomic-embed-text`) can build training data at **$0 API cost** — under **one non-negotiable law**:

> **Golden Rule:** A **deterministic solver** (Prolog/Python Horn oracle, `sileod/reasoning-core`, or `WorktreeVerifier` for code) ALWAYS owns the ground-truth labels. Ollama owns **language diversity, relation extraction, and hard negatives** — never logical truth.

1. **Natural-Language Verbalizer (beats template overfit):**
   Deterministic solver generates exact logical graphs + guaranteed `PairRecord/v1` labels → Ollama rewrites each rigid rule into 10 varied, natural-English phrasings + realistic distractors while keeping the oracle's truth label locked.
2. **Adversarial Hard-Negative Miner (beats negation collapse):**
   Ollama generates minimal 1-word flips (`not`, `only`, `except`, `all ↔ some`) and classic fallacies (affirming the consequent: `A → B` and `B` ⇏ `A`) so geometric boundaries carve sharp disjointness.
3. **Lexicon Ontology Extractor:**
   Run frozen embeddings for base coordinates, then batch-run Ollama over lexicon `definition` + `examples` rows to extract clean `is_a` (inclusion), `antonym`/`disjoint` (separation), and `translation` (overlap) triples for a Vector → Box adapter.
4. **Oracle-Filtered Curriculum Distillation:**
   Have a larger local model generate step-by-step derivations across progressive hop counts (`1-hop → 3-hop → 6-hop`), keep **only** traces where **both** sides of the `PairRecord/v1` pair pass the deterministic verifier, and distill those high-epiplexity traces into a compact model.

---

## 6. Hardware Physics: Where GPU Geometry Shines vs. Where KVM Belongs

Understanding **data dependencies** prevents building on the wrong layer:

| Workload | Best Execution Engine | Why |
|---|---|---|
| **Geometric reasoning over 10k–1.3M shapes** (box inclusion, nearest-shape lookup, parallel UI layout, swarms of tiny `.glyph` organs) | **GPU Compute (WGSL / CUDA / SPIR-V)** | Zero cross-element dependency — thousands of GPU cores evaluate all shapes simultaneously (**50–100× faster than CPU**). |
| **Booting & virtualizing a legacy serial OS** (Linux, XFCE, GTK, browsers) | **CPU Hardware Virtualization (KVM + zero-copy GPU DMA-BUF)** | Legacy OS execution is a sequential instruction chain (`PC → PC+1`); putting sequential instructions into geometric shapes cannot remove Amdahl's Law dependencies. Let KVM run Linux at 100% native CPU speed and mount its finished framebuffer zero-copy onto the GPU canvas. |

---

## 7. Honest Boundaries & License Notes

- **Structural OOD is still open:** Wait for the Structural-OOD benchmark arm before committing a multi-rung factory roadmap to any specific 124M checkpoint.
- **Front-door parsing ceiling:** In the Separation Hypothesis hybrid, if the front-door LLM misparses an ambiguous idiom into the wrong constraint, the geometric Judge faithfully solves the wrong constraint.

---

## 8. The Separation Test: MEASURED (2026-12-17) — 99.3% end-to-end on zero-overlap blind Eval B

Section 1's verdict ("neither model is a judge on its own") was a hypothesis on borrowed checkpoints. We then built our own two-tier stack and measured it end-to-end. Full receipts: `~/.hermes/cache/scratch/sophontic-eval/GR_LANE_STATUS.md`; audit script: `evalb_audit.py` (exact-rng builder replication, assert-verified).

**Architecture:** `qwen2.5-coder:14b-64k` Front Door (extracts canonical scenario JSON from an open-world English memo — synonym binding: welded/bolted→pinned, ferried→shift, hull/bay→workspace) → `so.render_prompt(state, 'canonical')` → **geos-reasoner-v0** (our own 1.5B DPO/SFT ladder, 1.65 GB q8_0) answers CHECK-protocol on the canonical rendering.

**Eval B** (200 sides, 5 laws, zero-overlap blind set, seed 0xBEEF19) required a ground-truth audit first — exact-rng builder replication found **two builder defects** that made 52 sides unanswerable-by-construction (40 containment memos omitted the target rect; 12 disjointness memos hid the BIT_LOCK flag behind a hardcoded "loose" word). Those are voided, not guessed; the builder is fixed for Eval B v2. The remaining 148 sides' sealed answers match the frozen oracle on all 200 (0 mismatches) — ground truth is sound.

| Arm | Score on the 148 valid sides |
|---|---:|
| Standalone 1.5B, C19 (best SFT) | **70.9%** (FA 33 / FD 10) |
| Standalone 1.5B, C20 DPO | **66.9%** (FA 30 / FD 19) |
| **14B Front Door → v0 Judge** | **99.3%** (147/148, FA 0 / FD 1 — sole miss: one lod_zoom false-deny) |

Per-law end-to-end: capability_band 40/40, disjointness 28/28, lod_zoom 39/40, pinning 40/40. Front-door extraction fidelity alone: 143/147 = **97.3%** — Section 7's "front-door parsing ceiling" concern is now a measured 2.7% residual, and three of the failure classes that initially looked like extraction errors were harness contract flaws, not model errors (unnamed-workspace promotion, band-rect over-demanding schema, degenerate distractor fields).

**What this proves:** the blind bottleneck of every 1.5B cycle (c16→c20: canonical 64→89, blind Eval B stuck at 62–71%) was open-world English phrasing, not geometry or arithmetic. A 14B semantic front door + a small canonical-math judge clears 99.3% blind — the ≥85 bar no standalone 1.5B configuration ever met. The 99.3% is in-distribution for the judge *by design*: the judge only ever answers canonical-rendered prompts, and the front door normalizes unseen English into that distribution. The novelty being measured is the front door's fidelity on phrasing the judge never sees.

**Honest boundaries:** one judge model, one blind set, 148 sides; the two-tier loop adds a 14B inference hop per query; C21 GRPO on the standalone 1.5B is cancelled as dead weight — the ladder forward is front-door deployments or a larger judge.
- **License hygiene:**
  - `PairRecord/v1` schema & docs: **CC-BY-4.0** (free to adopt with attribution).
  - `SophonticAI/Geometric-Reasoner-124M` code & checkpoints: **BSD-3-Clause** (with explicit patent reservation); **recorded evaluation packets (Part III)** allow viewing, reproduction, and aggregate reporting only — **never train on Sophontic's recorded eval records** without written permission. Always generate fresh training/eval pairs from permissive open sources (e.g., `sileod/reasoning-core` MIT or your own lexicon/corpus).
