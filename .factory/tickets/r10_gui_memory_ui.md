# TICKET — r10: Rule Memory UI in Diagnose Tab (Prior-Failures Panel + Record Discard)

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Wire `r6` (`src/harness_first/pipeline/memory.py` + `controller.record_discard`) into live GUI controls on the Diagnose tab so operators can see matching prior failures before/during diagnosis and record structured human discard lessons.
- **What the silicon measured:** `r6` (`1ec0ed0`) landed `RuleMemoryStore` (`record`, `search`, `enabled`, `db_path`) and `controller.record_discard()`, and `main` is at `fcf506d` (`374 passed`). Currently `gui/app.py` does not surface matching prior lessons or call `record_discard()` when the human clicks **Discard**.
- **Divergence check:**
  - [x] ALIGNED — thin Tkinter surface directly wired to existing `RuleMemoryStore` and `controller.record_discard()`.

## Charter
`README.md` (Rule Memory & GUI Console) and `src/harness_first/gui/app.py`, `src/harness_first/gui/controller.py`, `src/harness_first/pipeline/memory.py`.

## Goal
Expose `RuleMemoryStore` in the Diagnose tab with a prior-failures preview panel, a **Check memory** refresh button, a discard-reason field wired into **Discard** → `controller.record_discard()`, and a non-blocking memory status badge.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `_build_diagnose_tab`, `_on_discard`, and `_handle_done` in `src/harness_first/gui/app.py`, plus `RuleMemoryStore` in `src/harness_first/pipeline/memory.py` and `controller.record_discard` in `src/harness_first/gui/controller.py`.
- **stage-1 RED:** Add `tests/test_gui_memory_ui.py` (using the session-scoped Tk root + `tmp_path` `HFS_MEMORY_PATH` + `HFS_MEMORY=1`) asserting:
  1. Two-state prior-failures panel: with an empty memory DB, clicking **Check memory** shows `"no matching prior failures"`; after seeding ≥3 distinct lessons in `RuleMemoryStore`, entering a symptom and clicking **Check memory** populates the prior-failures preview with the matching lesson (and shows distinct top hits for ≥3 distinct symptoms — distinct-input gate).
  2. Discard recording: when a verified `DiffCard` is loaded and the operator enters a discard reason (e.g. `"wrong abstraction layer"`) and clicks **Discard**, `RuleMemoryStore.search("wrong abstraction layer")` returns the recorded discard lesson with `source == "discard"` (and the card is still discarded with nothing landed).
  3. Opt-out resilience: when `HFS_MEMORY=0`, the GUI displays `"memory: off"` and **Check memory** / **Discard** succeed cleanly without creating a DB file.
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Add a compact `prior failures (FTS5 memory)` section in `_build_diagnose_tab` (`gui/app.py`): status label (`memory: on (N lessons)` or `memory: off`), **Check memory** button, read-only preview box showing matching lessons (redacted via `scrub_text`), and an optional `discard reason:` entry alongside the **Discard** button.
  2. Wire `_on_discard()` so if a discard reason is entered (or a default note when discarding a verified card), it calls `controller.record_discard(...)` (best-effort, errors swallowed — never breaks Discard).
  3. Refresh the prior-failures preview automatically after `_on_diagnose` finishes (if memory is enabled).
  4. Update `README.md` briefly to note the Diagnose tab's rule-memory panel and discard recording.
  5. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r10_gui_memory_ui.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (`tkinter`, `sqlite3`).
- Never block the Tk mainloop; never leak widgets/timers on `close()`.
- Public repo hygiene: NEVER write absolute `/home/<user>/...` paths in code, tests, or receipt fences — run receipt commands directly from the repo root (`uv run pytest ...`).

## Measured state (do not re-derive)
- Baseline HEAD: `fcf506d` (`374 passed`). `RuleMemoryStore` (`memory.py`) and `controller.record_discard` (`controller.py:251`) are already tested and live.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r10: Rule Memory UI in Diagnose Tab

## What PASS proves
<one paragraph with measured counts: two-state empty->populated preview across >=3 distinct symptoms, Discard->record_discard round-trip, HFS_MEMORY=0 opt-out, full pytest suite count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_gui_memory_ui.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Verifies Tkinter widget state and SQLite FTS5 round-trip on the session Tk root; does not capture X11 pixel screenshots of the rendered layout.
```
