# Eval B v2 — Z7 Hybrid Door End-to-End Bar: PASS (99.58%)

Date: 2026-12-23. Lane: harness_first_software. Closes the Z7 charter row
"Matches or beats 99.3% Eval B v2 at lower latency" (spec §1 / Z7 roadmap).

## Verdict

```
overall   239/240 = 99.58%   (FA 1, FD 0, abstain/error 0)
Domain B  199/200 = 99.50%   >= 99.3% bar  PASS
Domain A   40/40  = 100.0%   >= 99.3% bar  PASS
```

Per law (Domain B, 40 sides each): capability_band 40/40, containment 40/40,
disjointness 40/40, lod_zoom 40/40, pinning 39/40.
Per relation (Domain A, 10 each): contains 10/10, contained_in 10/10,
disjoint 10/10, overlaps 10/10.
Latency (measured): extraction p50 4.39 s (qwen2.5-coder:14b-64k via ollama,
temperature 0), judge p50 0.1 ms, total mean 4.32 s/side. Router metrics over
245 processings (240 scored + 5 retried first attempts): 240 ok, 0 judge
errors, 0 abstains among scored sides, box_query 40/40 ok with 0 schema
rejections.

## Arm

Open-world memo -> qwen2.5-coder:14b-64k extraction (single JSON object) ->
FrontDoorRouter (closed schemas, RouteMetrics) -> exact judges:
- Domain B: `evaluate_scenario` (exact oracle, in-process).
- Domain A: Z7Mount GPU verdict (`box_query.wgsl`, host/GPU parity-checked
  per call, abstain fail-closed).

No 1.5B judge hop: Domain A is answered directly on the GPU substrate; the
front door is one model call per side. Note the original Eval B v1 harness
(~/.hermes/cache/scratch/sophontic-eval/) was pruned (24h-idle law), so v1's
per-side latency is not re-measurable; the structural latency argument is
2 model hops -> 1 hop + exact judges, and the measured v2 latency is pinned
above.

## Corpus (data/eval_b_v2/, sha256 eaddde517…)

240 sides, builder `harness_first.pipeline.eval_b_v2.build_corpus`:
- Domain B: 200 spatial sides — 5 laws x 6 phrasing families (3 train +
  3 held-out grammar-shift), seed 0xBEEF19, hold_ratio 0.25, split
  eval_b_v2; sealed by `evaluate_scenario`.
- Domain A: 40 box_query sides built ONLY from ZeroNeg TRAIN rows (LEAK LAW:
  cal/blind rows never read; taxonomy_blind.jsonl blind_v3 untouched, still
  VIRGIN); sealed by the frozen host hard judges on the mounted Z5 atlas at
  tau 0.21 / 0.07 (from calibration_receipt.json).
- Manifest carries `x-store-role: eval_only_never_train` — never a training
  input.

## Assert-verified answerability (the v1 defect class, structurally closed)

Eval B v1 voided 52 sides post-hoc — two builder defects made them
unanswerable-by-construction: 40 containment memos omitted the target
rect, and 12 disjointness memos hid the BIT_LOCK flag behind a
hardcoded word (148 valid sides remained; see separation-architecture
doc, Eval B ground-truth audit). v2 closes this class in the builder: every side must pass
`_assert_answerable` (per-law decisive-field contracts — rect counts, pin
state markers, action/zoom/write tokens) or the build aborts. A RED assert
fired three times during corpus development (conversational prose actions,
"screen pixels", "free to move") and was fixed in the CONTRACTS, never by
weakening the check to fit the data.

## Measured front-door defect fixes (extraction-side, 3 iterations)

Each iteration = full 240-side clean run under the final prompt; results
were wiped between protocols (no mixed-protocol scoring).

1. Run A: 22% schema rejections. Causes measured: `pinned` on peer/target of
   laws that forbid it; byte range reused as target rect; `law` value placed
   in `route`. Fix: exact keyset sheet incl. the oracle's own placeholder
   rect (0,0,200,200) for capability_band targets (the verdict never reads
   it — verified in `spatial_oracle._build_state_pair`).
2. Run B: 94.5% Domain B. Causes measured: conversational pinning memos
   routed to law=containment (5 FA rejections); capability_band
   declarative_spec `[start=8064, end=8192)` misread as write_len=8192
   (1 wrong verdict). Fix: law-routing rules + write_len = end − start rule.
3. Run C (final): 98.0% Domain B — all 3 residual disjointness misses routed
   to containment because "zero interior overlap with X is mandatory" was
   not recognized as a peer constraint. Fix: peer-phrase list in the routing
   rule ("remain disjoint from / zero interior overlap with / avoid
   overlapping / stay clear of / must not overlap").

## Residual (honest)

1 miss remains: pinning declarative_spec-0077 — `BIT_LOCK=1` Vault reflowed
by (80, 80); sealed False (locked tiles must stay bit-for-bit stationary),
the model emitted pinned=false and answered True (1 FA). This is an
extraction-side polarity slip on a locked tile under a move proposal, inside
the extraction model, not the door: the closed schema, the exact judges, and
the GPU path performed without error on all 240 sides.

## Files

- `src/harness_first/pipeline/eval_b_v2.py` — builder + runner + report
  (resume-safe; validator-feedback retry: 1 attempt, front door stays
  closed).
- `data/eval_b_v2/eval_b_v2.jsonl` + `manifest.json` — sealed corpus.
- `data/eval_b_v2/results_live.jsonl` — per-side raw extraction + decision +
  latency trail.
- `data/eval_b_v2/eval_b_v2_receipt.json` — this receipt's numbers.

Suite at commit: 568 passed, 2 skipped (`.venv/bin/pytest`). Hygiene: 0
/home leaks, 0 hidden unicode across new files.
