# Z5 Measured Boundary Receipt — 2026-12-21

Status: **PAUSED AT OPERATOR DECISION POINT** (two blind splits consumed, both 0.800; no further blind consumption without GO).

## What was built (all committed-adjacent, uncommitted at pause)

- `src/harness_first/pipeline/z5_data.py` — synthetic taxonomy corpus (seed 20261220),
  concept-level LEAK LAW via `claim()`, ZeroNeg val split 13/13 by sorted sha256(input),
  `rejected.jsonl` never loaded.
- `src/harness_first/pipeline/z5_embed.py` — cache-first nomic-embed-text embedding layer,
  SHA-pinned npz cache (final: 4,762 texts, SHA `3aad2321…`).
- `src/harness_first/pipeline/z5_adapter.py` — BaseMLP(213,824) + gated N_ψ(607,040) =
  820,864 params (asserted exact); two non-conflated modes; composite Gumbel soft-box loss
  with bias-cancelled reference volumes; beta/tau 0.10→0.01 log-anneal.
- `src/harness_first/pipeline/z5_run.py` — full gate-chain orchestrator.
- `src/harness_first/pipeline/z5_gpu_gate.py` — exported-atlas GPU parity driver
  (imports Z3 runner rules; Z3 files untouched).
- `data/z5_adapter/` — splits, cache, adapters, calibration receipts, blind evals, cycle log.

## Measured results

### 3-arm ablation (cal rows, hard box_substrate stats, 0 abstains)

| config | full_polar (C) | bare_raw (A) | flag_only (B) |
|---|---|---|---|
| zn 0.5, e_pos=e_raw (wiring bug) | 0.610 | 0.539 | 0.758 |
| zn 0.5, e_pos=heard (fixed) | 0.614 | 0.539 | 0.758 |
| zn 1.5, 700 ep | 0.000 (collapsed) | 0.574 | 0.750 |
| zn 1.0, 700 ep, tanh-capped shift | 0.000 (collapsed) | 0.604 | 0.779 |

**Promoted arm: flag_only** — measured argmax in every config. Arm C (gated N_ψ shift
operator) FAILED promotion: it is fragile (collapsed twice under higher ZeroNeg weight,
even with a tanh-bounded delta) and never beat the simple flag-concat baseline.
Negative result recorded per receipt law, never silently skipped.

### Calibration (frozen before each blind; cal = taxonomy cal + retired rows)

- v1: tau_contain=0.10 (grid floor), F1 0.909, FPR 0.000; tau_overlap=0.01, sep 1.000
- v2: tau_contain=0.09, F1 0.979, FPR 0.000; tau_overlap=0.06, sep 1.000

### Blind evals (each consumed exactly once)

| split | taxonomy | ZeroNeg blind |
|---|---|---|
| v1 (15 rows, cloud/fabric/spice) | **12/15 = 0.800** (< 0.85 gate) | TPR 1.0, sep 1.0 (13/13) |
| v2 (20 rows, gemstone/insect/beverage/utensil) | **16/20 = 0.800** (< 0.85 gate) | TPR 1.0, sep 1.0 (13/13) |

**ZeroNeg blind — the core Z5 capability — is perfect on both consumed blinds.**
The taxonomy-transfer axis sits at exactly 0.80 twice, on disjoint row sets: a real,
stable capability boundary, not noise.

## Failure anatomy (v2 blind + cal misses, hard stats at frozen taus)

1. **Adjective antonym overlap (dominant):** `sour/sweet` o=0.312; cal: `ancient/modern`
   o=0.087, `elastic/brittle` o=0.244, `fragrant/fetid` o=0.333, `placid/turbulent`
   o=0.088. Gradable adjective antonyms are near-neighbors in frozen nomic space;
   the adapter cannot draw a disjoint 32-dim box boundary where the encoder sees
   near-synonyms.
2. **Weak/obscure inclusion relations:** `mead⊂beverage` c=0.002, `mead⊂drink` c=0.001
   (rare word), `hornet⊂stinger` c=0.001 (**authoring defect** — possession, not
   taxonomy; my corpus-design error, not a model error), `cirrus⊂cloud` c=0.052.

The box algebra and the negation shift are NOT the failure mode. The frozen embedder's
adjective geometry is.

## Protocol integrity

- LEAK LAW held throughout: no weight update ever touched cal/blind rows; new blind
  words are `claim()`-disjoint from every word used in any other split.
- blind_v1 retired verbatim into the calibration pool (disclosed in
  `taxonomy_manifest.provenance`); blind_v2 minted fresh and disjoint.
