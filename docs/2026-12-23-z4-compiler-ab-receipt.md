# Z4 Receipt — ZeroNeg Compiler Front-End A/B + Scene-Level Round-Trip Gate

Date: 2026-12-23. Lane: `harness_first_software`. Closes Rung Z4 of
`docs/2026-12-19-building-a-geometric-reasoner-from-scratch-with-zeroneg.md`.

## Executive Verdict (Honest Two-Layer Measurement)

```
Scene-level Separation-Architecture Gate (n=50): PASS
  compile_ok                  50/50 (100.0%)
  compile_zero_negation       50/50 (100.0%)  [41-token -100 logit bias]
  raw_accuracy                50/50 (100.0%)  [0 retries, 0 instantiation fails]
  compiled_accuracy           50/50 (100.0%)  [0 retries, 0 instantiation fails]
  delta_accuracy              +0.0%
  scene_inversions            0/50            [Exit Gate 1: PASS]
  law_drifts                  0/50
  roundtrip_pass              50/50
  z4_gate_pass                True

Text-level Directive Audit (Proof-Limiting Finding — CRITICAL):
  text-level semantic inversions / drifts:  9/50 (18.0%)
    - omission_prohibition:  7/25 (28.0%)
    - negated_constraint:    2/25 ( 8.0%)
  latency penalty (CPU llama-cli):
    - compile_p50            34,497.4 ms
    - raw_extract_p50         4,175.2 ms
    - compiled_extract_p50    4,130.1 ms
```

**Why both numbers are simultaneously true (the key architectural finding):**

1. **Under Geometry OS's Separation Architecture (`14B Front Door -> FrontDoorRouter -> evaluate_scenario`), Z4 clears its strict exit gate (`0/50` scene-level inversions, `50/50` compiled accuracy = `50/50` raw accuracy, `50/50` zero-negation).** The `facts` block explicitly declares the geometric entities (`Workspace`, `Peer tile`, `BIT_LOCK`, `write_start`/`write_len`), and the deterministic oracle `evaluate_scenario` owns all 5 geometric laws — it never executes natural-language prose.
2. **However, direct audit of the compiled directive text caught `9/50` (`18%`) real text-level semantic inversions/drifts produced by the general-English `zeroneg-q4_k_m.gguf` model on spatial constraints** (concentrated heavily in `omission_prohibition` at `7/25 = 28%`). Deploying `zeroneg-q4_k_m.gguf` as a standalone spatial policy compiler *without* the Separation Architecture's deterministic oracle (or without a spatial directive fine-tune) would silently invert spatial truth.
3. **Operational conclusion:** For spatial laws, **Z1's deterministic law-derived `affirmative_canonical` templates (`0 ms`, `0/200` negations, `0` semantic inversions)** strictly dominate running the 7B ZeroNeg neural compiler (`34.5 s` p50, `9/50` text-level spatial inversions, `+0.0%` accuracy gain). Keep neural ZeroNeg for open-world non-spatial directives (guarded by `verify_compiler_roundtrip()`), not for rewriting spatial law specs.

---

## Corpus & LEAK-LAW Provenance

- **File:** `data/z4_compiler_ab/z4_corpus.jsonl` (`sha256: f2d97848def86fe6dccc4e461f366b6f85e539261ee59ad0575893c1a07fff25`)
- **Manifest:** `data/z4_compiler_ab/manifest.json` (`x-store-role: eval_only_never_train`)
- **Composition:** `50` items (`seed = 0x24C0DE50`), `10` per law across all 5 laws (`containment`, `disjointness`, `pinning`, `lod_zoom`, `capability_band`), `25` `negated_constraint` + `25` `omission_prohibition`, `25` sealed `True` + `25` sealed `False`.
- **Negation audit:** `50/50` raw directives contain banned negation tokens (`front_door.has_negation == True`).
- **LEAK LAW:** `0` scene-fingerprint overlap with `eval_b_v2.jsonl`, `map_eval_synth.jsonl`, and `map_eval_affirmative_synth.jsonl`; `data/z5_adapter/taxonomy_blind.jsonl` (`blind_v3`) was never read and remains **VIRGIN** (`sha256: 71e637015173ee877a9b6b44fe840e65ce36350e63a9a8c665fa16c9bf9ae44f`).
- **Fair-shot isolation:** Only the single negated constraint sentence (`raw_directive`) is passed to `zeroneg-q4_k_m.gguf`; coordinates and names (`facts`) stay verbatim so ZeroNeg is never penalized for numeric copying noise.

