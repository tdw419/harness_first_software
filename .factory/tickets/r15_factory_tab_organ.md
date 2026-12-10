# TICKET — r15: Factory Tab Organ (.factory/ Inspector, Human Promotion Authority & Optional Tick Runner)

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Mount a second real Tab Organ (`mount_tab("factory", "Factory")`) providing a read-only `.factory/` lane inspector for the active project plus explicit human-gated promotion authority (`DRAFT ↔ OPEN`, register staged escalations from `r7`, and optional configured tick runner) — supplying the exact human promotion gate prerequisite before any future supply synthesizer is ever un-held.
- **What the silicon measured:** `r3` landed `mount_tab(key, title)` / `unmount_tab(key)` / `mounted_after(key, ms, fn)` (`app.py:1456`), `r7` landed `stage_ticket()` writing escalation Markdown files into `<repo>/.factory/tickets/`, and `r14` landed the non-blocking `fcntl.flock` `.factory/tick.lock` Apply guard (`pipeline.py:143`). Baseline HEAD is `1097aac` (`415 passed`).
- **Divergence check:**
  - [x] ALIGNED — pure stdlib (`json`, `fcntl`, `shlex`, `subprocess`, `tempfile`, `tkinter`), zero `software_factory` import, zero private paths, matching the `gui/rag.py` boundary.

## Charter
`README.md` (Factory Tab Organ & Promotion Authority) and `src/harness_first/gui/factory_tab.py`, `src/harness_first/gui/app.py`, `tests/test_factory_tab.py`.

