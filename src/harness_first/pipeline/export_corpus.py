"""Audited distillation dataset exporter — corpus.jsonl -> SFT + DPO splits.

Turns the append-only training corpus (pipeline.corpus) into local-model
fine-tuning datasets:

  sft.jsonl    one {"prompt", "completion", "applied", "generator",
               "scope"} row per unique accepted proposal; `applied`
               markers ({"event": "applied", "ref": ...}) resolve onto
               the referenced proposal; identical (prompt, completion)
               pairs deduplicate with the applied flag OR-propagated.
  dpo.jsonl    one {"prompt", "chosen", "rejected", "failed_gate"}
               triple per task where BOTH a gate-passed and a
               gate-failed attempt share the same receipt; unpaired
               tasks are omitted.
  summary.json export metrics: record counts, dedup removals,
               scrubbed_count (fields changed by the redaction audit)
               and parse_warnings (malformed/blank JSONL lines skipped).

Every exported string field passes receipt.scrub_text() — home paths,
Bearer tokens, URL credentials and API-key prefixes never reach the
training files. All outputs are chmod 0600: prompts embed scoped repo
source. Stdlib-only (json, hashlib, argparse, os, pathlib).
"""
from __future__ import annotations

import argparse
import json
import os
from dataclasses import dataclass, field, fields
from pathlib import Path

from .corpus import corpus_paths
from .receipt import scrub_text

SFT_NAME = "sft.jsonl"
DPO_NAME = "dpo.jsonl"
SUMMARY_NAME = "summary.json"


@dataclass
class ExportSummary:
    sft_records: int = 0
    dedup_removed: int = 0
    applied_records: int = 0
    dpo_pairs: int = 0
    dpo_unpaired: int = 0
    scrubbed_count: int = 0
    parse_warnings: int = 0
    applied_only: bool = False


def _read_jsonl(path: Path, warnings_out: list[int]) -> list[dict]:
    """Parse a JSONL file; malformed and blank lines are skipped and
    counted (warnings_out[0] += n) rather than crashing the export."""
    bad = 0
    records: list[dict] = []
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return records
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            bad += 1
            continue
        try:
            rec = json.loads(stripped)
        except ValueError:
            bad += 1
            continue
        if isinstance(rec, dict):
            records.append(rec)
        else:
            bad += 1
    warnings_out[0] += bad
    return records


def _scrub(value: str, counter: list[int]) -> str:
    out = scrub_text(value)
    if out != value:
        counter[0] += 1
    return out


def _pair_key(rec: dict) -> str:
    receipt = rec.get("receipt")
    if receipt is None:
        return "prompt::" + str(rec.get("prompt", ""))
    return "receipt::" + json.dumps(receipt, sort_keys=True, default=str)


def _build_sft(proposals: list[dict], applied_refs: set[str],
               scrubbed: list[int], applied_only: bool
               ) -> tuple[list[dict], int, int]:
    """Unique (prompt, completion) rows; last-writer-wins dedup with the
    applied flag OR-propagated across duplicates."""
    rows: dict[tuple[str, str], dict] = {}
    applied_flag: dict[tuple[str, str], bool] = {}
    for rec in proposals:
        prompt = str(rec.get("prompt", ""))
        completion = str(rec.get("patch_diff", ""))
        key = (prompt, completion)
        is_applied = rec.get("timestamp") in applied_refs
        if key in rows:
            applied_flag[key] = applied_flag.get(key, False) or is_applied
            continue
        rows[key] = {
            "generator": str(rec.get("generator", "unknown")),
            "scope": str(rec.get("scope", "unknown")),
        }
        applied_flag[key] = is_applied
    out = []
    for (prompt, completion), base in rows.items():
        is_applied = applied_flag[(prompt, completion)]
        if applied_only and not is_applied:
            continue
        out.append({
            "prompt": _scrub(prompt, scrubbed),
            "completion": _scrub(completion, scrubbed),
            "applied": is_applied,
            "generator": _scrub(base["generator"], scrubbed),
            "scope": _scrub(base["scope"], scrubbed),
        })
    dedup_removed = len(proposals) - len(rows)
    return out, dedup_removed, sum(1 for r in out if r["applied"])


