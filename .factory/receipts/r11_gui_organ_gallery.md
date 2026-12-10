# RECEIPT — r11: Declarative UI Organ Gallery & Live Hot-Swap Editor in GUI

## What PASS proves
All 6 gallery gates pass through the real GUI control path (var set +
`button.invoke()` — the same code path an operator's click runs): the
built-in gallery exposes 3 DISTINCT starter specs ("File / Edit
Toolbar", "Quick Notes Surface", "Blank Canvas"), each passing
`validate_spec()` against the GUI's allowlisted organ actions
(clear/copy/cut/log_event/paste/refresh_status); selecting a template
loads its JSON into the editor (distinct-input gate: two templates
produce distinct editor text); a live mount from the controls adds
exactly one notebook tab and renders widgets with `winfo_exists() == 1`;
a second Mount with a different template hot-swaps in place — tab count
unchanged, every old-surface widget measured `winfo_exists() == 0`
AFTER being measured alive BEFORE (two-state gate); three invalid specs
(disallowed type `exec`, malformed JSON, unregistered action `rm_rf`)
each surface an inline `organ error:` status without raising, keeping
the mounted organ alive and the tab count fixed (zero orphans); and
Unmount removes the tab and destroys its widgets. Full suite: 385
passed (379 pre-r11 baseline, measured by collection at the RED commit,
+ 6 new gallery gates), 0 failed.

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_gui_organ_gallery.py -q
# ......                                                                   [100%]
# 6 passed in 0.06s
```

```bash
uv run pytest -q
# ........................................................................ [ 74%]
# ........................................................................ [ 93%]
# .........................                                                [100%]
# 385 passed in 27.00s
```

## What this does NOT prove (proof-limiting section — required)
- Validates live Tkinter widget mount/hot-swap/destruction in-process
  on the session Tk root; does not capture X11 visual screenshots or
  pixel-readback of the rendered organ surfaces.
- Does not invoke an LLM to author the JSON spec — the editor contents
  are set from `STARTER_SPECS` and hand-written invalid specs.
- The clipboard actions (copy/cut/paste) are exercised only via their
  status wiring and guard branches indirectly through the gallery
  validation; the gate battery does not assert clipboard contents.
- Proves zero-restart mutation within one process lifetime; it does not
  cover persistence of mounted organs across host restarts (organs are
  intentionally session-lived by design).
