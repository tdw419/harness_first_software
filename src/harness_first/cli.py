"""Headless JSON gate — the outer-orchestrator entrypoint (Option B).

Outer agents (Hermes, Antigravity, cron, CI) sit ABOVE harness_first
through this thin stdin/JSON boundary: they keep their skills, memory
and scheduling, while every proposal still passes the same three-gate
judge and nothing lands without proof. The retry loop is model-agnostic
and lives inside harness_first — no orchestrator coupling.

Usage (stdin JSON in, JSON out, exit 0 only when the gates passed):

    echo '{"repo": "/path/to/repo",
           "symptom": "add() subtracts",
           "suspects": ["calc.py"],
           "max_attempts": 3,
           "timeout_s": 120}' | harness-first-judge

Generator comes from the environment, exactly like the GUI:
HFS_LLM_URL / HFS_LLM_KEY / HFS_LLM_MODEL, or HFS_LLM_COMMAND for an
installed agent CLI (e.g. "hermes -z {prompt}").

    echo '{"repo": "/path/to/repo",
           "proposal": "```test ...``` \\n ```patch ...```"}' \
        | harness-first-judge     # model-agnostic: judge a pasted proposal

Output keys: ok, cancelled, error, generator, attempts, scope,
failed_gate, proof_summary, corpus_ref, patch_diff, test_code.
"""
from __future__ import annotations

import argparse
import json
import sys

from .gui import controller


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="harness-first-judge",
        description="Judge a bug-fix proposal through the three-gate "
                    "worktree verifier. Reads JSON on stdin, writes JSON "
                    "to stdout. Exit 0 iff the gates passed.")
    ap.add_argument("--max-attempts", type=int, default=1,
                    help="generator retry budget when a 'symptom' is "
                         "given; each retry feeds the gate proof back "
                         "into the prompt (default: 1 = one shot)")
    args = ap.parse_args(argv)

    try:
        req = json.loads(sys.stdin.read() or "{}")
    except json.JSONDecodeError as exc:
        print(json.dumps({"ok": False, "error": f"bad input JSON: {exc}"}))
        return 2

    repo = req.get("repo", ".")
    try:
        timeout_s = float(req.get("timeout_s", 120))
    except (TypeError, ValueError):
        print(json.dumps({"ok": False, "error": "bad timeout_s"}))
        return 2
    proposal = req.get("proposal")

    if proposal:
        outcome = controller.diagnose_from_proposal(
            repo, proposal, timeout_s=timeout_s)
    else:
        symptom = req.get("symptom", "")
        if not symptom:
            print(json.dumps({"ok": False,
                              "error": "need 'proposal' or 'symptom'"}))
            return 2
        outcome = controller.diagnose_with_retry(
            repo, symptom,
            suspect_modules=req.get("suspects", []) or [],
            timeout_s=timeout_s,
            max_attempts=max(1, args.max_attempts))

    card = outcome.card
    out = {
        "ok": outcome.ok,
        "cancelled": outcome.cancelled,
        "error": outcome.error,
        "generator": outcome.generator,
        "attempts": outcome.attempts,
        "scope": card.scope.value if card else "",
        "failed_gate": card.verification.failed_gate if card else "",
        "proof_summary": card.verification.proof_summary() if card else "",
        "corpus_ref": outcome.corpus_ref,
        "patch_diff": card.proposal.patch_diff if card else "",
        "test_code": card.proposal.test_code if card else "",
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if outcome.ok else 1


if __name__ == "__main__":
    sys.exit(main())