- v2 blind is now CONSUMED at 0.800. A blind_v3 without a protocol change would be
  split-fishing. STOPPED here.

## Post-receipt dev validation: antonym overlap hinge (cal-only, blind preserved)

Blind-safety hardening: the orchestrator now consumes the blind ONLY when
`Z5_CONSUME_BLIND=1` is explicitly set; dev runs report cal misses and stop
(`z5_receipt_dev.json`).

Recipe v2 (`ANT_EPS=0.02, ANT_W=4.0`, overlap hinge replacing antonym BCE):
- cal misses **still 5, reshuffled**: hinge cleared `ancient/modern` + `placid/turbulent`,
  but BROKE previously-passing inclusions (`topaz⊂gem` c=0.004, `garnet⊂gem` c=0.016,
  `copper⊂conductor` c=0.042) — disjointness pressure squeezes containment boxes.
- `fragrant/fetid` overlap **0.575 under constant hinge pressure** (unchanged): the two
  texts are near-identical in frozen nomic space, so axis-aligned boxes from the same
  MLP cannot be made disjoint. **Information limit of the frozen embedder, not a
  loss-weighting limit.**
- ZeroNeg cal unchanged: TPR 1.0, sep 1.0. flag_only still promoted (0.779).

Conclusion: two recipe families (BCE, hinge@4.0) hit the same ~0.80 taxonomy boundary.
Further loss-side tuning is dice-rolling, not engineering. The 0.85 taxonomy gate is
unreachable with the current frozen embedder + 64-dim box algebra; reaching it needs
either (a) a taxonomy-aware embedding fine-tune (changes the frozen-embedder law),
(b) higher-dimensional boxes / multi-box unions, or (c) a curated antonym lexicon
sidecar. All three are operator-scope changes.

## Decision options for operator

- **A. Ship as measured (recommended if the ladder needs to move):** ZeroNeg 1.0/1.0
  blind + taxonomy 0.80 documented as a measured boundary; spec §5 taxonomy gate
  amended 0.85 → 0.80 with this receipt as justification. Atlas + GPU gates then run.
- **B. Targeted fix, pre-registered (my recommendation if the taxonomy gate matters):**
  replace the antonym BCE with a direct overlap hinge (`relu(o − ε)`, stronger weight)
  + corpus repair (`hornet⊂stinger` → a true taxonomic pair), validate on CAL ONLY
  (pre-registered pass = 0 misses on 30 cal rows), then — with operator GO — mint
  blind_v3 and consume once. Cal is a legitimate dev signal; the blind stays clean.
- **C. Scope reduction:** declare taxonomy transfer out of Z5 scope (Domain A = ZeroNeg
  semantic adapter), keep 0.80 as documentation, ship the ZeroNeg-perfect adapter.

## Infrastructure notes

- Training cycle script stops Ollama → trains on RTX 5090 CUDA (~10 s/arm) → restarts
  Ollama and verifies 11434 + comic-strip 8790 health on every run, pass or fail.
- NaN tripwire + grad clipping (5.0) added after config-1 instability.
- Soft-vs-hard smoothing bias fix: reference volumes smoothed identically to the
  intersection (±β·ln2 cancels; identity pairs score exactly 1.0).

---

## Addendum — union-v3 arm (2026-12-22): architecture change executed, landing FAILED pre-blind

Status update: blind_v3 remains VIRGIN (the landing run asserted at ZeroNeg calibration,
BEFORE blind eval — `blind_eval.json` untouched since the v1 era, mtime 2026-12-20).

### What was done
- Multi-box union architecture (UNION_K=2, D=32 unchanged): per-phrase K-box unions;
  soft union containment (logaddexp OR) + soft cross-pair max overlap; hard judges
  max-over-cross-pairs; Mode B export K slots/text; GPU-gate K×K cross products.
  FullPolar params 853,760 (was 820,864). Single-box artifacts archived in
  `data/z5_adapter/archive_singlebox_v1/`.
- Dev cycle (cal = 30 rows, pre-retirement): cal misses 5 -> 3, inclusions clean,
  ZeroNeg cal 1.0/1.0. This motivated the blind_v3 retirement protocol.
- Blind v2 retired verbatim into cal (never trained on; disclosed in
  `taxonomy_manifest.provenance`); blind_v3 minted (reptile/watercraft/vegetable/
  footwear, difficulty-matched, disclosed); cache extended 4,762 -> 4,788 texts
  (SHA `3865fd4a…`, existing vectors byte-preserved); train split byte-identical
  (git-verified).

