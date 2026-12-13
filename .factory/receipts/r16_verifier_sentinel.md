# RECEIPT — r16: Out-of-Band Pytest Session Sentinel (Anti-os._exit Cheat Gate)

## What PASS proves

Every `runner="pytest"` gate in `WorktreeVerifier` now requires BOTH the
expected OS exit code AND a per-run random nonce (`secrets.token_hex(16)`)
written by a standalone host plugin from `pytest_sessionfinish` — a hook
that fires only if pytest actually collected >= 1 test and reached its own
verdict. Measured: a patch that smuggles `os._exit(0)` into the module
under test reaches GREEN with OS rc==0 and is REJECTED ("sentinel missing
(premature exit / os._exit cheat suspected)") — Gate 2's early-return now
keys on the sentinel too, so rc==0 with a dead session can no longer buy
GREEN or SUITE. A repro that fires `os._exit(1)` mid-test forges OS rc==1
and is REJECTED at Gate 1 RED. Zero-collected sessions (pytest rc 5) write
neither polarity. The nonce token/path/polarity are POPPED from os.environ
inside `pytest_configure` — verified absent from `os.environ` inside test
code (env dump probe) — so forging from env scraping is impossible. A
genuine bugfix proposal passes RED/GREEN/SUITE with all three sentinels
written and token-exact. The plugin stages per-run as a UNIQUE top-level
module `hfs_sentinel_plugin.py` in a host temp dir appended to PYTHONPATH,
so a foreign target-repo `.venv` without `harness_first` installed still
imports it (proven by a subprocess import probe with ONLY the staging dir
on PYTHONPATH); the unique name also prevents the stage from shadowing the
real `harness_first` install that the Landlock shim needs
(`-m harness_first.common._landlock_exec`). Full suite: 472 passed,
0 failed (baseline 439 at caf724a + 28 intervening + 5 new sentinel legs).
RED-first: all 5 legs failed pre-implementation (commit 645c2fb — cheat
proposals PASSED both gates, proving the bypass was real).

## Commands and outputs (paired in the same fence)

```bash
uv run pytest tests/test_verifier_sentinel.py -q
```

```text
.....                                                                    [100%]
5 passed in 1.40s
```

```bash
uv run pytest -q
```

```text
........................................................................ [ 15%]
........................................................................ [ 30%]
........................................................................ [ 45%]
........................................................................ [ 61%]
........................................................................ [ 76%]
........................................................................ [ 91%]
........................................................................ [100%]
472 passed in 42.27s
```

## What this does NOT prove (proof-limiting section — required)

- Closes premature-exit (`os._exit`) spoofing for `runner="pytest"` only;
  the `cargo` and `custom` runners (r14) rely on their own runner exit
  codes and Landlock confinement rather than a pytest plugin hook.
- An adversary running inside the same Python process that deliberately
  reflects over `sys.modules` to locate the loaded plugin's private
  globals (`hfs_sentinel_plugin._SENTINEL_TOKEN`) could forge a nonce
  file if it can also write to the sentinel dir under Landlock — outside
  the scope of an in-process pytest hook; residual risk is covered by
  Landlock confinement (sentinel dir is the only extra rw entry, swept
  per run) and human Apply review.
- The nonce proves pytest reached `pytest_sessionfinish` with the right
  verdict; it does not prove the patched code is correct beyond what the
  tests assert (a weak/vacuous-but-failing repro still passes RED, as
  before — that is Gate 1's existing rc==1 contract, unchanged).
- The RED-cheat leg constructs `Proposal` objects directly, bypassing
  `scan_test_code` (which already bans `_exit()` in repro test code at
  parse time). The two layers were not tested composed at parse+runtime
  in one leg; layer 1's parse-time ban is covered by r14's
  `test_pytest_runner_keeps_ast_reward_hack_ban`.
