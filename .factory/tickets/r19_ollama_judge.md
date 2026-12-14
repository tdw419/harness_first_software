# TICKET — r19: Land hardened Ollama judge adapter + Judge-vs-Oracle harvest gate

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** GEOMETRIC_REASONING_ROADMAP Phase 2.2 — plug geos-reasoner-v0
  into the Front Door Separation Loop.
- **What the silicon measured:** benign landing — implementation already exists on disk as
  UNTRACKED `src/harness_first/pipeline/ollama_judge.py` + `tests/test_ollama_judge.py`
  (8 tests, suite 497 passed at HEAD 10e3420 + these files). External review found 3 defects
  in the pre-hardening draft; all 3 are FIXED and regression-tested:
  1. `render_prompt` KeyError'd on lod_zoom/capability_band (no `workspace` in their IRs) —
     now renders only present keys via `spatial_oracle.render_prompt(state, "canonical")`
     with a default distractor; generic fallback renderer for shape mismatch.
  2. capability_band `mem_base`/`mem_limit` were dropped — now emitted in fallback renders
     (`mem=[base,limit)`) and covered by oracle canonical phrasing.
  3. Hygiene: host scheme restricted to http/https (file://, ftp:// rejected with ValueError);
     `payload["response"]` isinstance-str guard before verdict parse.
- **Divergence check:**
  - [x] RE-BASELINED — ticket rewritten to land the measured on-disk state (cite:
        tests/test_ollama_judge.py::test_render_prompt_covers_all_five_laws)

## Charter
docs/GEOMETRIC_REASONING_ROADMAP.md Phase 2.2; harness_first lane rules in
`.factory/queue_state.json`.

## Goal
geos-reasoner-v0 reachable through `FrontDoorRouter.process(payload, judge_fn=make_ollama_judge())`
for all 5 spatial laws, stdlib-only, suite green.

## Stages (probe → RED → GREEN → receipt)
- stage-0 (disruption 0): probe all 5 validated IR shapes through `validate_spatial_action`
  (measured: lod_zoom/capability_band lack `workspace`; capability_band target carries
  mem_base/mem_limit; disjointness+pinning targets carry `pinned`).
- stage-1 RED: `test_render_prompt_covers_all_five_laws` fails on the pre-hardening draft
  (KeyError on lod_zoom; missing mem fields on capability_band).
- stage-2 GREEN: hardened adapter on disk; 8 adapter tests + full suite pass on real target.
- stage-3: receipt + queue_state update + commit (add the 2 untracked files; commit message
  notes external-review bug fix provenance).

## Constraints
- Lane rules apply. Stdlib-only core (urllib, json — no new deps).
- Verdict parsing is LAST-LINE-ONLY (collision-era NO/YES in CHECK body must not abstain —
  regression-tested).
- The neural judge is advisory; deterministic oracle owns ground truth.
- No live Ollama dependency in tests (transport mocked); live smoke belongs to r20.

## Measured state (do not re-derive)
- Suite: 497 passed (489 base + 8 adapter tests), 2026-12-14, uv run pytest.
- First full-suite run had 1 load flake (test_egress_proxy, passed in isolation and on rerun).

## Receipt skeleton (first-pass format — fill on landing)
Copy this skeleton to `.factory/receipts/r19_ollama_judge.md` at landing; replace every <...>
and delete nothing.

# RECEIPT — r19: Land hardened Ollama judge adapter

## What PASS proves
<...>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_ollama_judge.py -q
<actual output>
uv run pytest -q 2>&1 | tail -1
<actual output>
uv run python -c "from harness_first.pipeline.front_door import validate_spatial_action, FrontDoorRouter; from harness_first.pipeline.ollama_judge import make_ollama_judge, render_prompt; print(render_prompt(validate_spatial_action({'route':'spatial_action','law':'lod_zoom','target':{'name':'T','rect':{'x1':0,'y1':0,'x2':320,'y2':200}},'camera':{'zoom':0.5,'min_px':64}}))[-60:])"
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- No live geos-reasoner-v0 model has answered through this path (transport mocked); live
  smoke is r20 and requires the cycle-6 export.
- Oracle-vs-judge disagreement harvesting (0600 JSONL ledger) is NOT in this rung — scope
  it into r20 or a follow-up if time-boxed here.
