# TICKET — r4b: Fix Landlock ABI struct packing to unlock full RW+RO+TCP+Scopes confinement

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** Full Landlock kernel isolation (`landlock_fs_tcp`: rw allowlist, ro allowlist, TCP bind/connect denial, ABI>=6 scopes) on hosts where AppArmor blocks unprivileged user namespaces.
- **What the silicon measured:** Commit `4df2e65` (`r4`) landed with a degraded `read_only` fallback after observing `EBADF`/`EINVAL` on non-`0x4` access bits and non-`3/4` fd slots. Direct ctypes inspection of `src/harness_first/common/_landlock_exec.py` revealed four ABI bugs in the shim itself — not kernel limitations:
  1. `_pack_rule` packs `struct.pack("i4xQ", parent_fd, access)` (reversed fields), whereas `<linux/landlock.h>` defines `struct landlock_path_beneath_attr { __u64 allowed_access; __s32 parent_fd; } __attribute__((packed))` → `struct.pack("<Qi", access, parent_fd)` (12 bytes). Because the two fields were swapped, `add_rule` only succeeded by coincidence when `parent_fd == 4` and `access == 0x4` (`READ_FILE`).
  2. `LL_CREATE_RULESET_VERSION` is `1 << 1` (`LANDLOCK_CREATE_RULESET_ERRATA`, returning `0xf` / 15) instead of `1 << 0` (`LANDLOCK_CREATE_RULESET_VERSION`, returning `8` on this kernel).
  3. `_pack_attrs` omits middle zero fields, shifting `scopes` into `handled_access_net` when `net == 0`. Using fixed ABI-gated packing (`<Q` for ABI<4, `<QQ` for ABI 4–5, `<QQQ` for ABI>=6) allows `fs + net + scopes` in one single ruleset.
  4. `with_net = tier == "read_only_net"` accidentally turned TCP denial off when `tier == "full"`.
- **Divergence check:**
  - [x] RE-BASELINED — live probe with `<Qi` and `1 << 0` proved full RW+RO+TCP+scopes confinement (`rc=0`, write-escape denied with `EACCES`, TCP connect denied with `EACCES`) on this exact kernel.

## Charter
`README.md` (Isolation boundary — honest statement) and `src/harness_first/common/isolation.py` / `_landlock_exec.py`.

## Goal
Fix the four Landlock ABI bugs in `src/harness_first/common/_landlock_exec.py` so `full` mode (write confinement + read allowlist + TCP bind/connect denial + ABI>=6 scopes) enforces cleanly on Linux kernels with Landlock, remove the dead `dup2` fd-slot/close-stray-fds hacks, and prove write-escape denial with a live two-state test.

## Stages (probe → RED → GREEN → receipt)
- **stage-0 (disruption 0):** Run `uv run pytest tests/test_isolation_landlock.py -q` and inspect current `caps` / `net_isolation` reported on HEAD (`4df2e65`).
- **stage-1 RED:** Add a live test in `tests/test_isolation_landlock.py` (skipped if Landlock unavailable) asserting:
  1. Writing inside an allowed `rw` temp dir succeeds (non-zero pre-condition / positive leg), AND
  2. Writing outside allowed `rw` dirs (e.g., to a sibling temp path under a `ro`-only tree) raises `PermissionError` (`EACCES`) inside the Landlock shim, AND
  3. Reported ABI is the real version (not errata `15`), `mode == "full"`, and `net is True` when `allow_net=False`.
  Run the new test on HEAD and record it **FAILING (RED)** (currently degraded `read_only` permits outside writes).
- **stage-2 GREEN:**
  1. Fix `_pack_rule` to `struct.pack("<Qi", access, parent_fd)`.
  2. Fix `LL_CREATE_RULESET_VERSION = 1 << 0`.
  3. Fix `_pack_attrs` to fixed-offset ABI-gated struct packing (`<Q` / `<QQ` / `<QQQ`) so fs + net + scopes compose cleanly in one ruleset (keep graceful fallback if scopes or net are unsupported on older ABIs).
  4. Ensure `full` tier enables TCP denial whenever `spec.get("net", True)` and `abi >= 4`.
  5. Remove the dead `_force_fd(3/4)` and `_close_stray_fds()` workarounds and update stale "kernel quirk" comments in `_landlock_exec.py`, `isolation.py`, and `README.md`.
  6. Run `uv run pytest -q` — all existing + new tests must pass (including `test_verifier.py` and `test_isolation_landlock.py`).
- **stage-3:** Write `.factory/receipts/r4b_landlock_abi_fix.md` using the receipt skeleton below, update `.factory/queue_state.json` (`status=LANDED`, real commit SHA), and commit strictly by explicit paths.

## Constraints
- Stdlib-only core (`src/harness_first/`).
- No `preexec_fn` (keep the thread-safe child exec shim design).
- Preserve honest reporting on hosts without Landlock or with older ABIs (<4 / <6); tests skip cleanly if Landlock is absent.
- Public repo hygiene: zero private user paths (`/home/<user>/...`) or private project names in code, tests, or receipts.
- Note: `r1`–`r4` are already landed on HEAD `4df2e65`; do not duplicate prior rungs.

## Measured state (do not re-derive)
- Baseline HEAD: `4df2e65`, `uv run pytest -q` → `309 passed`.
- Host kernel supports Landlock ABI `8` (`errata=0xf`), full `fs_all=0xffff` + `net=0x3` + `scopes=0x3` accepted in one `landlock_create_ruleset` call.

## Receipt skeleton (first-pass format — fill on landing)
```markdown
# RECEIPT — r4b: Fix Landlock ABI struct packing to unlock full RW+RO+TCP+Scopes confinement

## What PASS proves
<one paragraph with measured numbers: positive rw write succeeded, negative out-of-rw write denied EACCES, TCP connect denied EACCES, real ABI reported, full pytest suite count>

## Commands and outputs (paired in the same fence)
```bash
uv run pytest tests/test_isolation_landlock.py -q
<actual output>
```

```bash
uv run pytest -q
<actual output>
```

## What this does NOT prove (proof-limiting section — required)
- Landlock ABI v4+ denies TCP bind/connect, NOT UDP/ICMP/raw sockets (honestly labeled `landlock_fs_tcp`, not full network namespace).
- Read allowlist defaults to `ro=["/"]` for verifier pytest compatibility, so host read secrecy relies on DAC unless callers pass narrowed `ro` lists.
```
