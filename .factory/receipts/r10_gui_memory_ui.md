# RECEIPT — r10: Rule Memory UI in Diagnose Tab

## What PASS proves

All five new gates pass (`tests/test_gui_memory_ui.py`, 5 passed). Gate
1 (two-state panel): with an empty memory DB the **Check memory** button
invocation renders "no matching prior failures" with the badge at
"memory: on (0 lessons)" and `_memory_hits == []` (zero hits measured,
not assumed); after seeding 3 distinct lessons, three DISTINCT symptoms
each retrieve their correct top lesson in the preview, and the 3 top
hits are pairwise distinct (distinct-input gate — a broken reader that
returns identical output for all inputs cannot pass). Gate 2 (discard
recording): a verified DiffCard loaded through the normal event path,
then **Discard** with reason "wrong abstraction layer", clears the card
(`_card is None`, Apply disabled — nothing landed) AND round-trips into
FTS5: `RuleMemoryStore.search("wrong abstraction layer")` returns the
lesson with `source == "discard"`. An empty reason on a verified card
records the default "discarded by operator after verification" note.
Gate 3 (opt-out): with `HFS_MEMORY=0` the badge reads "memory: off",
both buttons succeed cleanly, and the db file is measured NOT to exist
afterwards. Full suite: 379 passed (baseline 374 + 5 new), no
pre-existing failures to exclude.

## Commands and outputs (paired in the same fence)

```bash
uv run pytest tests/test_gui_memory_ui.py -q
.....                                                                    [100%]
5 passed in 0.06s
```

```bash
uv run pytest -q
........................................................................ [ 56%]
........................................................................ [ 75%]
........................................................................ [ 94%]
...................                                                      [100%]
379 passed in 26.49s
```

## What this does NOT prove (proof-limiting section — required)

- Verifies Tkinter widget state and SQLite FTS5 round-trip on the
  session Tk root; does not capture X11 pixel screenshots of the
  rendered layout (mapped is not rendered — layout proportions,
  wrap behavior at small window sizes, and visual placement of the
  new LabelFrame are unproven).
- Discard recording is exercised with a synthetic verified card
  (SimpleNamespace through the event queue), not a real 3-gate
  worktree verification run.
- The preview redaction guarantee is inherited from the store: every
  lesson passes `scrub_text` before insert, so the preview shows
  already-redacted text; this rung does not re-scrub at render time
  and does not test the scrubber itself (covered by r6's tests).
- FTS5 relevance ranking is bm25-dependent; the distinct-input gate
  proves the three seeded topics rank correctly for these probes, not
  global ranking quality.
- The inline preview refresh runs on the Tk mainloop; it is a local
  sub-millisecond SQLite query today, but a future slow/network-backed
  store would need the worker-thread path.
