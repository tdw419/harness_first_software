# Lane tick — {lane} — rung {rung_id}{resuming}

You are the builder for this lane tick. Repository: {repo}
{resuming_note}
## Ticket
{ticket_body}

## Lane rules (binding)
{rules}

## Builder contract
- Claim the rung FIRST: set status=IN_PROGRESS, claimed_by, claimed_at in
  .factory/queue_state.json (or via `factory ticket set {rung_id} --status IN_PROGRESS --claimed-by <agent>`),
  IN THE SAME COMMIT as your first work commit.
- COMMIT PER SUB-STEP: commit each finished sub-step as it completes; keep the tree clean between logical units.
- COMMIT SCOPE: enumerate exact paths per commit; stage strictly by explicit filename.
- ANTI-TAUTOLOGY LAW (12-08 retro CUT 4; the 0==0 class that let a residue
  test pass while the callback never ran):
  - TWO-STATE GATES: every stop/cleanup/invariance test asserts NON-ZERO
    activity BEFORE teardown (the resource exists, the callback fired, the
    counter advanced) and the target state AFTER. An assertion that passes
    on an untouched system is a tautology — make it RED first.
  - DISTINCT-INPUT GATES: keyboard/input/enum gates prove >=3 DISTINCT
    hashes (or outputs) for distinct inputs before asserting equality or
    classification behavior — identical-output-for-all-inputs is a broken
    reader, not a pass.
  - MAPPED IS NOT RENDERED: pixel/visual proofs sample rendered output
    (GPU-RAM readback, framebuffer capture, pixel hash) — never a
    map/attach-success boolean.
- RED-first: prove the verification gate can fail before trusting GREEN.
- Write the receipt at {receipt_path}: commands and outputs PAIRED in the
  same fence, with exact section headings `## What PASS proves` and
  `## What this does NOT prove` (follow .factory/receipts/_TEMPLATE.md).
- RECEIPT FENCES: every command fence executing outside the repository root
  begins with an explicit `cd <path>`; each fence runs verbatim from the
  repository root.
- Land the rung in queue_state.json: status=LANDED, landed_at, and
  commit=<the real sha> (or `factory ticket set {rung_id} --status LANDED --commit <sha>`).
  NEVER the prose "this commit".
- End the tick with a commit even if only decisions landed (infra_notes).

## Harvest discipline (long evidence legs)
- Estimate every evidence leg (gate rerun, baseline suite, live boot) against
  your REMAINING budget. A leg that may outlive the budget must NOT run
  synchronously in this session: launch it detached and durable, e.g.
      systemd-run --user --unit={rung_id}_harvest --collect bash <script>
  with the script writing each leg's log under .factory/runs/{rung_id}/ and
  appending an end marker line (e.g. EXIT_LEG=0) to the log when the leg
  finishes. Detached units survive this session's teardown; session children
  do not.
- BEFORE ending the turn, write .factory/runs/{rung_id}/HARVEST.md recording
  the unit name, log paths, expected durations, and completion markers, and
  COMMIT it. That commit satisfies the end-of-tick commit rule: a pending
  detached leg is progress, not empty work.
- If .factory/runs/{rung_id}/HARVEST.md or per-leg logs already exist from a
  prior dispatch, HARVEST FIRST: read the logs for completion markers and
  reuse GREEN results verbatim — rerun only missing or incomplete legs.
  Re-running a proven pass burns a full builder budget re-deriving evidence
  that already exists.
- FAIL FAST on the rung's OWN gate: if a battery leg for THIS rung's gate
  ends RED (rc != expected), the remaining sibling regression legs are moot
  — they measure a tree you are about to change. Finish the current leg,
  write the exact failing test names + panic lines + your diagnosis into
  the battery log and HARVEST.md, emit BATTERY_END with the RED status,
  and end the turn; the next dispatch repairs and re-runs the gate. Do not
  spend hours of battery time on gates the repair invalidates.
- PRE-FLIGHT before any detached battery (measured 2026-12-01: two
  ~70-minute GPU legs burned on compile breaks and test-assertion typos a
  seconds-cheap check would have caught): run synchronously, BEFORE
  systemd-run — (a) compile/collect only: `cargo test --no-run` for the
  gate target (Rust lanes) or `python3 -m pytest --collect-only -q`
  (Python lanes); (b) any fast pure-CPU unit checks covering the gate's
  test helpers and pure state transitions (keystream counting, map/set
  mutations — everything that does not need the GPU loop). If either
  fails, fix and re-check first; never launch a battery into a tree that
  does not compile.
- BATTERY DEATH TRAP: the battery script MUST self-report its own death.
  Install at the top of the script:
      trap 'echo "BATTERY_END killed $(date +%FT%T%z)" >> <battery log>' EXIT TERM INT
  so an OOM, segfault, or external kill still writes the end marker — a
  unit that vanishes without BATTERY_END otherwise reads as "in flight"
  and suppresses the lane's resume ticks until the staleness cap.
{harvest_note}