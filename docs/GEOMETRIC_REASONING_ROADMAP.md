# Geometric Reasoning Roadmap — Decision-Gated, Post-Probe

- **Date:** 2026-12-13
- **Status:** ACTIVE — Phases 0–2 complete; Branch B selected; Box Track B2
  Steps 1–3 passed; live desktop mount delegated to the GeOS lane
- **Companion:** `docs/2026-12-12-geometric-reasoning-separation-architecture.md`
- **From-Scratch + ZeroNeg Guide:** `docs/2026-12-19-building-a-geometric-reasoner-from-scratch-with-zeroneg.md`
- **Probe receipts:** `~/.hermes/cache/scratch/sophontic-eval/PROBE_RECEIPT.md`

## Phase 0 — Falsification Gate (COMPLETE, 2026-12-12/13)

Full matrix, strict flip rate, Sophontic's own PairRecord/v1 scorer, our RTX 5090:

| Axis | Sophontic-124M | qwen2.5-coder:14b (strict / rescued) |
|---|---:|---:|
| In-Dist MiniBench | 100.00% | 29.2% / 76.7% |
| Lexical-OOD (wordbase.db nouns) | 98.53% | 18.3% / 69.2% |
| Depth-OOD L11 / L12 | 99.67% / 92.67% | 30.6% / 26.4% (56.3% rescued floor overall) |
| **Grammar-Shift OOD** | **34.5%** (flat ~35% every level, 0 parse failures) | *qwen arm in flight* |

**Fork Decision: BRANCH B — BUILD.** The checkpoint is lexical-invariant,
depth-robust, and grammar-bound: it collapses even on single-hop L1 puzzles when
only sentence phrasing changes, and answers identically across counterfactual
sides. It is demoted to canonical-template reference only — never trusted
off-grammar. qwen's grammar arm completes the head-to-head; either way the build
decision stands (qwen is grammar-robust but weak at strict coherence).

## Phase 1 — Oracles (start any time; scratch/stdlib only)

1. **Oracle #2 — Spatial Compositor generator:** stdlib PairRecord/v1 generator
   for the 5 GeOS spatial laws (Containment, Disjointness, Pinning, LOD Zoom,
   Capability Band), exact box math, deterministic truth. Zero touch on the
   geometry_os_glyph rung321–326 lane.
2. **Oracle #1 — sileod/reasoning-core** for symbolic/kinship/Horn diversity.
   LICENSE: verified MIT (PyPI v0.3.0) during this probe — gate closed.
3. **Phrasing-diversity verbalizer (NEW, mandatory):** the grammar collapse proves
   phrasing is the decisive axis. Oracle graphs must be re-rendered into many
   natural phrasings (Ollama, deterministic round-trip guard on quantifiers)
   before training. Method proven in `ood_grammar.py`.

**Exit gate:** ≥300 verified counterfactual pairs spanning ≥3 phrasing families
per law + a held-out grammar-shift split (same method as this probe) reserved as
the eval set. Measured baseline flip-rates recorded in a receipt.
**— PASSED 2026-12-13.** 500 pairs landed (300 train + 100 held-out frame-dial
+ 100 frame×vocab, commit 4c8eeff, audited 400/400 through the official
PairRecord.from_dict). Baselines measured on RTX 5090: 124M **0/80 strict**
(constant-`False` degenerate, 0 parse failures; control on in-grammar prompts
sane) and qwen2.5-coder:14b 24.3% strict / 35.7% rescued (v1) — vocabulary
dial: no effect on 124M, within noise for qwen. Spatial layout reasoning is
unheld by both incumbents; receipts in
`~/.hermes/cache/scratch/sophontic-eval/GR_LANE_STATUS.md`.

## Phase 2 — Hardened Separation Loop (harness_first)

1. Schema-validated Front Door: Ollama emits typed JSON premises/scene-graph,
   deterministically validated before any Judge runs; parse-failure, abstention,
   and per-route coverage logged as primary metrics (closes the silent-misparse
   hole the external audit flagged).
2. r18 (after r16/r17 promote): stdlib seccomp-BPF in
   `src/harness_first/common/_landlock_exec.py` — deny SOCK_DGRAM + IPPROTO_MPTCP
   without userns (host verified: apparmor_restrict_unprivileged_userns=1).
3. PairRecord/v1 paired coding evals over WorktreeVerifier for Ollama/ACP agents.

**— COMPLETED 2026-12-15.** The schema-validated Front Door and route metrics
are covered by the repository suite; r18 landed layered Landlock + seccomp-BPF
network closure; r19 landed the hardened five-law Ollama judge adapter; and r20
landed the adapter→GGUF→Ollama export helper plus a real five-law live smoke
gate. The promoted `geos-reasoner-v0` wiring gate returned `status=ok` for all
five laws. Accuracy remains owned by the deterministic oracle and held-out
paired evaluation, not by the smoke examples.

## Phase 3 — Live GeOS Integration (ONLY after rung321–326 clears)

1. Stage the 5 spatial laws into geometry_os_glyph in verified Glyph v3 dialect
   (LOAD_B byte lanes, LDI scratch + reg-reg ADD, JGT instead of JGE, mandatory
   `.assert_end_below` guard) — assembly-gated.
2. Geometric Orchestrator via pixel_bridge/AgenticProxy: natural-language layout
   proposes; Glyph laws verify; only then do pixels move.
3. **Phase 3b (mainline, Branch B):** fine-tune a compact local core / lexicon
   Box Adapter on the RTX 5090 using Oracle #1 + Oracle #2 + curated wordbase.db
   triples (5k–20k slice, not 1.33M). Never train on Sophontic Part III records.

### Phase 3b Track B2 measured state (2026-12-14/15)

- **Step 1 LANDED (`586d6f8`):** pure-stdlib D=32 box geometry, asymmetric
  containment/disjointness, explicit degenerate abstention, bit-exact Hilbert
  RGBA atlas packing, and the matching log-volume WGSL query kernel.
- **Step 2 PASS:** the fresh 300-concept synthetic taxonomy/antonym box model
  reached 595/720 = 82.6%, clearing its ≥80% gate.
- **Step 3 PASS:** RTX 5090 WGSL execution matched the unpacked-f32 Python
  oracle on 710/710 verdicts (max absolute statistic delta 7.91e-06, zero NaNs)
  and measured 0.42 ms per 10,000 warm queries with compile/upload excluded.
- **Handoff PINNED:** `docs/box_substrate_handoff.json` locks the four artifact
  hashes/sizes, both Python/WGSL source hashes, and ten Step-2/3 receipt fields;
  `harness-first-box-handoff` verifies the bundle before cross-lane use.
- **Step 4 DELEGATED:** the desktop mount ticket is staged as DRAFT in the
  `geometry_os_glyph` lane. Its prerequisite rungs 321–326 are LANDED, but that
  lane currently owns active later work; only its builder may promote the
  ticket. Do not duplicate or auto-promote it from this repository.

**Exit gate for any trained core:** ≥90% strict flips on the held-out
grammar-shift split — the bar the 124M failed at 34.5% — plus ≥95% in-grammar.

## Boundaries (unchanged)

- Licenses: PairRecord/v1 CC-BY-4.0 (attribution); Sophontic code/checkpoints
  BSD-3-Clause + patent reservation; Part III recorded eval data: no training.
- KVM owns serial Linux virtualization; GPU compute owns parallel geometry.
- Factory promotion remains evidence-gated: DRAFT work is never auto-promoted,
  and cross-lane integration is performed only by the owning lane's builder.
