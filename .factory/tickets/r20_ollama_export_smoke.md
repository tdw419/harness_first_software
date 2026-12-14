# TICKET — r20: Ollama GGUF export helper + live smoke gate for geos-reasoner-v0

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** GEOMETRIC_REASONING_ROADMAP Phase 2.2 tail — export the trained
  LoRA core into a promptable local Ollama model.
- **What the silicon measured:** cycle-6 training complete (proc_73baa02a8770,
  geos_lora_c6/final_adapter saved); full-gate strict scoreboard and the ≥90% exit-gate
  decision are adjudicated in GR_LANE_STATUS.md (scratch: sophontic-eval). Export is gated
  on the adjudicated gate result — DO NOT promote below 90% strict on the spatial gate
  (see Constraints).
- **Divergence check:**
  - [x] ALIGNED — this ticket solves the measured wall (first promptable local judge).

## Charter
docs/GEOMETRIC_REASONING_ROADMAP.md Phase 2.2 + exit gate paragraph; harness_first lane
rules in `.factory/queue_state.json`.

## Goal
`ollama create geos-reasoner-v0` from the adjudicated cycle adapter, with a repeatable
live smoke gate: 5 schema-valid IRs (one per law) answered end-to-end through
`FrontDoorRouter.process(..., judge_fn=make_ollama_judge())` against the served model.

## Stages (probe → RED → GREEN → receipt)
- stage-0 (disruption 0): measure — adapter dir exists, merge determinism (two merges of
  the same adapter produce identical safetensors hashes), ollama CLI present.
- stage-1 RED: smoke gate script fails while geos-reasoner-v0 is absent from `ollama list`
  (or on transport error) — proves the gate can fail.
- stage-2 GREEN: export helper (`scripts/export_geos_ollama.py` or scratch-equivalent
  promoted into repo) produces Modelfile+GGUF; `ollama create geos-reasoner-v0`; smoke
  gate passes: 5/5 laws return a strict-parsed verdict and status="ok" (verdict correctness
  is NOT gated here — the deterministic oracle still owns truth).
- stage-3: receipt + queue_state update + commit.

## Constraints
- Lane rules apply. GATE PRECONDITION: only run export if the adjudicated cycle-6 strict
  spatial gate ≥ 90% (GR_LANE_STATUS.md receipt). If below, this ticket stays DRAFT and the
  next training cycle takes priority.
- VRAM handoff: `ollama stop gpt-oss-64k` (or equivalent) before merge/GGUF quantization;
  measured free VRAM recorded in receipt.
- Live smoke uses temperature=0 and the trained canonical phrasing via
  `ollama_judge.render_prompt` — no new prompt formats.
- Keep Modelfile SYSTEM prompt identical to the trained system prompt family.

## Measured state (do not re-derive)
- Adapters on disk: geos_lora_c5/final_adapter, geos_lora_c6/final_adapter (scratch:
  ~/.hermes/cache/scratch/sophontic-eval/).
- Cycle scoreboard receipts: GR_LANE_STATUS.md (c4 81.2/83.8/6.0-era text, c5 87.5 spatial
  frame, c6 adjudication pending at ticket-writing time).
- Adapter tests: 8 passing (r19 scope); suite 497.

## Receipt skeleton (first-pass format — fill on landing)
Copy this skeleton to `.factory/receipts/r20_ollama_export_smoke.md` at landing.

# RECEIPT — r20: Ollama export + live smoke gate

## What PASS proves
<...>

## Commands and outputs (paired in the same fence)
```bash
ollama list | grep geos-reasoner-v0
<actual output>
<smoke-gate command — 5 IRs through FrontDoorRouter + make_ollama_judge>
<actual output: 5 lines, one per law, verdict + status>
```

## What this does NOT prove (proof-limiting section — required)
- Smoke proves WIRING (strict-parseable verdicts reach FrontDoorRouter), not accuracy —
  verdict correctness vs the deterministic oracle is scored separately in the eval lane.
- No benchmark claim about latency or VRAM headroom beyond the measured smoke run.
