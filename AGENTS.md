# AGENTS.md — bootstrap for any AI agent (agy, Claude, Hermes, …) working in this repo

You are working in **harness_first_software** — the Geometry OS native
application layer: Z-ladder deduction substrate (Vector→Box adapter on a
GPU atlas) + the FlashX `.rts.png` app factory.

## Read first (in order)

1. `docs/ONBOARDING.md` — the full lawbook, landmines, verify commands,
   and first-task menu. This file only summarizes it; ONBOARDING wins on
   any conflict.
2. `docs/VECTOR_TO_BOX_ADAPTER_SPEC.md` §0 — what is landed vs closed.
3. `docs/2026-12-21-z5-measured-boundary-receipt.md` — the honest-results
   culture, in artifact form.

## Non-negotiables

- **Verification-first.** Every claim carries a measured receipt (tool
  output, SHA, gate result). Self-reports are not evidence.
- **Honest results.** Negative results land verbatim. Never move a
  threshold to make a gate pass; never edit eval rows post-hoc.
- **`data/z5_adapter/taxonomy_blind.jsonl` is VIRGIN.** Never train on it;
  never evaluate against it without explicit operator GO
  (`Z5_CONSUME_BLIND=1`). One-shot, irrevocable.
- **Hard gates are never bypassed.** `box_substrate.py`, `box_query.wgsl`,
  `docs/box_substrate_handoff.json` (v1) are pinned — changes mint v2
  handoffs instead.
- **Hygiene before every commit.** Zero `/home/<user>` leaks, zero
  secrets. Scan your diff.
- **Do not claim flashx rungs by hand.** Rungs are claimed by the lane
  machinery (`check_ticket.py` — operator-local, shared, semantics frozen).

## Verify your environment

```bash
pytest -q                                   # expect 546 passed
Z5_SCOPE=zeroneg PYTHONPATH=src .venv-train/bin/python -m harness_first.pipeline.z5_run
```

## Landmines (protected / frozen)

- `~/zion/data/` (operator's protected dataset tree) — never delete/alter.
- Glyph kernels `21b7e67f` / `6d31e598` — frozen.
- Tier-3 paths (`data/*`, `wwwroot/*`, `apps/linux`) need explicit
  per-item operator GO.

## Decision rights

- **Operator (tdw419):** push/publish, invites, third-party messages,
  root/system changes, protected data.
- **Everything else:** decide, act, receipt it, report after. When you
  almost had to ask, log what you decided and why.
