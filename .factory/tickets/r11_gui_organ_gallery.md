# TICKET — r11: Declarative UI Organ Gallery & Live Hot-Swap Editor in GUI

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Wire `r8` (`src/harness_first/gui/declarative.py` + `HarnessGui.mount_declarative_tab` / `update_declarative_tab`) into an interactive GUI control so operators can pick a starter template (e.g. File/Edit toolbar, status monitor, blank canvas), edit its JSON spec, and mount / hot-swap / unmount live Tab Organs with zero restart.
- **What the silicon measured:** `r8` (`f70a721`) landed the locked 7-type widget catalog, `load_spec` / `validate_spec` / `render_surface`, and `HarnessGui.mount_declarative_tab()` / `update_declarative_tab()` (`366 → 374 passed`). Currently those methods are only callable from Python/tests — there is no GUI panel to invoke them live.
- **Divergence check:**
  - [x] ALIGNED — exposes the existing `r8` engine through a clean UI panel (e.g. a compact "Live Organs" section on the Projects tab or a dedicated mounted `"organs"` tab) with zero new dependencies.

## Charter
`README.md` (Declarative UI Organs) and `src/harness_first/gui/declarative.py`, `src/harness_first/gui/app.py`.

## Goal
Add a built-in starter template gallery (`STARTER_SPECS` in `gui/declarative.py`) and interactive **Declarative Organs** UI controls in `gui/app.py` (template selector, organ key entry, JSON spec editor, **Mount / Hot-Swap Live** button, **Unmount** button, and inline error status) proving zero-restart UI mutation from the GUI itself.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `src/harness_first/gui/declarative.py` and `mount_declarative_tab` / `update_declarative_tab` in `src/harness_first/gui/app.py`.
- **stage-1 RED:** Add `tests/test_gui_organ_gallery.py` (using the session-scoped Tk root) asserting:
  1. Built-in gallery exposes ≥3 distinct valid starter specs (`STARTER_SPECS`, e.g. `"File / Edit Toolbar"`, `"Quick Notes Surface"`, `"Blank Canvas"`), each passing `validate_spec()` against the GUI's allowlisted organ actions.
  2. Live zero-restart mount from the GUI controls: selecting a starter template, setting key `"demo_organ"`, and invoking **Mount / Hot-Swap** increases `notebook.tabs()` by 1 and renders live Tk widgets inside the mounted tab (`winfo_exists() == 1`).
  3. Live zero-restart hot-swap from the GUI controls (two-state check): editing the JSON editor to a different starter template and clicking **Mount / Hot-Swap** again keeps tab count unchanged, destroys the previous surface's widgets (`winfo_exists() == 0`), and mounts the new widgets (`winfo_exists() == 1`).
  4. Invalid JSON / disallowed widget type (e.g. `{"type": "exec"}`) surfaces an inline status error (never raises an unhandled Tk exception), keeps any existing mounted organ intact, and creates zero orphan tabs/widgets.
  5. Clicking **Unmount** removes the tab and destroys its widgets cleanly.
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Add `STARTER_SPECS: dict[str, dict]` (≥3 useful starter declarative specs, schema `"1.0"`) in `src/harness_first/gui/declarative.py`.
  2. Add a clean **Declarative Organs** panel in `gui/app.py` (under the Projects tab or as a dedicated mounted tab — update any exact tab-count assertions in `tests/test_gui_app.py` cleanly if adding a new default tab, or keep the 4-tab layout by placing the panel in a clean sub-frame/dialog/Projects section — prefer preserving existing tab-count expectations unless clearly justified!).
  3. Register safe allowlisted host actions (e.g. `copy`, `cut`, `paste`, `clear`, `log_event`, `refresh_status`) that write harmlessly to the GUI status/event log or clipboard without any shell/eval authority.
  4. Update `README.md` briefly with how to live-mount and hot-swap declarative organs from the GUI.
  5. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r11_gui_organ_gallery.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only (`tkinter`, `json`); zero `eval`/`exec`/`importlib.reload`.
- Zero leaked widgets or `after()` jobs on `close()`.
- Public repo hygiene: NEVER write absolute `/home/<user>/...` paths in code, tests, or receipt fences — run receipt commands directly from the repo root.

## Measured state (do not re-derive)
- `r8` (`f70a721`) landed `declarative.py` + `HarnessGui.mount_declarative_tab` / `update_declarative_tab`. Existing `tests/test_gui_app.py` asserts initial tab count; check it before deciding placement.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r11: Declarative UI Organ Gallery & Live Hot-Swap Editor in GUI

## What PASS proves
<one paragraph with measured counts: >=3 starter specs validated, live mount tab+widget creation, live in-place hot-swap destroying old widgets, invalid JSON error handling without orphans, clean unmount, full pytest suite count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_gui_organ_gallery.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Validates live Tkinter widget creation/hot-swap/destruction in-process on the session Tk root; does not capture X11 visual screenshots or invoke an LLM to author the JSON spec.
```
