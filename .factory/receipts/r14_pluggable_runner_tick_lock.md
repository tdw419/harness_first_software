# RECEIPT — r14: Pluggable Verifier Runner + .factory/tick.lock Apply Guard

## What PASS proves
The tick.lock Apply guard is a proven TWO-STATE gate: with a real
`fcntl.LOCK_EX` flock held on `<repo>/.factory/tick.lock` (a second
probe flock verified `BlockingIOError` BEFORE the assertion, so the
lock was demonstrably held), `PatchPipeline.apply(card)` raises
`PipelineError` naming "tick.lock" while HEAD and the tracked working
tree stay byte-identical (`rev-parse` unchanged, `calc.py` bytes
unchanged, `status --porcelain --untracked-files=no` empty); after
release the SAME card lands a clean atomic commit. The custom runner
runs a live RED/GREEN/SUITE cycle (`grep -q 'return a + b' calc.py`:
rc != 0 on buggy HEAD, rc 0 after the patch, rc 0 for SUITE) and
rejects a vacuous RED (`true` exits 0 on HEAD -> failed at "red" with
"vacuous" detail); `runner="custom"` with an empty `verify_cmd` raises
ValueError. The non-Python contract holds: a Rust `#[test]` repro
block (a guaranteed Python SyntaxError) passes through
`PatchPipeline.diagnose()` untouched and is judged only by the gates,
while the pytest runner keeps the full AST reward-hacking ban
(`pytest.skip` repro still rejected with "reward-hacking"). Cargo
wiring is verified by inspection via `WorktreeVerifier._gate_spec()`:
`cargo test <targets>` argv, `CARGO_TARGET_DIR` in the env allowlist
and the target dir in Landlock's rw list when configured, both omitted
when not; a `verify_cmd` overrides the default cargo command.
`ProjectProfile.runner/verify_cmd/cargo_target_dir` round-trip through
`ProjectsStore` and legacy `projects.json` without the new keys loads
with pytest defaults. The pytest runner's existing behavior is
regression-clean: the full suite passes.

## Commands and outputs (paired in the same fence)
RED-first proof (stage-1, on commit 7ef4ef6 before any implementation):
```bash
uv run pytest tests/test_runner_and_tick_lock.py -q
# 11 failed, 2 passed in 0.97s
# FAILED test_tick_lock_held_refuses_then_release_allows,
#        test_custom_runner_red_green_suite,
#        test_custom_runner_refuses_vacuous_red,
#        test_custom_runner_rejects_empty_verify_cmd,
#        test_non_python_repro_skips_ast_scan_but_still_judged,
#        test_cargo_runner_builds_test_command_env_and_landlock_rw,
#        test_cargo_runner_without_target_dir_omits_env_and_rw,
#        test_cargo_verify_cmd_overrides_default_command,
#        test_profile_runner_fields_roundtrip,
#        test_profile_defaults_are_pytest,
#        test_profile_backward_load_without_new_keys
# (the 2 passes are pre-existing behavior: no-lock apply + pytest AST ban)
```

GREEN gate for this rung:
```bash
uv run pytest tests/test_runner_and_tick_lock.py -q
# .............                                                            [100%]
# 13 passed in 1.16s
```

Full regression suite:
```bash
uv run pytest -q
# ........................................................................ [ 17%]
# ........................................................................ [ 34%]
# ........................................................................ [ 52%]
# ........................................................................ [ 69%]
# ........................................................................ [ 86%]
# .......................................................                  [100%]
# 415 passed in 30.53s
```

## What this does NOT prove (proof-limiting section — required)
- Cargo command construction, `CARGO_TARGET_DIR` env forwarding, and
  the Landlock rw plumbing are verified by `_gate_spec()` inspection
  only — no gate actually executed `cargo` against a real Rust
  workspace (no crates downloaded, no live cargo build in CI). A live
  Rust end-to-end (RED/GREEN/SUITE with real compile times) remains
  unproven.
- The tick.lock guard is proven against a same-host flock held by the
  test process; a lock held by an unrelated process on a different
  mount namespace, or a stale lock file nobody holds, follows the same
  code path (exists + non-blocking probe) but was not separately
  exercised.
- `_gate_spec()`-built Landlock confinement for cargo/custom runners
  uses the same `wrap_cmd` ladder as pytest (live-probed in r4b), but
  the r14 tests do not re-probe confinement per runner.
- GUI form controls (`runner` combobox, `verify_cmd`, `cargo_target_dir`
  entries) are wired and pinned by the updated knobs-dict test, but no
  test clicks the new widgets end-to-end in a live Tk session beyond
  the existing projects-tab test's save/select path.