def _build_dpo(accepted: list[dict], rejected: list[dict],
               scrubbed: list[int]) -> tuple[list[dict], int]:
    """Accepted + rejected attempts sharing a receipt (or, for receipts
    that never captured, the same prompt) pair into preference triples."""
    rej_by_key: dict[str, dict] = {}
    for rec in rejected:
        rej_by_key.setdefault(_pair_key(rec), rec)
    out: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    unpaired = 0
    used: set[str] = set()
    for rec in accepted:
        key = _pair_key(rec)
        bad = rej_by_key.get(key)
        if bad is None:
            continue
        prompt = str(rec.get("prompt", bad.get("prompt", "")))
        chosen = str(rec.get("patch_diff", ""))
        failed = bad.get("patch_diff", "")
        trip = (prompt, chosen, str(failed))
        if trip in seen:
            continue
        seen.add(trip)
        used.add(key)
        out.append({
            "prompt": _scrub(prompt, scrubbed),
            "chosen": _scrub(chosen, scrubbed),
            "rejected": _scrub(str(failed), scrubbed),
            "failed_gate": _scrub(str(bad.get("failed_gate") or "unknown"),
                                  scrubbed),
        })
    unpaired = len(set(rej_by_key) - used)
    return out, unpaired


def export_dataset(accepted_path: Path | str, rejected_path: Path | str,
                   out_dir: Path | str, *, applied_only: bool = False
                   ) -> ExportSummary:
    """Export deduplicated, secret-audited SFT and DPO splits plus a
    summary from the corpus JSONL pair. All outputs are chmod 0600."""
    accepted_path = Path(accepted_path)
    rejected_path = Path(rejected_path)
    out_dir = Path(out_dir)
    warnings: list[int] = [0]
    accepted = _read_jsonl(accepted_path, warnings)
    rejected = _read_jsonl(rejected_path, warnings)

    proposals = [r for r in accepted if "event" not in r]
    applied_refs = {r["ref"] for r in accepted
                    if r.get("event") == "applied" and r.get("ref")}

    scrubbed: list[int] = [0]
    sft_rows, dedup_removed, applied_records = _build_sft(
        proposals, applied_refs, scrubbed, applied_only)
    dpo_rows, unpaired = _build_dpo(proposals, rejected, scrubbed)

    summary = ExportSummary(
        sft_records=len(sft_rows),
        dedup_removed=max(dedup_removed, 0),
        applied_records=applied_records,
        dpo_pairs=len(dpo_rows),
        dpo_unpaired=unpaired,
        scrubbed_count=scrubbed[0],
        parse_warnings=warnings[0],
        applied_only=applied_only,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    payloads = {
        SFT_NAME: "\n".join(json.dumps(r, ensure_ascii=False)
                            for r in sft_rows) + ("\n" if sft_rows else ""),
        DPO_NAME: "\n".join(json.dumps(r, ensure_ascii=False)
                            for r in dpo_rows) + ("\n" if dpo_rows else ""),
        SUMMARY_NAME: json.dumps(
            {f.name: getattr(summary, f.name) for f in fields(ExportSummary)},
            indent=2) + "\n",
    }
    for name, body in payloads.items():
        path = out_dir / name
        path.write_text(body, encoding="utf-8")
        os.chmod(path, 0o600)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="harness-first-export",
        description="Export deduplicated, secret-audited SFT and DPO "
                    "training splits from the harness corpus.")
    default_acc, default_rej = corpus_paths()
    parser.add_argument("--accepted", type=Path, default=default_acc,
                        help="accepted corpus JSONL (default: %(default)s)")
    parser.add_argument("--rejected", type=Path, default=default_rej,
                        help="rejected corpus JSONL (default: %(default)s)")
    parser.add_argument("--out-dir", type=Path, required=True,
                        help="directory for sft.jsonl / dpo.jsonl / "
                             "summary.json (created, chmod 0600)")
    parser.add_argument("--applied-only", action="store_true",
                        help="restrict the SFT split to human-applied "
                             "patches")
    args = parser.parse_args(argv)
    summary = export_dataset(args.accepted, args.rejected, args.out_dir,
                             applied_only=args.applied_only)
    print(json.dumps({f.name: getattr(summary, f.name)
                      for f in fields(ExportSummary)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
