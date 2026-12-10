# RECEIPT — r4b: Fix Landlock ABI struct packing to unlock full RW+RO+TCP+Scopes confinement

## What PASS proves
Fixing the four ABI bugs in `src/harness_first/common/_landlock_exec.py` (`struct.pack("<Qi", access, parent_fd)` for `landlock_path_beneath_attr`, `LANDLOCK_CREATE_RULESET_VERSION = 1 << 0`, fixed ABI-gated `<Q`/`<QQ`/`<QQQ` single-ruleset packing for fs+net+scopes, and honoring `net` on the `full` tier) plus masking non-directory rule fds to `_FS_FILE_ONLY` and allowing `/dev/null` writes upgrades the Landlock isolation shim from degraded `read_only` to genuine **`full`** kernel confinement (`{'mode': 'full', 'net': True, 'abi': 8, 'scopes': True}`). Two-state live tests prove writes inside the `rw` allowlist succeed while writes outside it fail with `PermissionError` (`EACCES`), `/dev/null` bit-bucket writes succeed for `pytest >= 9` without opening real host write paths, outbound TCP connect/bind fails with `EACCES`, and all 312 tests in the repository pass under full Landlock confinement (11/11 in `tests/test_isolation_landlock.py`, 312/312 full suite).

## Commands and outputs (paired in the same fence)
```bash
uv run python -c "from harness_first.common import isolation; print(isolation.landlock_caps())"
{'mode': 'full', 'net': True, 'abi': 8, 'scopes': True}
```

```bash
uv run pytest tests/test_isolation_landlock.py -q
...........                                                              [100%]
11 passed in 0.37s
```

```bash
uv run pytest -q
........................................................................ [ 23%]
........................................................................ [ 46%]
........................................................................ [ 69%]
........................................................................ [ 92%]
........................                                                 [100%]
312 passed in 22.76s
```

## What this does NOT prove (proof-limiting section — required)
- Landlock ABI v4+ denies TCP bind/connect, NOT UDP/ICMP/raw sockets (honestly labeled `landlock_fs_tcp`, not full network namespace).
- Read allowlist defaults to `ro=["/"]` for verifier pytest compatibility, so host read secrecy relies on DAC unless callers pass narrowed `ro` lists.
- Non-Linux hosts and kernels without Landlock skip the live enforcement tests cleanly and fall back down the isolation ladder.
