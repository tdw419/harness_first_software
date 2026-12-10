# TICKET — r14: Pluggable Verifier Runner (pytest / cargo / custom) + .factory/tick.lock Apply Guard

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Unlock non-Python target repositories (such as Rust/Cargo workspaces) and prevent Inner-Tier (`harness_first`) Apply commits from colliding with active Outer-Tier (`software_factory`) ticks.
- **What the silicon measured:** `WorktreeVerifier` currently hardcodes Python `pytest` (`tests/test_ai_repro.py` + `python -m pytest`) and `PatchPipeline.diagnose()` always runs Python `ast.parse()` via `scan_test_code()`. Meanwhile `PatchPipeline.apply()` has no check for an active `<repo>/.factory/tick.lock` `flock`, so clicking Apply on a repo owned by a live `software_factory` tick could race with `git add -A` / `git commit`.
- **Divergence check:**
  - [x] ALIGNED — extends `WorktreeVerifier`, `PatchPipeline`, `ProjectProfile`, and `controller.py` cleanly while keeping `runner="pytest"` as the default (zero breaking changes to all 388 existing tests).

## Charter
`README.md` (Projects & Multi-Language Verification) and `src/harness_first/pipeline/verifier.py`, `src/harness_first/pipeline/pipeline.py`, `src/harness_first/gui/projects.py`, `src/harness_first/gui/controller.py`, `src/harness_first/gui/app.py`.

## Goal
Add a pluggable verifier runner mode (`runner: "pytest" | "cargo" | "custom"`, optional `verify_cmd`, optional `cargo_target_dir` passed rw in Landlock) plus a non-blocking `fcntl.flock` check on `<repo>/.factory/tick.lock` in `PatchPipeline.apply()` so `harness_first` can safely verify non-Python repos and never collides with an active factory tick.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Inspect `WorktreeVerifier` (`pipeline/verifier.py`), `PatchPipeline` (`pipeline/pipeline.py`), `ProjectProfile` (`gui/projects.py`), and `controller.py`.
- **stage-1 RED:** Add `tests/test_runner_and_tick_lock.py` asserting:
  1. `.factory/tick.lock` Apply guard (two-state gate): when another process (or held `fcntl.LOCK_EX` descriptor) holds `<repo>/.factory/tick.lock`, `PatchPipeline.apply(card)` raises `PipelineError` naming `"tick.lock"` and leaves `HEAD` + working tree byte-identical; once the lock is released, `apply(card)` succeeds cleanly.
  2. Custom runner RED → GREEN → SUITE: configuring `WorktreeVerifier(repo, runner="custom", verify_cmd=...)` runs the configured argv (no shell, `shlex.split`, Landlock-wrapped!) for Gate 1 RED (non-zero rc), Gate 2 GREEN (`rc == 0`), and Gate 3 SUITE (`rc == 0`) — and refuses vacuous RED (`rc == 0` on HEAD).
  3. Non-Python repro contract: when `runner in ("cargo", "custom")`, `PatchPipeline.diagnose()` skips Python-only `ast.parse()` on the `test` block (so valid Rust/shell repro blocks aren't rejected as Python `SyntaxError`), while `runner == "pytest"` keeps the full AST reward-hacking ban intact.
  4. Cargo runner & shared `CARGO_TARGET_DIR`: `WorktreeVerifier(repo, runner="cargo", cargo_target_dir=...)` builds the expected `cargo test` command, forwards `CARGO_TARGET_DIR` in the env allowlist, and includes `cargo_target_dir` in Landlock's `rw` allowlist when set (verified via command/env inspection — no live Cargo crate download required in unit tests).
  5. `ProjectProfile` persistence round-trip: `runner` (default `"pytest"`), `verify_cmd`, and `cargo_target_dir` serialize cleanly in `to_dict()` / `from_dict()` and backward-load older `projects.json` files without those keys.
  Confirm tests fail (RED) before implementation.
- **stage-2 GREEN:**
  1. Add `runner: str = "pytest"`, `verify_cmd: str = ""`, and `cargo_target_dir: str = ""` to `ProjectProfile` (`gui/projects.py`) + Projects tab form controls (`gui/app.py`) + thread through `controller.py`.
  2. Extend `WorktreeVerifier` (`pipeline/verifier.py`) with `runner: str = "pytest"`, `verify_cmd: str = ""`, and `cargo_target_dir: str = ""`:
     - `runner == "pytest"`: unchanged existing behavior (strict `rc == 1` RED, `rc == 0` GREEN/SUITE).
     - `runner == "cargo"`: runs `cargo test` with `target_tests` args (or custom `verify_cmd` if given), forwards `CARGO_TARGET_DIR` (added to Landlock `rw` paths if configured), accepts non-zero (excluding timeout) as RED and `0` as GREEN/SUITE.
     - `runner == "custom"`: runs `shlex.split(verify_cmd)` (never `shell=True`, Landlock-wrapped), requires non-zero (not timeout) on Gate 1 RED and `0` on Gate 2 GREEN + Gate 3 SUITE.
  3. In `PatchPipeline.diagnose()`: run `scan_test_code()` when `self.verifier.runner == "pytest"`, skip Python AST scan for non-Python runners.
  4. In `PatchPipeline.apply()`: if `(self.repo / ".factory" / "tick.lock").exists()`, probe non-blocking `fcntl.flock(fd, LOCK_EX | LOCK_NB)` (POSIX); if `BlockingIOError`, raise `PipelineError("refusing to apply: .factory/tick.lock is held by an active software_factory tick")`. Release immediately in `finally:`.
  5. Update `README.md` briefly with the runner options and `.factory/tick.lock` coordination guard.
  6. Run `uv run pytest -q` — all tests pass.
- **stage-3:** Write `.factory/receipts/r14_pluggable_runner_tick_lock.md`, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (`fcntl`, `shlex`, `subprocess`, no third-party deps, no `shell=True`).
- Keep `runner="pytest"` default behavior 100% backward-compatible with all existing tests.
- Public repo hygiene: NEVER write absolute `/home/<user>/...` paths in code, tests, or receipt fences — run receipt commands directly from the repo root.

## Measured state (do not re-derive)
- `r10`–`r12` landed (`62a36cc`, `388 passed`); `r13` is `OPEN` ahead of `r14`.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r14: Pluggable Verifier Runner + .factory/tick.lock Apply Guard

## What PASS proves
<one paragraph with measured counts: two-state tick.lock held->refused and released->applied proof, custom runner RED/GREEN/SUITE + vacuous-RED rejection, non-Python AST skip with pytest AST ban preserved, cargo env + Landlock rw wiring, ProjectProfile backward-compat round-trip, full pytest suite count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_runner_and_tick_lock.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Unit tests verify cargo command construction, `CARGO_TARGET_DIR` Landlock rw plumbing, and live custom-runner execution without downloading crates or building a full external Rust workspace in CI.
```
