"""Score geos-reasoner zero-shot on the map-tile corpus via the trained CHECK SYS.

Uses ``harness_first.pipeline.ollama_judge.make_ollama_judge`` (canonical
phrasing, CHECK-then-verdict format, strict last-line parse, temperature 0) —
per the grading law, never bare prompting.

Splits:
- ``map_eval_real.jsonl`` (in-grammar): each side's oracle state is rendered by
  the judge adapter exactly as the Front Door would render it in deployment.
- ``map_eval_real_grammar_shift.jsonl`` (held-out families): the record's own
  prompt (imperative_audit / nested_clause) is sent verbatim with the same
  system prompt, measuring strict grammar shift on real geometry.
"""
from __future__ import annotations

import argparse
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from harness_first.pipeline.ollama_judge import SYSTEM_PROMPT, make_ollama_judge, parse_verdict


def _ask_raw(model: str, host: str, prompt: str, timeout_s: float) -> str:
    body = json.dumps(
        {
            "model": model,
            "prompt": prompt,
            "system": SYSTEM_PROMPT,
            "stream": False,
            "options": {"temperature": 0, "num_predict": 160},
        }
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{host.rstrip('/')}/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    response = payload.get("response")
    if not isinstance(response, str):
        raise RuntimeError("ollama response missing 'response' string field")
    return response


def _score_records(
    rows: list[dict[str, Any]],
    grammar_shift: bool,
    model: str,
    host: str,
    timeout_s: float,
) -> dict[str, Any]:
    judge_fn = None if grammar_shift else make_ollama_judge(model=model, host=host, timeout_s=timeout_s)
    per_law: dict[str, dict[str, int]] = {}
    totals = {"correct": 0, "wrong": 0, "parse_error": 0}
    per_record: list[dict[str, Any]] = []
    flips = {"strict_ok": 0, "strict_broken": 0, "skipped": 0}
    for rec in rows:
        law = rec["ext"]["x-law"]
        bucket = per_law.setdefault(law, {"correct": 0, "wrong": 0, "parse_error": 0})
        verdicts: dict[str, str] = {}
        for side_key, state_key in (("original", "x-orig-state"), ("perturbed", "x-pert-state")):
            expected = rec[side_key]["answer"]
            prompt = (
                rec[side_key]["prompt"]
                if grammar_shift
                else None
            )
            try:
                if grammar_shift:
                    text = _ask_raw(model, host, prompt or "", timeout_s)
                    verdict = parse_verdict(text)
                else:
                    verdict = judge_fn(json.loads(rec["ext"][state_key]))  # type: ignore[misc]
            except (ValueError, RuntimeError):
                bucket["parse_error"] += 1
                totals["parse_error"] += 1
                continue
            verdicts[side_key] = verdict
            if verdict == expected:
                bucket["correct"] += 1
                totals["correct"] += 1
            else:
                bucket["wrong"] += 1
                totals["wrong"] += 1
        # Strict pair-flip gating: a record only counts if BOTH sides are right
        # (flip records must flip True->False exactly; hold records must hold).
        if len(verdicts) == 2:
            ok = all(verdicts[s] == rec[s]["answer"] for s in ("original", "perturbed"))
            flips["strict_ok" if ok else "strict_broken"] += 1
        else:
            flips["skipped"] += 1
        per_record.append(
            {
                "pair_id": rec["pair_id"],
                "law": law,
                "expected_behavior": rec["expected_behavior"],
                "expected": {s: rec[s]["answer"] for s in ("original", "perturbed")},
                "verdicts": verdicts,
                "strict_pair_ok": len(verdicts) == 2 and all(
                    verdicts[s] == rec[s]["answer"] for s in ("original", "perturbed")
                ),
            }
        )
    return {"per_law": per_law, "totals": totals, "strict_flips": flips, "per_record": per_record}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--corpus", type=Path, default=Path("data/map_tile_corpus_v1"))
    ap.add_argument("--model", default="geos-reasoner-v0")
    ap.add_argument("--host", default="http://127.0.0.1:11434")
    ap.add_argument("--timeout-s", type=float, default=60.0)
    args = ap.parse_args()

    results: dict[str, Any] = {"model": args.model}
    plan = [
        ("in_grammar", "map_eval_real.jsonl", False),
        ("grammar_shift", "map_eval_real_grammar_shift.jsonl", True),
    ]
    synth_path = args.corpus / "map_eval_synth.jsonl"
    if synth_path.is_file():
        plan.append(("synth_eval", "map_eval_synth.jsonl", True))
    for name, fname, gs in plan:
        path = args.corpus / fname
        rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
        print(f"scoring {name}: {len(rows)} records x 2 sides ...", flush=True)
        results[name] = _score_records(rows, gs, args.model, args.host, args.timeout_s)
        t = results[name]["totals"]
        n = t["correct"] + t["wrong"]
        print(f"  {name}: {t['correct']}/{n} correct ({(t['correct'] / n if n else 0):.1%}), "
              f"parse_errors={t['parse_error']}", flush=True)

    out = args.corpus / (
        "v0_zero_shot_scores.json" if args.model == "geos-reasoner-v0" else f"{args.model}_scores.json"
    )
    out.write_text(json.dumps(results, indent=2, sort_keys=True), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
