# RECEIPT — r12: Distillation Corpus Exporter UI

## What PASS proves

The GUI's Projects tab now carries a **training corpus export** panel
(corpus path readout, output-dir entry + Browse, `applied only`
checkbutton, Export SFT/DPO button, inline summary readout). Three RED-first
gates driven through the real GUI controls (var set + `button.invoke()`, the
operator click path) prove: (1) a background-worker export over a seeded
corpus (`HFS_CORPUS_PATH` accepted + rejected files, one `applied` event, one
planted `Bearer` secret) writes `sft.jsonl` / `dpo.jsonl` / `summary.json`,
all measured `chmod 0600`, scrubs the planted secret to `Bearer [REDACTED]`,
pairs the accepted/rejected attempt into 1 DPO triple with `failed_gate`
preserved, and updates both the inline readout and the status line with the
exact on-disk counts (`sft_records=3`, `dpo_pairs=1`, `scrubbed_count=1`,
`parse_warnings=0`) — two-state: files asserted absent before the button
fires; (2) the `applied only` toggle yields a strictly human-applied SFT
subset (1 row vs 3, distinct output count vs `applied_only=False`); (3) an
empty/whitespace output directory surfaces an inline status error without
spawning a worker thread, raising, or harming the Tk mainloop. Full suite:
388 passed (385 prior + 3 new), zero new dependencies (`tkinter`,
`threading`, `queue` only).

## Commands and outputs (paired in the same fence)

```bash
uv run pytest tests/test_gui_export_ui.py -q
3 passed in 0.12s
```

```bash
uv run pytest -q
388 passed in 27.03s
```

RED evidence (before implementation, commit `920edb6`):

```bash
uv run pytest tests/test_gui_export_ui.py -q
FAILED tests/test_gui_export_ui.py::test_gui_export_writes_0600_splits_and_updates_readout
FAILED tests/test_gui_export_ui.py::test_applied_only_filters_sft_to_human_applied
FAILED tests/test_gui_export_ui.py::test_empty_out_dir_surfaces_inline_error_without_worker
3 failed in 0.05s
```

## What this does NOT prove (proof-limiting section — required)

- Verifies Tkinter UI wiring and background-thread export on synthetic
  corpora; does not execute downstream model fine-tuning.
- Does not prove the Browse file-dialog returns a usable path (the native
  dialog is not scriptable headless); the entry accepts any typed path,
  which is the tested path.
- Does not exercise an export whose worker raises `OSError` mid-write (the
  `crash` event path) — `export_dataset` failure handling was proven at r9,
  not re-proven through the GUI here.
- Concurrency: the one-worker-at-a-time guard is inherited from
  `_run_worker` and not re-proven for the export button specifically.
