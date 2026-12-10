# RECEIPT — r9: Audited Distillation Dataset Exporter (SFT + DPO Splits)

## What PASS proves

The 8 new gates in `tests/test_export_corpus.py` went RED (collection
failure: `No module named 'harness_first.pipeline.export_corpus'`)
before implementation and GREEN after: SFT export extracts
`(prompt, completion, applied, generator, scope)` rows and resolves
`{"event": "applied", "ref": ...}` markers onto the referenced
proposals (non-applied stays `false`); identical `(prompt, completion)`
pairs deduplicate 3->2 with the applied flag OR-propagated from the
duplicate; DPO pairing joins accepted + rejected attempts sharing the
same receipt across 3 distinct tasks into
`(prompt, chosen, rejected, failed_gate)` triples (3 distinct
failed_gate values, chosen != rejected per triple) while an unpaired
accepted-only task and a rejected-only task are omitted cleanly; the
redaction audit scrubs a planted home path, Bearer token, URL
credential and `sk-` API-key prefix out of every exported field
(`[REDACTED]` present, secrets absent from sft/dpo/summary bytes) and
counts scrubbed fields (`scrubbed_count >= 2` for one dirty record's
prompt AND completion); all three outputs are created `chmod 0600`
(stat-verified per file); 1 good + 1 bad-JSON + 2 blank accepted lines
plus 1 bad rejected line export the good record and report
`parse_warnings >= 4` instead of crashing; `--applied-only` reduces a
2-proposal corpus to the 1 applied row; CLI smoke runs `main([...])`
in-process (rc 0, summary.json counts correct). An additional live
smoke of the installed console script on a synthetic 1-task corpus
(accepted + applied event + rejected sharing the receipt) produced
`sft_records=1`, `dpo_pairs=1`, `scrubbed_count=0`, all outputs mode
600, and the expected DPO triple
`{"prompt": "fix the widget", "chosen": "--- a\n+++ b", "rejected":
"--- a\n+++ broken", "failed_gate": "green"}`. Full suite:
374 passed (366 pre-existing + 8 new).

## Commands and outputs (paired in the same fence)

```bash
cd /home/jericho/projects/zion/projects/harness_first_software
uv run pytest tests/test_export_corpus.py -q
```

```text
........                                                                 [100%]
8 passed in 0.05s
```

```bash
cd /home/jericho/projects/zion/projects/harness_first_software
uv run pytest -q
```

```text
........................................................................ [ 96%]
..............                                                           [100%]
374 passed in 26.47s
```

```bash
cd /home/jericho/projects/zion/projects/harness_first_software
uv run harness-first-export \
  --accepted "$TMPDIR/r9smoke/corpus.jsonl" \
  --rejected "$TMPDIR/r9smoke/rejected.jsonl" \
  --out-dir "$TMPDIR/r9smoke/out"
stat -c '%a %n' "$TMPDIR/r9smoke/out"/*
cat "$TMPDIR/r9smoke/out/dpo.jsonl"
```

```text
{
  "sft_records": 1,
  "dedup_removed": 0,
  "applied_records": 1,
  "dpo_pairs": 1,
  "dpo_unpaired": 0,
  "scrubbed_count": 0,
  "parse_warnings": 0,
  "applied_only": false
}
600 /home/jericho/.hermes/cache/scratch/r9smoke/out/dpo.jsonl
600 /home/jericho/.hermes/cache/scratch/r9smoke/out/sft.jsonl
600 /home/jericho/.hermes/cache/scratch/r9smoke/out/summary.json
{"prompt": "fix the widget", "chosen": "--- a\n+++ b", "rejected": "--- a\n+++ broken", "failed_gate": "green"}
```

(The smoke corpus lived under the session scratch dir and was deleted
after the run; the fence above generalizes the paths via TMPDIR.)

## What this does NOT prove (proof-limiting section — required)

- Produces clean SFT/DPO JSONL splits for downstream trainers; does not
  invoke model fine-tuning or evaluate fine-tuned weights.
- The synthetic corpus used in gates and smoke is hand-built; parity
  with records produced by long-running live GUI sessions (e.g.
  multi-MB prompts, exotic receipt shapes, unicode edge cases) is
  unmeasured.
- DPO pairing keys on exact receipt equality (canonical JSON) —
  near-duplicate receipts for the same logical task do NOT pair.
- scrubbed_count counts fields whose text changed under scrub_text;
  it does not certify that the redactor catches every secret class
  (that is receipt.py's coverage, tested there, not here).
- No benchmark of export throughput on a very large corpus (the
  parser is single-pass, unmeasured beyond toy sizes).
