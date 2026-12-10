# RECEIPT — r8: Zero-Restart Declarative UI Organ Prototype

## What PASS proves

15/15 gates in `tests/test_declarative_ui.py` pass RED→GREEN (the RED
leg was the full module missing: collection failed with
`ModuleNotFoundError: No module named 'harness_first.gui.declarative'`
at 34b2c0a). PASS proves, with measured counts: the schema rejects
unknown widget types (`exec`, `shell`, `eval`, `tcl` — 4 distinct
rejected inputs, and the render attempt after a rejection leaves
`parent.winfo_children() == []`, i.e. zero widgets created), unknown
action names not in the host allowlist, unknown prop keys, trees
deeper than MAX_DEPTH=8, specs over MAX_NODES=128, non-JSON strings,
and missing/wrong schema version — all as `DeclarativeSchemaError`.
It proves a live zero-restart mount: `mount_declarative_tab` on a
running `HarnessGui` creates 9 real Tk widgets (root frame + label +
separator + Copy/Cut/Paste buttons + entry + text + menubutton),
raises the tab count from 4 to 5, and the three real `ttk.Button`
widgets dispatch to registered allowlisted callbacks on `.invoke()`
(log shows exactly `copy`, `cut`, `paste`); a spec referencing an
action the host did not register is refused at mount. It proves the
two-state hot-swap: `update_declarative_tab` swaps the label text
"before"→"after", the OLD label widget reports `winfo_exists() == 0`,
the NEW one `== 1`, tab count unchanged; a rejected swap raises
before destroying anything (old surface still fully alive). It proves
clean teardown: `unmount_tab` destroys all 9 widgets and cancels a
tab-scoped `after()` timer that provably fired BEFORE teardown (the
anti-tautology gate) and never fires after. Full suite: 366 passed
(351 pre-existing + 15 new), zero third-party deps added,
pyproject.toml untouched.

## Commands and outputs (paired in the same fence)

```bash
uv run pytest tests/test_declarative_ui.py -q
...............                                                          [100%]
15 passed in 0.06s
```

```bash
uv run pytest -q
........................................................................ [ 78%]
........................................................................ [ 98%]
......                                                                   [100%]
366 passed in 26.07s
```

## What this does NOT prove (proof-limiting section — required)

- This is a stdlib-Tkinter prototype of the A2UI locked-catalog
  principle, NOT full A2UI 1.0 streaming, web/Flutter/SwiftUI
  rendering, or sandboxed MCP App iframes. The catalog is 7 Tk widget
  types with static props — no layout constraints, no streaming
  updates, no remote spec transport.
- Host callbacks are limited to explicitly registered Python
  callables passed in by the caller; the schema validates NAMES, not
  the behavior of those callables. Arbitrary guest logic still routes
  through Tier 2 / plugin gates — nothing here proves guest-supplied
  code executes safely, only that the spec cannot name or carry code
  the host did not register.
- Action dispatch happens inline on the Tk main thread; no proof of
  sandboxing long-running or malicious actions registered by a
  compromised host.
- Zero-restart is proven across `HarnessGui` organ mounts in-process;
  it does not prove cross-process UI mutation or persistence of
  declarative specs across host restarts.