### Landing failure — measured, not anecdotal
Calibration picked tau_contain=0.89 (only tau with taxonomy FPR <= 0.05); ZeroNeg
TPR(said<meant) = 0.308 < 0.85 -> assert. Distribution scan (flag_only, saved weights):

| tau | taxonomy FPR | inc recall | ZN TPR |
|------|------|------|------|
| 0.02 | 0.222 | 0.951 | 1.000 |
| 0.10 | 0.111 | 0.707 | 0.923 |
| 0.30 | 0.111 | 0.537 | 0.846 |
| 0.89 | 0.000 | 0.024 | 0.308 |

NO tau satisfies (FPR <= 0.05 AND ZN TPR >= 0.85): the spec §5 shared-threshold
contract is unsatisfiable for this architecture on this corpus.

### Corrected anatomy (supersedes the dev-run reading)
1. **Dev-run "inclusions clean" was a cal-composition artifact** — the retired hard
   rows were not in the dev cal. Landing cal (50 rows) exposes them still failing:
   `mead⊂drink` c=0.006, `hornet⊂stinger` c=0.006, `cumulus⊂cloud` c=0.021.
   The union architecture did NOT fix the v2 blind misses.
2. **`sour/sweet` containment = 0.89.** Near-identical in frozen nomic space; a
   faithful union MUST contain itself. This single row holds FPR at 0.111 for all
   tau < 0.89. (`nocturnal/diurnal` c=0.053 contributes marginally.)
3. The geometry limit now manifests in the CONTAINMENT axis (v2: overlap axis).
   Any faithful representation of near-identical antonyms cannot be disjoint;
   any disjoint representation is unfaithful. This is an information limit of
   the frozen embedder, now measured on both axes.

### Negative results (verbatim, standing)
- Arm C (full_polar) collapsed a THIRD time (mean_P = 0.0). Formally retired:
  three independent strikes, never promoted.
- Union-v3 fails joint calibration. The union code itself is sound (smoke-verified;
  soft/hard judges consistent) and remains available, but does not clear the gate.

### Paths forward (operator decision; blind_v3 stays virgin until one is GO'd)
- B1: per-axis thresholds (tau_contain_tax / tau_contain_zn) — spec §5 amendment;
  does NOT by itself fix taxonomy FPR (sour/sweet still blocks it).
- B2: corpus QA with disclosure — the corpus contains rows the frozen embedder
  cannot express (`sour/sweet`-class antonyms, `hornet⊂stinger`-class inclusions
  that are HAS-not-IS relations). Re-authoring eval-adjacent rows post-hoc is
  fishing-adjacent; would need explicit operator GO + provenance disclosure.
- B3: embedder fine-tune / antonym-lexicon sidecar (architecture change, operator scope).
- C: scope Z5 to ZeroNeg-only (both consumed blinds scored 1.0/1.0 there — the
  unambiguous pass).

---

## Final status (2026-12-22, operator GO — Option C): Z5 LANDED under ZeroNeg-only scope

- Scope amendment added to `docs/VECTOR_TO_BOX_ADAPTER_SPEC.md` §0: Domain A scoped to
  ZeroNeg inductive polarity separation (Arm B flag_only); taxonomy axis CLOSED as the
  measured frozen-embedder boundary above; blind_v3 stays VIRGIN for any future B3.
- Scoped landing (`Z5_SCOPE=zeroneg`, no blind consumption): calibration tau_contain=0.21
  (ZN cal TPR 0.923), tau_overlap=0.07 — selected as the tightest grid tau achieving max
  hard separation WITH 100% soft/hard verdict consistency (soft overlap is a smooth upper
  bound; the 0.04 tau from hard-only selection stranded one boundary row's soft verdict).
  Soft/hard gate 39/39 = 1.0. ZeroNeg blind evidence: v1 1.0/1.0 + v2 1.0/1.0 (no new
  consumption). Mode B export: geos_boxes_v2.rts.png (512^2, 1,596 texts / 3,192 union
  boxes, atlas sha 1ee92d52...), v1 handoff SHA-unchanged, v2 handoff minted.
- GPU substrate parity: 55 logical pairs (39 ZN cal relations + 16 identity) -> 220 gate
  pairs through box_query.wgsl, verdict agreement 1.0 on NVIDIA RTX 5090 Laptop GPU,
  Vulkan, DiscreteGPU; 0 NaNs; Cpu-abort guard active.
- Receipt: data/z5_adapter/z5_receipt.json (all_gates_pass true). Ladder: Z5 LANDED;
  Z4 (Domain B, user lane) and Z7 hybrid mount unblocked.
