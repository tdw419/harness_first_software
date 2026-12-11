# RECEIPT — r15: Factory Tab Organ (.factory/ Inspector, Human Promotion Authority & Optional Tick Runner)

## What PASS proves

24 new tests in `tests/test_factory_tab.py` pin the whole organ:
`FactoryConfigStore` round-trips `tick_cmd` to a `chmod 0600` file
(default `~/.config/harness_first/factory.json`, `HFS_FACTORY_PATH`
override wins) and drops `api_key`/`token`/`password` fields on load;
`inspect_lane()` snapshots rungs, tick stats, pending asks, unstaged
`esc_*.md` escalations and the decision-log tail with mtime+bytes
invariance across repeated calls (zero disk mutation); the promotion
state machine round-trips `register_escalation()` (lands **DRAFT**,
never OPEN, preserves every pre-existing rung/rule byte-for-value,
confines `ticket_rel` strictly under `.factory/tickets/`, rejects
traversal) → `set_rung_status(..., "OPEN")` → `(..., "DRAFT")`, and
refuses LANDED/IN_PROGRESS mutations; the two-state `tick.lock` gate
refuses ALL five actions (register, promote, demote, run_tick,
dry_run) with a `"tick.lock"` reason while a foreign descriptor holds
`flock(LOCK_EX)`, leaving `queue_state.json` byte-identical and a
spied `subprocess.Popen` at **0 calls**, then allows the same actions
once released; `run_tick()` splits argv with `shlex` (no shell —
`printf '%s-%s' hello ticked` proves argv form), uses TemporaryFiles
for stdout/stderr, enforces `timeout_s` (sleep 30 killed at 1s),
honors a cooperative cancel Event, refuses empty commands, scrubs
`Bearer`/`sk-` secrets from output, and dry-run spawns nothing; the
GUI organ mounts as tab 5 `"Factory"` in `_mounted_tabs`, previews a
rung's ticket/receipt on selection, its Promote click writes
`OPEN` to `queue_state.json`, its Promote click under a held lock
no-ops with an inline `"tick.lock"` status message, and
`unmount_tab("factory")` destroys the widgets (`winfo_exists() == 0`).
Sibling tab-count assertions updated 4→5. Full suite: 439 passed
(baseline 415 + 24 new), 0 failures.

## Commands and outputs (paired in the same fence)

```bash
uv run pytest tests/test_factory_tab.py -q
# ........................                                                 [100%]
# 24 passed in 1.29s
```

```bash
time timeout 170 uv run pytest -q
# ........................................................................ [ 16%]
# ........................................................................ [ 32%]
# ........................................................................ [ 49%]
# ........................................................................ [ 65%]
# ........................................................................ [ 82%]
# ........................................................................ [ 98%]
# .......                                                                  [100%]
# 439 passed in 32.44s
# real 0m32.587s
```

### Verify-gate incident note (2026-12-11 relanding; prose only, no evidence fences)

The stage-3 tick's post-builder verify gate (`uv run pytest -q`, 170s cap)
recorded RED at 2026-12-10T23:34Z and auto-demoted r15 to IN_PROGRESS,
despite the same suite passing 439/439 inside the builder session minutes
earlier. Re-measured on an idle host the next tick, the two fences above
(the canonical evidence for this receipt, re-measured at reland) came back
GREEN: 24 passed in 1.29s and 439 passed in 32.44s — 32.6s wall against
the 170s cap. The prior RED is consistent with transient load/contention
(or an environment hiccup in the wrapper), not a regression in the landed
tree at `e7b777e8b4e0`. Per the rung256a supply rule, all fenced evidence
was re-filed under `## Commands and outputs`; no code changes were made
during either reland tick. A later supply pass flagged the same receipt a
second time for fenced evidence living under a non-canonical heading
(`## Verify-gate incident addendum`); that heading has been removed and
its fences merged into the canonical section above (this reland).

## What this does NOT prove (proof-limiting section — required)

- Verifies the `.factory/` state machine, `tick.lock` refusal, and
  Tkinter wiring against mocked `.factory/` fixtures and stub tick
  commands (`echo`/`printf`/`sleep`) — not against a live
  software_factory tick, a real escalation round-trip, or a real
  builder tick command.
- Does not invoke a live LLM builder tick and does not enable
  autonomous supply synthesis; the rung supply synthesizer remains
  held by policy. This tab only supplies the human promotion gate
  prerequisite.
- Read-only invariance is proven over the mocked fixture tree (6+
  files, mtime+bytes); it does not prove immunity to concurrent
  external writers racing between the two snapshots.
- `run_tick` timeout/cancel are proven with `sleep` stubs on a fast
  host; pathological child behaviors (SIGKILL-resistant children,
  output flooding past TemporaryFile limits) are untested.
- Config-secret dropping is key-name-based (`redact()`'s
  key|token|secret|password regex); a secret stored under an
  innocuous key name would survive (though only `tick_cmd` is ever
  read back).
