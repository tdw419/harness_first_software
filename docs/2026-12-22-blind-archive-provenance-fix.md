# 2026-12-22 — Blind-archive provenance incident: detected, root-caused, restored

## Symptom

During Z7 mount work, `git status` showed `M data/z5_adapter/blind_eval_v1_consumed.json`.
Any post-hoc change to a consumed-eval archive is a LEAK-LAW red flag.

## Measured findings

- Working-tree `blind_eval_v1_consumed.json` (mtime 2026-12-22 08:15) held:
  `n_inclusion 17, n_antonym 3, inclusion_correct 14, antonym_correct 2` (20 rows, 16/20 = 0.8).
- Committed version (`4396847`) holds the true v1 result:
  `n_inclusion 12, n_antonym 3, inclusion_correct 10, antonym_correct 2` (15 rows, 12/15 = 0.8).
- Working-tree content was **byte-identical** to `blind_eval_v2_consumed.json` (mtime
  2026-12-20 23:06): the v2 result was copied over the v1 archive path. No new blind
  evaluation occurred — `z5_run.py` only READS both archives (`z5_run.py:381-382`);
  nothing in the pipeline writes them.
- The corruption existed only in the working tree (never committed, never pushed).

## Blind-lineage state after fix (verified)

| artifact | status |
| --- | --- |
| `taxonomy_blind.jsonl` | blind_v3, 20 rows (reptile/watercraft/vegetable/footwear), minted at `c138415`, sha `71e63701…`, **never evaluated — VIRGIN** |
| `blind_eval_v1_consumed.json` | RESTORED, sha `ef94d777…` == `4396847` blob (v1: 12/15 taxonomy, ZN 1.0 n=13) |
| `blind_eval_v2_consumed.json` | untouched (v2: 16/20 taxonomy, ZN 1.0 n=13) |
| `blind_eval.json` | live v2-era eval output, mtime 2026-12-20, untouched (untracked local artifact) |

## Fix

`git checkout -- data/z5_adapter/blind_eval_v1_consumed.json` (restore receipted v1
content from `4396847`). No commit required: the corruption was never staged.

## Lesson

Two consumed-eval archives + one live eval path share one directory with
similar names; the v2 retirement step copied results onto the wrong path.
Rule: archive copies of eval results must be written under a NEW name derived
from the source version (never a sibling's name), and any `M` on a
`*_consumed.json` file is treated as an incident, not noise.
