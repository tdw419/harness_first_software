# TICKET — <id>: <title>

## Section 0: Horizon Coherence (scheduled vs measured)
- **What was scheduled:** <original roadmap intent for this slot>
- **What the silicon measured:** <quote the stop-hatch tuple from the prior
  receipt: pc / scause / stval / named root cause — or 'benign landing'>
- **Divergence check:**
  - [ ] ALIGNED — this ticket solves the measured wall
  - [ ] RE-BASELINED — the measured wall supersedes the old draft; ticket
        rewritten to solve reality (cite the receipt)

## Charter
<roadmap / ladder file this ticket serves, with pointers>

## Goal
<smallest measurable outcome — one sentence>

## Stages (probe → RED → GREEN → receipt)
- stage-0 (disruption 0): measure/probe only, no code.
- stage-1 RED: prove the verification gate FAILS on the unfixed state
  (anti-tautology: a gate that cannot fail on the broken state proves
  nothing — two-state gates assert non-zero activity BEFORE teardown,
  input gates prove >=3 distinct hashes, pixel proofs sample rendered
  output — mapped is not rendered).
- stage-2 GREEN: implement; gate passes on the real target (not just a mirror).
- stage-3: receipt + queue_state update + commit.

## Constraints
- Lane rules apply (see queue_state.json). Add ticket-specific ones here.

## Measured state (do not re-derive)
- <baselines the ticket author already measured>

## Receipt skeleton (first-pass format — fill on landing)
Copy this skeleton to the receipt path at landing; replace every <...> and
delete nothing. The mechanical adjudicator re-runs each fenced command
verbatim and diffs the claimed output — a format failure costs a full
remediation round, so emit this shape on the FIRST attempt.

# RECEIPT — <rung_id>: <title>

## What PASS proves
<one paragraph: the invariant that now holds, with measured numbers —
affirmative invariants only: state that MUST hold, observed in two states
(before/after) or across >=3 distinct inputs; never "no error occurred">

## Commands and outputs (paired in the same fence)
```bash
cd <repo-relative-dir>      # REQUIRED: every non-repo-root fence begins with an explicit cd
<command>                   # exactly as the adjudicator will re-run it
<actual output>             # paste REAL output only; append rc=<n> for RED-by-design legs
```

## What this does NOT prove (proof-limiting section — required)
- <named limits>
