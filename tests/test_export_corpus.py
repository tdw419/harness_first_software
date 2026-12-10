"""r9: Audited distillation dataset exporter — SFT + DPO splits.

Gates: field extraction + applied-event join, dedup, DPO pairing across
>=3 distinct tasks, redaction audit (scrub_text over every exported
field, scrubbed_count), 0600 output perms, malformed-line resilience,
--applied-only filter, CLI smoke. All stdlib; corpus format comes from
pipeline.corpus (timestamp-prefixed JSONL, applied events by ref).
"""
from __future__ import annotations

import json
import os
import stat

from harness_first.pipeline.export_corpus import export_dataset, main

# a marker secret that scrub_text must neutralize; built at runtime so
# no private path is ever literal in this file
_HOME_MARK = os.path.expanduser("~") + "/private_app/secrets.env"


def _task(i: int, *, receipt: dict, prompt: str, patch: str,
          generator: str = "hermes", scope: str = "repo") -> dict:
    return {
        "generator": generator,
        "suspect_modules": [f"mod_{i}"],
        "receipt": receipt,
        "prompt": prompt,
        "llm_raw": f"raw output {i}",
        "test_code": f"def test_{i}(): pass",
        "patch_diff": patch,
        "scope": scope,
        "ok": True,
        "failed_gate": None,
        "proof_summary": f"proof {i}",
        "net_isolation": True,
    }


def _rejected_of(rec: dict, failed_gate: str) -> dict:
    bad = dict(rec)
    bad["ok"] = False
    bad["failed_gate"] = failed_gate
    bad["patch_diff"] = bad["patch_diff"] + "\n# broken attempt"
    return bad


def _applied_event(ref: str) -> dict:
    return {"event": "applied", "ref": ref}


def _write_jsonl(path, records):
    with path.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec) + "\n")


def _export(tmp_path, accepted_recs, rejected_recs=None, **kw):
    acc = tmp_path / "corpus.jsonl"
    rej = tmp_path / "rejected.jsonl"
    acc.parent.mkdir(parents=True, exist_ok=True)
    _write_jsonl(acc, accepted_recs)
    if rejected_recs is not None:
        _write_jsonl(rej, rejected_recs)
    out = tmp_path / "out"
    return export_dataset(acc, rej, out, **kw), out


def test_sft_extract_and_applied_join(tmp_path):
    """SFT records carry (prompt, completion, applied, generator, scope);
    applied-event markers resolve onto the referenced proposal."""
    t0_stamp = "2026-12-10T00:00:00+00:00"
    t0 = _task(0, receipt={"r": 0}, prompt="p0", patch="fix0")
    t0 = {"timestamp": t0_stamp, **t0}
    t1 = {"timestamp": "2026-12-10T00:00:01+00:00",
          **_task(1, receipt={"r": 1}, prompt="p1", patch="fix1")}
    accepted = [t0, t1, {"timestamp": "2026-12-10T00:00:02+00:00",
                         **_applied_event(t0_stamp)}]
    summary, out = _export(tmp_path, accepted)
    rows = [json.loads(l) for l in (out / "sft.jsonl").read_text().splitlines()]
    assert len(rows) == 2
    by_prompt = {r["prompt"]: r for r in rows}
    assert by_prompt["p0"]["applied"] is True
    assert by_prompt["p1"]["applied"] is False
    assert by_prompt["p0"]["completion"] == "fix0"
    assert by_prompt["p0"]["generator"] == "hermes"
    assert by_prompt["p0"]["scope"] == "repo"
    assert summary.sft_records == 2


def test_sft_dedup_identical_prompt_completion(tmp_path):
    """Distinct-input gate: 3 accepted lines collapse to 2 unique SFT
    rows; an applied marker on the duplicate propagates applied=True."""
    a = {"timestamp": "2026-12-10T00:00:00+00:00",
         **_task(0, receipt={"r": 0}, prompt="dup-prompt", patch="dup-patch")}
    b = {"timestamp": "2026-12-10T00:00:01+00:00",
         **_task(1, receipt={"r": 1}, prompt="dup-prompt", patch="dup-patch")}
    c = {"timestamp": "2026-12-10T00:00:02+00:00",
         **_task(2, receipt={"r": 2}, prompt="other", patch="other-patch")}
    applied = {"timestamp": "2026-12-10T00:00:03+00:00",
               **_applied_event(b["timestamp"])}
    summary, out = _export(tmp_path, [a, b, c, applied])
    rows = [json.loads(l) for l in (out / "sft.jsonl").read_text().splitlines()]
    dups = [r for r in rows if r["prompt"] == "dup-prompt"]
    assert len(dups) == 1                      # deduplicated
    assert dups[0]["applied"] is True          # marker on dup propagates
    assert summary.sft_records == 2
    assert summary.dedup_removed >= 1


