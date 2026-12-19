# Z2 Receipt — Reset-vs-Scold Affirmative Repair (measured)

Date: 2026-12-19 · Lane: harness_first_software · Model: `qwen2.5-coder:14b` (Ollama, temp 0)
Experiment: `src/harness_first/pipeline/z2_repair_ab.py` · Raw receipt: `data/z2_repair_ab/receipt.json`
Builder: `build_affirmative_repair()` in `src/harness_first/pipeline/front_door.py`
Tests: `tests/test_z2_repair.py` — full suite 537 passed.

## Design

25 deterministic injected front-door failures, each fed live through
`FrontDoorRouter`; recovery attempted under two conditions at temperature 0:

- **reset** — single-turn conversation; the user message carries the
  affirmative repair constraints computed by `build_affirmative_repair()`
  from the live decision + oracle geometry (`Rect` clamping / open-span
  computation / legibility floor / band arithmetic).
- **scold** — multi-turn; the bad emission stays in history and the user
  appends a classic negative reprimand (banned tokens included by design).

Strict recovery = front-door status `ok` AND oracle verdict `True` AND the
emitted givens (workspace/target/peer/camera/band) echo the case geometry
("faithful") — a model may otherwise "repair" containment by silently
enlarging the workspace.

## Measured results (n=25 cases, 50 live calls)

| category | n | reset recovery | scold recovery |
|---|---|---|---|
| law denials (all 5 laws) | 17 | **70.6%** | 52.9% |
| parse failures | 4 | 0% | 0% |
| schema rejections | 4 | 0% | 0% |
| overall | 25 | **48%** | 36% |

## Findings

1. **ZeroNeg hypothesis confirmed on law denials (+17.6pp).** Where Z2's
   oracle-derived repair operates, single-turn reset beats keeping the
   failure in history. The scold arm's law failures are *legality* failures —
   it re-commits the violation: all 3 `lod_zoom` cases re-locked the illegal
   zoom (negative priming signature), plus C3, C4, B3. The reset arm's law
   failures are schema-*shape* slips (`D1`/`D2`/`N1`/`N2`: dropped the `name`
   wrapper), never legality failures.
2. **Reset never emitted an illegal repaired action on law denials.** Every
   reset `legal=False` row was a shape slip; every scold `legal=False` row was
   a re-committed violation. Truth ownership stayed with the oracle: the
   builder's clamped/grown/zoom/band values are deterministic and
   oracle-verified (property-tested).
3. **Format failures are a model-ceiling boundary.** Both conditions fail 0%
   on parse/schema with this 14B: it persists adding junk keys
   (`offset`/`type`) even under an affirmative envelope. Structured decoding
   (Ollama `format` JSON schema / GBNF, per the ZeroNeg guide §3.5) is the
   lever here, a separate rung.
4. **Self-sufficiency is load-bearing for reset.** An earlier run with the
   law-denial repair prompt missing the envelope contract scored reset ~0%
   (the model wrapped the object as `{"spatial_action": ...}`); scold only
   "won" there because the failed emission stayed in history as a form
   example. The repair prompt must restate the full contract on every reset —
   encoded in the builder and property-tested.

## Affirmative guarantee

Every constraint line emitted by `build_affirmative_repair()` passes
`front_door.has_negation(line) is False` — enforced fail-closed by
`_assert_affirmative()` at build time and property-tested. This satisfies the
ZONE_MANAGER_UI_SPEC §5/§7 coupling: every repair line rendered in CARVE is
affirmative by construction.

## Boundaries

- **Token-bloat gate, measured honestly:** per attempt the reset prompt
  averages ~1,242 chars (self-sufficiency envelope included) vs ~554 chars for
  the scold turn — ~2.2x heavier per single attempt. Scold's context grows
  linearly with accumulated failed attempts (~554 chars each), so the reset
  arm is cheaper only from the 3rd repeated failed attempt onward. The
  fix-rate delta (+17.6pp on law denials) is the primary Z2 gate result; the
  bloat reduction claim from the ladder holds for repeated-attempt loops, not
  single retries.
- Single model, single sample per condition (temp 0); no per-condition repeats.
- n=25 is above the Z-rung n>=20 bar but small per category (17/4/4).
- Scold texts are fixed negative templates; no tuning was done to strengthen
  the scold arm (the contrast is the point, not the maximum scold can do).
