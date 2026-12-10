# TICKET — r12: Distillation Corpus Exporter UI (Background Export + 0600 Output Picker)

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Wire `r9` (`src/harness_first/pipeline/export_corpus.py`) into the GUI so operators can export audited, deduplicated SFT (`sft.jsonl`) and DPO (`dpo.jsonl`) distillation datasets with one click, choosing an output directory and `--applied-only` filter without touching the terminal.
- **What the silicon measured:** `r9` (`652d5f9`) landed `export_dataset(accepted_path, rejected_path, out_dir, applied_only=...) -> ExportSummary` and `harness-first-export` CLI (`374 passed`). Currently there is no GUI button or readout for corpus export.
- **Divergence check:**
  - [x] ALIGNED — thin background-thread UI surface calling the already-tested `export_dataset()` engine with zero new dependencies.

## Charter
`README.md` (Training Corpus & Distillation Export) and `src/harness_first/gui/app.py`, `src/harness_first/pipeline/export_corpus.py`.

## Goal
Add a **Training Corpus Export** section in the GUI (output directory entry + Browse button, `applied only` checkbox, **Export SFT/DPO** button running on a background worker thread, and inline summary readout showing `sft_records`, `dpo_pairs`, `scrubbed_count`, `parse_warnings`, and `chmod 0600` output paths).

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `src/harness_first/pipeline/export_corpus.py`, `src/harness_first/pipeline/corpus.py`, and `_run_worker` / `_drain_events` in `src/harness_first/gui/app.py`.
- **stage-1 RED:** Add `tests/test_gui_export_ui.py` (using the session-scoped Tk root + `tmp_path` corpus files via `HFS_CORPUS_PATH`) asserting:
  1. Two-state export flow: with a seeded accepted + rejected corpus (`corpus.jsonl` + `rejected.jsonl` including an `applied` event and a planted secret), setting `out_dir` to `tmp_path / "export"` and triggering the GUI export produces `sft.jsonl`, `dpo.jsonl`, and `summary.json` (all `chmod 0600`), scrubs the planted secret, and updates the GUI summary/status label with the exact counts (`sft_records`, `dpo_pairs`, `scrubbed_count`).
  2. `applied_only` toggle filters the SFT export strictly to human-applied records (distinct output count vs `applied_only=False`).
  3. Empty/missing output directory validation surfaces an inline error in the status line without spawning a traceback dialog or crashing the Tk mainloop.
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Add a compact **Training Corpus Export** `LabelFrame` in `gui/app.py` (e.g. on the Connection or Projects tab, keeping existing 4-tab count intact) showing current corpus path (`corpus_paths()`), `out_dir` entry + Browse button, `applied only` checkbutton, **Export SFT/DPO** button, and summary readout label.
  2. Run `export_dataset(...)` on `_run_worker(...)` (background thread — never the Tk mainloop!), posting an `("exported", summary)` or `("crash", msg)` event back to `_drain_events()`.
  3. Update `README.md` briefly to mention the GUI corpus export control.
  4. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r12_gui_export_ui.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (`tkinter`, `threading`, `queue`).
- Background worker only (never block Tk mainloop); preserve all `0600` permissions and redaction guarantees from `export_corpus.py`.
- Public repo hygiene: NEVER write absolute `/home/<user>/...` paths in code, tests, or receipt fences — run receipt commands directly from the repo root.

## Measured state (do not re-derive)
- `r9` (`652d5f9`) landed `export_corpus.py` (`export_dataset` -> `ExportSummary`) and `corpus.py` exports `corpus_paths()`.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r12: Distillation Corpus Exporter UI

## What PASS proves
<one paragraph with measured counts: background-thread GUI export creating 0600 sft/dpo/summary files, applied_only toggle filtering, redaction scrub verified, empty-dir inline error, full pytest suite count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_gui_export_ui.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Verifies Tkinter UI wiring and background-thread export on synthetic corpora; does not execute downstream model fine-tuning.
```