## Goal
Build a stdlib-only Factory Tab Organ (`src/harness_first/gui/factory_tab.py` mounted via `mount_tab("factory", "Factory")`) that inspects `<repo>/.factory/` read-only, displays live `tick.lock` status, and provides three explicit human-gated actions — **Register escalation** (into `DRAFT`), **Promote / Demote** (`DRAFT ↔ OPEN`), and **Run tick / Dry-run** (from `chmod 0600` `~/.config/harness_first/factory.json`) — all strictly refused whenever `.factory/tick.lock` is held.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `mount_tab` / `_build_rag_tab` in `src/harness_first/gui/app.py`, `src/harness_first/gui/rag.py` (config store + `TemporaryFile` subprocess pattern), `PatchPipeline._check_tick_lock` in `src/harness_first/pipeline/pipeline.py`, and existing `notebook.tabs()` assertions in `tests/test_gui_app.py`, `tests/test_tab_mount.py`, and `tests/test_declarative_ui.py`.
- **stage-1 RED:** Add `tests/test_factory_tab.py` asserting:
  1. Config store (`FactoryConfigStore`, `HFS_FACTORY_PATH` env override, default `~/.config/harness_first/factory.json`): round-trips `tick_cmd` (`chmod 0600`), never echoes or stores secret/key fields, handles missing/corrupt JSON cleanly.
  2. Read-only `.factory/` inspection: against a mocked `.factory/` fixture (`queue_state.json`, `state.json`, `tickets/`, `receipts/`, `asks/`, `decision_log.jsonl`), `inspect_lane(repo)` returns rungs, tick stats, pending asks, unstaged `esc_*.md` escalation tickets, and `lock_held` boolean — without mutating any file on disk (verified by mtime/bytes invariance).
  3. Full promotion state-machine round-trip (mocked `.factory/` fixture): an unstaged escalation file `tickets/esc_001_demo.md` (as emitted by `r7`'s `stage_ticket()`) → `register_escalation()` adds it to `queue_state.json` as `DRAFT` (never `OPEN` automatically!) → `set_rung_status(..., "OPEN")` promotes it to `OPEN` → `set_rung_status(..., "DRAFT")` demotes it back to `DRAFT`, and atomic JSON write preserves all existing rungs/rules untouched.
  4. Strict `tick.lock` guard across ALL human-gated actions (two-state gate): while another descriptor holds `fcntl.LOCK_EX` on `<repo>/.factory/tick.lock`, **every** action (`register_escalation`, `set_rung_status` promote/demote, `run_tick`, AND the corresponding GUI buttons) refuses with an inline `"tick.lock"` reason, leaves `queue_state.json` byte-identical, and spawns **0** subprocesses; once the lock is released, the same action succeeds cleanly.
  5. Safe tick runner subprocess: `run_tick()` uses `shlex.split` (never `shell=True`), `TemporaryFile` for stdout/stderr (no pipe deadlock), enforces `timeout_s`, supports cooperative `cancel` Event kill, and scrubs home paths/secrets from output; refuses empty `tick_cmd` cleanly.
  6. GUI organ integration: `"factory"` is mounted in `app._mounted_tabs` via `mount_tab("factory", "Factory")`, selecting a rung previews its ticket/receipt, clicking **Promote** updates `queue_state.json` to `OPEN`, clicking **Promote** while `tick.lock` is held no-ops with an inline status message, and `unmount_tab("factory")` destroys its widgets cleanly.
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Create `src/harness_first/gui/factory_tab.py` (stdlib-only, zero `software_factory` imports):
     - `FactoryConfig` + `FactoryConfigStore` (`HFS_FACTORY_PATH`, `~/.config/harness_first/factory.json`, `chmod 0600`).
     - `is_tick_locked(repo: Path) -> bool` (non-blocking `fcntl.flock(LOCK_EX | LOCK_NB)` probe mirroring `pipeline.py:143`).
     - `inspect_lane(repo: Path) -> LaneSnapshot` (pure read-only snapshot of `queue_state.json`, `state.json`, `asks/`, `tickets/`, `receipts/`, unstaged `esc_*.md`, `decision_log.jsonl` tail, `lock_held`).
     - `register_escalation(repo: Path, ticket_rel: str, rung_id: str | None = None)` — refuses if `is_tick_locked(repo)`, confines `ticket_rel` strictly under `.factory/tickets/`, registers rung with `status="DRAFT"` atomically (`tmp + os.replace`).
     - `set_rung_status(repo: Path, rung_id: str, new_status: str)` — only permits `"DRAFT"` ↔ `"OPEN"` transitions (never mutates `IN_PROGRESS` or `LANDED`), refuses if `is_tick_locked(repo)`, writes `queue_state.json` atomically.
     - `run_tick(tick_cmd: str, repo: Path, *, dry_run: bool = False, cancel=None, timeout_s: float = 120.0)` — refuses if `is_tick_locked(repo)`, `shlex.split` (no shell), `TemporaryFile` stdout/stderr, cooperative cancel kill.
  2. Mount `"factory"` in `HarnessGui` (`src/harness_first/gui/app.py`) via `mount_tab("factory", "Factory")` (`_build_factory_tab`), syncing automatically with the active repo (`repo_var`) and showing: lane summary + `tick.lock` indicator, rung list + ticket/receipt preview, unstaged escalations list + **Register as DRAFT**, **Promote (`DRAFT → OPEN`)** / **Demote (`OPEN → DRAFT`)**, and **Tick command** config (`Save`, **Dry-run**, **Run tick** on `_run_worker()`).
  3. Update exact initial tab-count assertions (`4 → 5`) cleanly in `tests/test_gui_app.py`, `tests/test_tab_mount.py`, and `tests/test_declarative_ui.py` (where hardcoded to 4 tabs before `"factory"` was mounted).
  4. Update `README.md` with a concise **Factory tab** section documenting the read-only `.factory/` boundary, human promotion authority, `tick.lock` refusal, and `factory.json` (`0600`).
  5. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r15_factory_tab_organ.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core; NEVER import `software_factory`.
- Strict read-only over `.factory/` except the three explicit human-gated actions (register escalation as `DRAFT`, promote/demote `DRAFT ↔ OPEN`, optional configured tick runner), ALL refused while `.factory/tick.lock` is held.
- Nothing auto-promotes (`DRAFT` stays `DRAFT` until explicitly clicked by the human).
- `factory.json` is `chmod 0600`, no secrets/keys stored or echoed.
- Public repo hygiene: NEVER write absolute `/home/<user>/...` paths in code, tests, tickets, or receipt fences — run receipt commands directly from the repo root (`uv run pytest ...`).

## Measured state (do not re-derive)
- Baseline HEAD: `1097aac` (`415 passed`).
- Existing exact `notebook.tabs()` assertions to check: `tests/test_gui_app.py:169`, `tests/test_tab_mount.py:22,25,30,49`, `tests/test_declarative_ui.py:192`.
- `mount_tab` / `unmount_tab` live in `src/harness_first/gui/app.py`; `_check_tick_lock` lives in `src/harness_first/pipeline/pipeline.py:143`.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r15: Factory Tab Organ (.factory/ Inspector, Human Promotion Authority & Optional Tick Runner)

## What PASS proves
<one paragraph with measured counts: 0600 factory.json store, read-only inspect_lane invariance, escalation register(DRAFT)->promote(OPEN)->demote(DRAFT) round-trip, two-state tick.lock held->refused and released->allowed across all actions + GUI buttons, safe shlex/TemporaryFile tick runner with cancel, organ mount/unmount teardown, full pytest suite count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_factory_tab.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Verifies `.factory/` state machine, `tick.lock` refusal, and Tkinter UI wiring against mocked `.factory/` fixtures and stub tick commands; does not invoke a live LLM builder tick or enable autonomous supply synthesis (which remains held by policy).
```
