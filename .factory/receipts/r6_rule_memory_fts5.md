# RECEIPT — r6: SQLite FTS5 Failure & Rule Memory

## What PASS proves
Measured across this rung's gates: the FTS5 virtual table ranks
distinct lessons #1 for each of 3 distinct symptom queries on a seeded
store (distinct-input gate; empty store returns 0 hits — two-state
gate); arbitrary punctuation in queries (`OR`, `NEAR*`, quotes,
unclosed parens) never raises `sqlite3.OperationalError` (operator-safe
tokenization); recorded entries scrub the real home path, Bearer
tokens, URL credentials, and `sk-` key prefixes via
`receipt.scrub_text()` and the database file is created `chmod 0600`;
`HFS_MEMORY=0` makes writes no-ops and reads empty without creating
the file; `controller.diagnose_from_symptom()` injects the matching
lesson inside exactly one `<<<UNTRUSTED source=prior-failures>>>`
fence whose content is capped at `FEEDBACK_CAP` (4000) chars; a judged
RED verdict lands a row in the store with the matching `failed_gate`;
`record_discard()` records human discard reasons with
`source=discard`. Full suite: 341 passed (332 pre-existing + 9 new),
zero regressions. Capture/lookup are best-effort by construction —
every store method and controller hook swallows exceptions, so memory
errors cannot break judging.

## Commands and outputs (paired in the same fence)
```bash
cd /home/jericho/projects/zion/projects/harness_first_software && uv run pytest tests/test_rule_memory.py -q
.........                                                                [100%]
9 passed in 0.38s
```

```bash
cd /home/jericho/projects/zion/projects/harness_first_software && uv run pytest -q
........................................................................ [ 21%]
........................................................................ [ 42%]
........................................................................ [ 63%]
........................................................................ [ 84%]
.....................................................                    [100%]
341 passed in 28.61s
```

RED evidence (stage-1, commit b84514b, before memory.py existed):
```bash
cd /home/jericho/projects/zion/projects/harness_first_software && uv run pytest tests/test_rule_memory.py -q
E   ModuleNotFoundError: No module named 'harness_first.pipeline.memory'
!!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!!
1 error in 0.06s
```

## What this does NOT prove (proof-limiting section — required)
- Lexical FTS5 retrieval ranks keyword/token overlap, not dense
  semantic embeddings: a symptom phrased with entirely different words
  than the stored lesson will not match (semantic retrieval lives in
  the optional RAG tab).
- Memory lessons are advisory context only; deterministic
  RED/GREEN/SUITE gates remain the sole judge. The ranking gate uses
  bm25 top-1 on synthetic lessons — real-world retrieval quality on
  live gate proofs is unmeasured.
- The store is single-process (no concurrency hardening); the GUI's
  worker thread and a concurrent CLI judge hitting the same db rely on
  SQLite's default locking, untested under contention.
