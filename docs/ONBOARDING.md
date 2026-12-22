# ONBOARDING — harness_first_software (Geometry OS native app layer)

Welcome. This project has an unusual but strict working culture. Read this
before touching anything; it will save you a rejection cycle.

## Mission (one paragraph)

We are building the native Tier-1 application layer for **Geometry OS** — a
spatial compute substrate where deduction runs as box arithmetic on a GPU
atlas and apps are compiled `.rts.png` executables. Two active fronts:

1. **Z-ladder (this repo, `src/harness_first/`)** — Vector→Box adapter (Z5,
   LANDED), GPU box-query substrate (Z3, frozen), ZeroNeg polarity corpus,
   next: Z7 hybrid mount.
2. **FlashX factory lane (`../flashx`)** — autonomous builder loop producing
   apps rung-by-rung from `docs/CHARTER.md` (49 rungs, R041–R049 loaded),
   with hardcoded gates (`tile_mount.rs`, `wm.glyph`, spatial oracle) that
   are NEVER bypassed.

## Entry-point docs (read in this order)

1. `docs/VECTOR_TO_BOX_ADAPTER_SPEC.md` — Domain A contract + §0 Scope
   Amendment (what is landed vs closed and why).
2. `docs/2026-12-21-z5-measured-boundary-receipt.md` — the honest-results
   culture in artifact form: negative results recorded verbatim.
3. `docs/GEOMETRIC_REASONING_ROADMAP.md` — Z-ladder map (Z1…Z7).
4. `../flashx/docs/CHARTER.md` — rung definitions, Arc order, binding LAWS.
5. `docs/FLASHX_RTS_APP_GUIDE.md` — how `.rts.png` apps get authored.

## Non-negotiable laws (violate one = your PR is rejected)

- **Verification-first.** Every claim carries a measured receipt (tool
  output, SHA, gate result). Agent self-reports are not evidence.
- **Honest results.** Negative results land verbatim. No metric fudging,
  no post-hoc eval edits, no threshold moved to make a gate pass.
- **Blind discipline.** `data/z5_adapter/taxonomy_blind.jsonl` (blind_v3) is
  VIRGIN — never train on it, never evaluate against it without explicit
  operator GO (`Z5_CONSUME_BLIND=1`). Consuming it is a one-shot, irrevocable.
- **Hard gates are never bypassed.** `tile_mount.rs` + `wm.glyph` + oracle
  + `box_query.wgsl` are SHA-pinned. New work mints v2 handoffs; v1 stays
  byte-identical.
- **Hygiene.** Zero `/home/<user>` path leaks and no secrets in any
  committed file. Scan before every commit.
- **LEAK LAW.** Eval rows are never trained on; splits stay disjoint at
  input-SHA level.
- **Queue ownership.** FlashX rungs are claimed by the lane machinery, not
  by hand. `check_ticket.py` is shared machinery — semantics untouched.

## Landmines (protected / frozen)

- `~/zion/data/` (the operator's protected dataset tree) — NEVER delete or alter.
- Glyph kernels `21b7e67f` / `6d31e598` — frozen.
- `docs/box_substrate_handoff.json` (v1), `box_substrate.py`,
  `box_query.wgsl` — pinned; changes mint a v2 handoff instead.
- Tier-3 paths (`data/*`, `wwwroot/*`, `apps/linux`) need explicit
  per-item operator GO.

## Verify your environment

```bash
pytest -q                                   # expect 546 passed
# Z5 scoped re-landing (~40s): training runs in the .venv-train torch env;
# the GPU gate leg shells out to the system python3 with wgpu.
Z5_SCOPE=zeroneg PYTHONPATH=src .venv-train/bin/python -m harness_first.pipeline.z5_run
# flashx lane ticket machinery (operator-local tooling — NOT in this public repo):
python3 ~/.hermes/scripts/check_ticket.py --self-test   # SELFTEST PASS
```

Z3 parity receipt: 710/710 CPU↔Vulkan, worst delta 7.1054e-15 (RTX 5090).
No discrete GPU is required for CPU/stdlib development — llvmpipe verifies
that the RED CPU-abort guard fires; hardware-Vulkan parity receipts require
a real Vulkan GPU.

## How work flows

- Work lands as **rungs** with receipts (`.factory/receipts/` on the flashx
  lane; `data/z5_adapter/*_receipt.json` here). A rung without a receipt did
  not happen.
- Fresh subagents/builders take one rung each; every foreign claim is
  re-verified against live state and re-executed tests before landing.
- Commits are internal and cheap; **push/publish is the external line** and
  belongs to the operator (tdw419).

## Good first tasks (pick one, in this order)

1. **Auditor pass** — re-execute the receipts in `docs/` and
   `data/z5_adapter/`; confirm each number reproduces. (Best introduction
   to the culture; zero write risk.)
2. **Z7 hybrid mount** — next unblocked Z-ladder rung; mounts the Z5 atlas
   behind the semantic Front Door alongside Domain B exact arithmetic.
3. **FlashX Arc 7 rungs (R047–R049)** — ASCII authoring bridge; charter and
   coupling laws in `../flashx/docs/CHARTER.md` (R047→R048 signature lock;
   R049 independent).

## Who decides what

- **Operator (tdw419):** external actions (push, publish, invites, messages
  to third parties), root/system changes, protected-data decisions.
- **Lane owners:** Z4 is the operator's personal lane; do not cross it.
- **Everything else:** decide and act, receipt it, report after.
