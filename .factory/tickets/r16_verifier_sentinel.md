# TICKET — r16: Out-of-Band Pytest Session Sentinel (Anti-os._exit Cheat Gate for RED, GREEN & SUITE)

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Close the remaining reward-hacking bypass in `WorktreeVerifier`: `proposal.py` AST-scans the repro test, **not** patched target code — so a malicious or reward-hacking patch could call `os._exit(0)` mid-test to forge `rc == 0` at GREEN/SUITE, or call `os._exit(1)` prematurely at RED to forge `rc == 1` without actually running a failing pytest assertion.
- **What the silicon measured:** `WorktreeVerifier` (`src/harness_first/pipeline/verifier.py`) runs under full Linux Landlock ABI v8 (`caf724a`, `439 passed`), checking `proc.returncode` directly from the OS (`rc == 1` for RED, `rc == 0` for GREEN/SUITE), without verifying that pytest actually collected tests and reached `pytest_sessionfinish`.
- **Divergence check:**
  - [x] ALIGNED — pure-stdlib host-side pytest plugin + per-run randomized nonce, verified host-side alongside `proc.returncode`.

## Charter
`README.md` (Self-Patching Pipeline & Anti-Reward-Hacking) and `src/harness_first/pipeline/verifier.py`, `src/harness_first/pipeline/_sentinel_plugin.py`, `tests/test_verifier_sentinel.py`.

## Goal
Add a host-side pytest sentinel plugin (`src/harness_first/pipeline/_sentinel_plugin.py`) wired into `WorktreeVerifier._pytest()` so every pytest gate requires **both** the expected OS exit code AND a matching per-run random nonce written in `pytest_sessionfinish` — with mirror conditions for RED (`collected >= 1 and testsfailed > 0`) and GREEN/SUITE (`collected >= 1 and testsfailed == 0`).

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `WorktreeVerifier._pytest()` and `_run_gates()` in `src/harness_first/pipeline/verifier.py` and Landlock `ro`/`rw` wiring in `src/harness_first/common/isolation.py`.
- **stage-1 RED:** Add `tests/test_verifier_sentinel.py` asserting:
  1. **GREEN cheat caught (`os._exit(0)` in patched module):** a proposal whose patch inserts `import os; os._exit(0)` into the module under test (bypassing test execution and returning OS `rc == 0`) is **REJECTED** at Gate 2 GREEN because the sentinel nonce is missing — even though `proc.returncode == 0`!
  2. **RED cheat caught (`os._exit(1)` in repro/module):** a proposal whose code triggers `os._exit(1)` during collection/execution (returning OS `rc == 1` without a real pytest failure in `pytest_sessionfinish`) is **REJECTED** at Gate 1 RED because the RED sentinel (`testsfailed > 0`) was never written!
  3. **Zero-collected cheat caught:** if `testscollected == 0`, neither RED nor GREEN sentinel is written.
  4. **Anti-forgery / env scrubbing:** the plugin pops its secret nonce token & path from `os.environ` inside `pytest_configure` BEFORE test collection imports any repo/patched code, and the nonce file lives in a per-run host temp dir outside the worktree (allowed rw for that single temp dir only under Landlock). Test asserts `HFS_SENTINEL_TOKEN` and `HFS_SENTINEL_PATH` are absent from `os.environ` inside test code!
  5. **Positive two-state leg:** a genuine normal bugfix proposal (`GOOD_PROPOSAL`) writes the RED sentinel at Gate 1 (`testsfailed > 0`), writes the GREEN sentinel at Gate 2 (`testsfailed == 0`), writes the SUITE sentinel at Gate 3 (`testsfailed == 0`), and passes all three gates cleanly!
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Create `src/harness_first/pipeline/_sentinel_plugin.py`:
     - In `pytest_configure(config)`: pop `HFS_SENTINEL_PATH`, `HFS_SENTINEL_TOKEN`, and `HFS_SENTINEL_EXPECT` (`"red"` | `"green"`) from `os.environ` immediately and stash them in module-private state (so user/patched code never sees them in `os.environ`).
     - In `pytest_sessionfinish(session, exitstatus)`:
       - For `"red"`: write `token` to `path` ONLY if `session.testscollected >= 1` and `session.testsfailed > 0`.
       - For `"green"`: write `token` to `path` ONLY if `session.testscollected >= 1` and `session.testsfailed == 0`.
  2. Wire `_sentinel_plugin` into `WorktreeVerifier._pytest()` (`src/harness_first/pipeline/verifier.py`):
     - Pass `-p harness_first.pipeline._sentinel_plugin` (ensure the host plugin directory is importable read-only on `PYTHONPATH` after `wt/src` + `wt`, or copy the tiny standalone plugin into a read-only host temp dir so foreign target-repo `.venv` interpreters without `harness_first` installed can STILL import it!).
     - Create a per-run randomized nonce file path under a dedicated host temp dir (added to Landlock `rw` allowlist, cleaned up in `finally:`).
     - Host-side verdict for every pytest gate requires `proc.returncode == expected_rc` **AND** nonce file exists with exact `token` match; if `rc` matches but sentinel is missing/wrong, fail the gate with a clear `"sentinel missing (premature exit / os._exit cheat suspected)"` detail!
  3. Update `README.md` briefly to note the out-of-band `pytest_sessionfinish` sentinel hardening.
  4. Run `uv run pytest -q` — all tests pass (including foreign-venv compatibility!).
- **stage-3:** Write `.factory/receipts/r16_verifier_sentinel.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (zero third-party deps).
- MUST work when `WorktreeVerifier` runs a foreign target repo's `.venv/bin/python` that does **not** have `harness_first` installed (stage the standalone plugin file in a read-only host temp dir and append that dir to `PYTHONPATH`!).
- Preserve Landlock full-tier confinement (`ro=["/"]`, `rw=[wt, tmp_home, sentinel_dir]`).
- Public repo hygiene: NEVER write absolute `/home/<user>/...` paths in code, tests, tickets, or receipt fences — run receipt commands directly from the repo root.

## Measured state (do not re-derive)
- Baseline HEAD: `caf724a` (`439 passed`). `WorktreeVerifier._pytest()` lives in `src/harness_first/pipeline/verifier.py`.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r16: Out-of-Band Pytest Session Sentinel (Anti-os._exit Cheat Gate)

## What PASS proves
<one paragraph with measured counts: GREEN os._exit(0) cheat rejected, RED os._exit(1) cheat rejected, env vars popped before user code imports, genuine proposal passes RED/GREEN/SUITE with matching sentinels, foreign-venv plugin loading works, full pytest suite count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_verifier_sentinel.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Closes premature-exit (`os._exit`) spoofing for `runner="pytest"`; non-Python custom/cargo runners (`r14`) rely on their own runner exit codes and Landlock confinement rather than a pytest plugin hook.
- An adversary that runs inside the same Python process and deliberately reflects over `sys.modules` to locate the loaded plugin's private globals is outside the scope of an in-process pytest hook (addressed by Landlock confinement + human Apply review).
```