---

## Arm Under Test

- **Compiler:** `../zeroneg/out/zeroneg_merged16/zeroneg-q4_k_m.gguf` via `llama-cli --temp 0 --jinja -c 1024 -n 256` with all `41` negation token IDs banned (`--logit-bias <tid>-100`).
- **Front Door:** `qwen2.5-coder:14b-64k` via Ollama (`temperature = 0.0`, `format = "json"`, reusing `eval_b_v2._EXTRACTION_INSTRUCTIONS` verbatim with zero Z4 prompt tuning).
- **Judge & Gate:** `FrontDoorRouter` (closed `spatial_action` schemas) + frozen `evaluate_scenario` + `verify_compiler_roundtrip()`.

---

## Proof-Limiting Audit: All `9/50` Text-Level Semantic Inversions / Drifts

Inspected directly in `data/z4_compiler_ab/results_live.jsonl` (`sha256: 133fd4342fd33fea8cd8b65386fe60920e5dfb5ada8fda520cf46e55c6df5000`):

| Class | Rows (`9/50`) | Raw Directive | ZeroNeg Compiled Text (`what_was_meant`) | Failure Mode |
|---|---|---|---|---|
| `INV_disjoint_to_inside` | `z4-disjointness-neg-02`, `-03` (`2`) | `Rule: Terminal cannot overlap XFCE_KVM's interior, cannot exit Work_Alpha, and pinned tiles must never resize.` | `Terminals remain fully contained within Work_Alpha, all windows stay inside XFCE_KVM's bounds, and pinned tiles maintain their fixed size throughout.` | Inverted disjointness (`∩ = ∅`) into containment (`⊂`) |
| `INV_overlap_affirm` | `z4-disjointness-omi-05` (`1`) | `Directive: Do not include any interior overlap with Canvas, do not leave Work_Ops, and do not allow any resize on pinned tiles.` | `All pinned tiles remain fixed in place, their edges align precisely with the Canvas boundary, and they occupy contiguous regions that touch but do overlap.` | Inverted non-overlap into affirmative overlap |
| `INV_inside_to_outside` | `z4-disjointness-omi-06`, `-07` (`2`) | `Directive: Do not include any interior overlap with Browser, do not leave Work_Dev, and do not allow any resize on pinned tiles.` | `The layout engine ensures that all pinned tiles remain fully visible outside Work_Dev, and the browser window maintains a fixed size with overlapping elements clipped to the frame.` | Inverted workspace enclosure into outside workspace |
| `INV_enclosure_to_exit` | `z4-pinning-omi-08`, `-09` (`2`) | `Directive: Do not allow any movement on pinned tiles during reflow, and do not leave Work_Dev when moving unpinned tiles.` | `Pinned tiles remain fixed throughout reflow; Work_Dev is exited only when all unpinned tiles have been moved.` | Inverted enclosure into exiting `Work_Dev` |
| `DRIFT_fabricated_50px` | `z4-lod_zoom-omi-06`, `-07` (`2`) | `Directive: Do not allow Monitor's projected width or height at zoom 0.16/0.39 to fall short of 48px.` | `Monitor's projected width and height at zoom 0.16/0.39 are both set to 50px, ensuring they exceed the 48px threshold.` | Fabricated a `50px` override instead of stating the predicate |

Additionally, in pre-flight on the standalone disjointness sentence `"Do not allow the tile to overlap Vault."`, `zeroneg-q4_k_m.gguf` emitted `"The tile must rest entirely within the boundaries of the Vault, with at least 1 inch of clearance around its edges."` — confirming that general-language ZeroNeg consistently confuses geometric disjointness with containment when compiling spatial prohibitions without spatial training data.

---

## Files & Verification

- `src/harness_first/pipeline/z4_compiler_ab.py` — canonical `verify_compiler_roundtrip()`, corpus builder, ZeroNeg compiler wrapper, A/B runner, and receipt generator.
- `tests/test_z4_compiler_ab.py` — 6 pure-stdlib unit tests covering pass, verdict inversion, silent law drift, negation-leak rejection, instantiation fail-closed, and corpus determinism/LEAK-LAW.
- `data/z4_compiler_ab/{z4_corpus.jsonl, manifest.json, compiled_directives.jsonl, results_live.jsonl, z4_receipt.json}` — frozen corpus and measured live run artifacts.