def test_dpo_pairs_across_three_tasks(tmp_path):
    """Accepted + rejected sharing the same receipt pair into
    (prompt, chosen, rejected, failed_gate) triples across >=3 distinct
    tasks; an unpaired task (accepted only) is omitted cleanly."""
    pairs, rejs, unpaired = [], [], []
    for i in range(3):
        rec = _task(i, receipt={"task": i}, prompt=f"pp{i}", patch=f"good{i}")
        rec = {"timestamp": f"2026-12-10T00:0{i}:00+00:00", **rec}
        pairs.append(rec)
        bad = {"timestamp": f"2026-12-10T00:1{i}:00+00:00",
               **_rejected_of(rec, failed_gate=f"gate{i}")}
        bad["receipt"] = {"task": i}
        rejs.append(bad)
    lonely = {"timestamp": "2026-12-10T00:30:00+00:00",
              **_task(9, receipt={"task": 99}, prompt="solo", patch="solo-fix")}
    rejected_only = {"timestamp": "2026-12-10T00:31:00+00:00",
                     **_rejected_of(_task(8, receipt={"task": 88},
                                          prompt="ro", patch="ro-fix"),
                                    failed_gate="green")}
    summary, out = _export(tmp_path, pairs + [lonely], rejs + [rejected_only])
    rows = [json.loads(l) for l in (out / "dpo.jsonl").read_text().splitlines()]
    assert len(rows) == 3                      # one triple per task
    gates = {r["failed_gate"] for r in rows}
    assert gates == {"gate0", "gate1", "gate2"}  # distinct tasks, not one
    for r in rows:
        assert r["chosen"] and r["rejected"]
        assert r["chosen"] != r["rejected"]
    assert all(r["prompt"] != "solo" for r in rows)  # unpaired omitted
    assert summary.dpo_pairs == 3


def test_redaction_audit_scrubs_every_field_and_counts(tmp_path):
    """scrub_text runs over every exported string field: home paths,
    Bearer tokens, URL credentials, key prefixes -> [REDACTED]/~;
    scrubbed_count reports the number of scrubbed fields."""
    dirty = (f"see {_HOME_MARK} and Authorization: Bearer abc123def.ghi "
             "also https://user:hunter2pw@example.com/x and sk-abcdef123456")
    rec = _task(0, receipt={"r": 0}, prompt=dirty, patch=dirty)
    rec = {"timestamp": "2026-12-10T00:00:00+00:00", **rec}
    summary, out = _export(tmp_path, [rec])
    blob = "".join((out / n).read_text()
                   for n in ("sft.jsonl", "dpo.jsonl", "summary.json"))
    assert _HOME_MARK not in blob
    assert "abc123def" not in blob
    assert "hunter2pw" not in blob
    assert "sk-abcdef123456" not in blob
    assert "[REDACTED]" in blob
    assert summary.scrubbed_count >= 2         # prompt AND completion scrubbed
    clean = _task(1, receipt={"r": 1}, prompt="clean", patch="clean patch")
    clean = {"timestamp": "2026-12-10T00:01:00+00:00", **clean}
    summary2, _ = _export(tmp_path / "c2", [rec, clean])
    assert summary2.scrubbed_count >= 2        # dirty record still counted


def test_output_files_created_0600(tmp_path):
    _, out = _export(tmp_path, [{"timestamp": "2026-12-10T00:00:00+00:00",
                                 **_task(0, receipt={"r": 0}, prompt="p",
                                         patch="d")}])
    for name in ("sft.jsonl", "dpo.jsonl", "summary.json"):
        mode = stat.S_IMODE((out / name).stat().st_mode)
        assert mode == 0o600, name


def test_malformed_and_blank_lines_skipped_with_warning(tmp_path):
    good = {"timestamp": "2026-12-10T00:00:00+00:00",
            **_task(0, receipt={"r": 0}, prompt="p", patch="d")}
    acc = tmp_path / "corpus.jsonl"
    acc.write_text(
        json.dumps(good) + "\n"
        "{not json at all\n"
        "\n"
        "   \n"
        + json.dumps(good) + "\n", encoding="utf-8")
    rej = tmp_path / "rejected.jsonl"
    rej.write_text("oops\x00{\n", encoding="utf-8")
    summary = export_dataset(acc, rej, tmp_path / "out2")
    rows = [json.loads(l) for l in (tmp_path / "out2" / "sft.jsonl")
            .read_text().splitlines()]
    assert len(rows) == 1                      # only the two good lines -> 1
    assert summary.parse_warnings >= 4         # 1 bad + 2 blank + 1 bad rej


def test_applied_only_filters_strictly(tmp_path):
    t0 = {"timestamp": "2026-12-10T00:00:00+00:00",
          **_task(0, receipt={"r": 0}, prompt="applied-one", patch="d0")}
    t1 = {"timestamp": "2026-12-10T00:00:01+00:00",
          **_task(1, receipt={"r": 1}, prompt="never-applied", patch="d1")}
    ev = {"timestamp": "2026-12-10T00:00:02+00:00",
          **_applied_event(t0["timestamp"])}
    summary, out = _export(tmp_path, [t0, t1, ev], applied_only=True)
    rows = [json.loads(l) for l in (out / "sft.jsonl").read_text().splitlines()]
    assert [r["prompt"] for r in rows] == ["applied-one"]
    assert summary.sft_records == 1


def test_cli_smoke_end_to_end(tmp_path):
    t0 = {"timestamp": "2026-12-10T00:00:00+00:00",
          **_task(0, receipt={"r": 0}, prompt="cli-p", patch="cli-d")}
    acc = tmp_path / "corpus.jsonl"
    rej = tmp_path / "rejected.jsonl"
    _write_jsonl(acc, [t0, {"timestamp": "2026-12-10T00:00:01+00:00",
                            **_applied_event(t0["timestamp"])}])
    _write_jsonl(rej, [{"timestamp": "2026-12-10T00:00:02+00:00",
                        **_rejected_of(t0, failed_gate="green")}])
    out = tmp_path / "cli_out"
    rc = main(["--accepted", str(acc), "--rejected", str(rej),
               "--out-dir", str(out)])
    assert rc == 0
    for name in ("sft.jsonl", "dpo.jsonl", "summary.json"):
        assert (out / name).exists()
    summary = json.loads((out / "summary.json").read_text())
    assert summary["sft_records"] == 1
    assert summary["dpo_pairs"] == 1
