# TICKET — r9: Audited Distillation Dataset Exporter (SFT + DPO Splits)

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Phase 5 preparation of the Two-Tier Harness architecture — turn the append-only `corpus.jsonl` (gate-passed + `applied` events) and `rejected.jsonl` (gate-failed trajectories) into audited, deduplicated SFT and DPO JSONL training datasets ready for local-model fine-tuning.
- **What the silicon measured:** `src/harness_first/pipeline/corpus.py` already persists accepted records, `applied` events, and rejected records (`with proof_summary`), chmod `0600`. There is currently no exporter to join `applied` markers, pair accepted vs rejected attempts into DPO triples, deduplicate, or audit for secret leakage before training export.
- **Divergence check:**
  - [x] ALIGNED — pure-stdlib module + CLI entrypoint (`harness-first-export`) operating directly on the existing `corpus.py` JSONL format.

## Charter
`README.md` (Training Corpus & Distillation) and `src/harness_first/pipeline/export_corpus.py`, `pyproject.toml`.

## Goal
Build a stdlib-only corpus exporter (`src/harness_first/pipeline/export_corpus.py` + `harness-first-export` CLI) that produces deduplicated, secret-audited SFT (`sft.jsonl`) and DPO preference-pair (`dpo.jsonl`) splits plus summary metrics from `corpus.jsonl` and `rejected.jsonl`.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `src/harness_first/pipeline/corpus.py`, `tests/test_corpus.py`, and `pyproject.toml` console scripts.
- **stage-1 RED:** Add `tests/test_export_corpus.py` asserting:
  1. SFT export extracts `(prompt, completion, applied, generator, scope)` records from `corpus.jsonl`, resolves `{"event": "applied", "ref": ...}` markers onto the referenced proposals, and deduplicates identical `(prompt, completion)` pairs.
  2. DPO pairing joins accepted + rejected records sharing the same `receipt` (across ≥3 distinct tasks) into `(prompt, chosen, rejected, failed_gate)` triples — omitting unpaired tasks cleanly.
  3. Final redaction audit scrubs home paths, Bearer tokens, URL credentials, and API key prefixes (via `receipt.scrub_text()`) across every exported field and records `scrubbed_count` in the export summary; output files are created `chmod 0600`.
  4. Resilient parsing skips malformed/blank JSONL lines with a warning count rather than crashing; optional `--applied-only` flag filters SFT export strictly to human-applied patches.
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Create `src/harness_first/pipeline/export_corpus.py` with `export_dataset(accepted_path, rejected_path, out_dir, *, applied_only=False) -> ExportSummary` and `main(argv)` CLI.
  2. Register `harness-first-export = "harness_first.pipeline.export_corpus:main"` in `pyproject.toml`.
  3. Document `harness-first-export` briefly in `README.md`.
  4. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r9_distillation_exporter.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (`json`, `hashlib`, `argparse`, `os`, `pathlib`).
- Output files (`sft.jsonl`, `dpo.jsonl`, `summary.json`) must be `chmod 0600`.
- Public repo hygiene: zero private user paths or private project names in code, tests, or receipts.

## Measured state (do not re-derive)
- `corpus.py` persists `corpus.jsonl` and `rejected.jsonl`; `receipt.scrub_text()` is exported and tested.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r9: Audited Distillation Dataset Exporter (SFT + DPO Splits)

## What PASS proves
<one paragraph with measured counts: SFT dedup + applied-event join, DPO pairing across >=3 tasks, redaction audit + 0600 perms, malformed-line resilience, CLI smoke check, full pytest count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_export_corpus.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Produces clean SFT/DPO JSONL splits for downstream trainers; does not invoke model fine-tuning or evaluate fine-tuned weights.
```
