# TICKET — r8: Zero-Restart Declarative UI Organ Prototype (Locked Widget Catalog)

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Phase 1 & 3 of the Dual AI Harness architecture — prove zero-restart UI feature mutation (turning a blank surface into a live File/Edit menu + actions without restarting the host binary or using `eval`/`exec`/`importlib.reload`) via a locked declarative JSON widget catalog mounted through the `r3` Tab Organ Mount API.
- **What the silicon measured:** `r3` (`7c3556f`) landed `mount_tab(key, title)`, `unmount_tab(key)`, and `mounted_after(key, ms, fn)` in `src/harness_first/gui/app.py`. Currently tabs are built imperatively in Python; there is no declarative JSON schema renderer yet.
- **Divergence check:**
  - [x] ALIGNED — pure-Tkinter stdlib prototype of the A2UI locked-catalog principle, cleanly mounted onto the existing `mount_tab` / `unmount_tab` organ API.

## Charter
`README.md` (Malleable Host & Tab Organ API) and `src/harness_first/gui/declarative.py`, `src/harness_first/gui/app.py`.

## Goal
Build a stdlib-only declarative JSON UI validator and Tkinter renderer (`src/harness_first/gui/declarative.py`) with a locked widget catalog and allowlisted host-action dispatch, integrated with `HarnessGui.mount_tab()` / `unmount_tab()` to demonstrate zero-restart live UI mounting and hot-swapping.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `mount_tab` / `unmount_tab` / `mounted_after` in `src/harness_first/gui/app.py` and `tests/test_gui_app.py`.
- **stage-1 RED:** Add `tests/test_declarative_ui.py` asserting:
  1. Schema validation rejects unknown widget types (e.g. `"exec"`, `"shell"`, `"eval"`), unknown action names not in the host action allowlist, excessive nesting depth (`> 8`), and non-JSON/malformed specs with `DeclarativeSchemaError` — **zero** widgets created on failure.
  2. Live zero-restart mount: mounting a declarative spec containing a File/Edit toolbar (Copy, Cut, Paste buttons + label + text area) onto `HarnessGui` via `mount_declarative_tab(key, spec, actions)` creates real Tk widgets (`winfo_exists() == 1`), triggers registered allowlisted host callbacks when invoked, and increases tab count by 1 — all without restarting `HarnessGui`.
  3. Live zero-restart hot-swap (two-state check): calling `update_declarative_tab(key, new_spec, actions)` replaces the tab's contents in place (old widget destroyed `winfo_exists() == 0`, new widget live `winfo_exists() == 1`, tab count unchanged).
  4. Clean teardown: `unmount_tab(key)` destroys every widget and leaves zero leaked `after()` callbacks.
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Create `src/harness_first/gui/declarative.py`:
     - Locked widget catalog: `frame`, `label`, `button`, `entry`, `text`, `menubutton`, `separator`.
     - Strict `validate_spec(spec, allowed_actions)` checking schema version (`"1.0"`), allowed types, allowed prop keys, max depth (8), max nodes (128), and action allowlist (never `eval`/`exec`, never raw Tcl commands).
     - `render_surface(parent, spec, actions)` returning a `MountedSurface` tracking created widgets and named widget refs.
  2. Add `mount_declarative_tab(key, spec, actions)` and `update_declarative_tab(key, spec, actions)` helpers on `HarnessGui` built on top of `mount_tab` / `unmount_tab`.
  3. Update `README.md` with a brief section documenting the declarative UI organ API.
  4. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r8_declarative_ui_organ.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only (`tkinter`, `json`); zero third-party deps, zero `eval`/`exec`/`importlib.reload`.
- Must work cleanly on the session-scoped Tk root in `tests/conftest.py` (never leak orphan windows or timers).
- Public repo hygiene: zero private user paths or private project names in code, tests, or receipts.

## Measured state (do not re-derive)
- `r3` Tab Organ Mount API is live on `main` (`mount_tab`, `unmount_tab`, `mounted_after`, `close()` unmounts all mounted tabs).

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r8: Zero-Restart Declarative UI Organ Prototype

## What PASS proves
<one paragraph with measured counts: schema rejections (unknown widget/action/depth), live zero-restart mount + allowlisted callback dispatch, in-place hot-swap destroying old widgets, clean unmount, full pytest count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_declarative_ui.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Prototype renders onto Tkinter via a locked catalog rather than full web/Flutter/SwiftUI A2UI 1.0 streaming or sandboxed MCP App iframes.
- Host callbacks are limited to explicitly registered Python functions; arbitrary guest logic still routes through Tier 2 / plugin gates.
```
