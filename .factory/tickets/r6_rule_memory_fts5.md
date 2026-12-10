# TICKET — r6: SQLite FTS5 Failure & Rule Memory (Feedback-Layer Progressive Disclosure)

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Phase 4 of the Two-Tier Agentic Harness architecture — capture failed trajectories, gate rejections, and human discards into a local searchable SQLite FTS5 store so future Diagnose prompts surface relevant constraints automatically without retraining weights.
- **What the silicon measured:** `r1`–`r4b` landed corpus capture (`corpus.jsonl` + `rejected.jsonl` with `proof_summary`), multi-project profiles, RAG prior-art fencing, `SEARCH/REPLACE` applier, and full Landlock ABI v8 isolation (`312 passed`). Currently `rejected.jsonl` is write-only and never queried during subsequent runs.
- **Divergence check:**
  - [x] ALIGNED — uses stdlib `sqlite3` (FTS5) + existing `receipt.scrub_text()` + `tier2.hygiene.fence_untrusted()` with zero third-party dependencies.

## Charter
`README.md` (Generator–Gate & Feedback Layer) and `src/harness_first/pipeline/`, `src/harness_first/gui/controller.py`.

## Goal
Implement a stdlib-only SQLite FTS5 failure/rule memory (`src/harness_first/pipeline/memory.py`) that records redacted gate failures and human discards, retrieves the top-K relevant lessons for a new bug symptom/module set, and injects them as fenced, capped progressive-disclosure constraints into Diagnose prompts.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Confirm Python's stdlib `sqlite3` has FTS5 enabled (`CREATE VIRTUAL TABLE ... USING fts5`) and inspect `src/harness_first/gui/controller.py` and `src/harness_first/pipeline/corpus.py`.
- **stage-1 RED:** Add `tests/test_rule_memory.py` asserting:
  1. Two-state capture → retrieve: an empty memory returns 0 hits for a symptom; after recording failures across ≥3 distinct topics/modules, `search()` returns the matching lesson ranked #1 for each distinct query (anti-tautology distinct-input gate).
  2. Redaction & permissions: recorded entries scrub home paths, Bearer tokens, URL credentials, and key prefixes via `receipt.scrub_text()`, and the SQLite file is created `chmod 0600`.
  3. Opt-out: `HFS_MEMORY=0` disables writes and reads cleanly without breaking judging.
  4. Prompt injection: `controller.diagnose_from_symptom()` attaches matching memory lessons inside `fence_untrusted("prior-failures")` capped at `<= 4000` chars (inside `PROMPT_CAP`).
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Create `src/harness_first/pipeline/memory.py`: `RuleMemoryStore` backed by `~/.config/harness_first/memory.db` (override via `HFS_MEMORY_PATH`, disable via `HFS_MEMORY=0`, `chmod 0600`). Store `(ts, repo_name, suspect_modules, failed_gate, symptom, lesson, source)` with an FTS5 virtual table (safe FTS query tokenization that strips special operators so arbitrary punctuation never raises `sqlite3.OperationalError`).
  2. Hook `controller.py` to record gate-failed outcomes (and expose a helper for human Discard reasons) into `RuleMemoryStore` (errors swallowed — capture must never break judging), and query top-K matching rules before calling `build_bugfix_prompt()`, wrapping them in `fence_untrusted("prior-failures")` with a 4k char cap.
  3. Update `README.md` briefly to document the local rule memory (`HFS_MEMORY_PATH` / `HFS_MEMORY=0`).
  4. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r6_rule_memory_fts5.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (`sqlite3`, no third-party deps).
- Memory errors must never break judging or verification (best-effort capture/lookup).
- Public repo hygiene: zero private user paths or private project names in code, tests, or receipts.
- In `tests/conftest.py`, isolate `HFS_MEMORY=0` by default (matching `HFS_CORPUS=0`) so unit tests never pollute the user's real `~/.config/harness_first/memory.db`.

## Measured state (do not re-derive)
- `r4b` landed on `f097d6c` (`312 passed`). `receipt.scrub_text()` and `tier2.hygiene.fence_untrusted()` are already exported.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r6: SQLite FTS5 Failure & Rule Memory

## What PASS proves
<one paragraph with measured counts: FTS5 distinct-input ranking across >=3 queries, redaction + 0600 perms, HFS_MEMORY=0 opt-out, controller fenced prompt injection, full pytest count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_rule_memory.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Lexical FTS5 retrieval ranks keyword/token overlap, not dense semantic embeddings (semantic retrieval lives in the optional RAG tab).
- Memory lessons are advisory context only; deterministic RED/GREEN/SUITE gates remain the sole judge.
```
