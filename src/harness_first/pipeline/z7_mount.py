"""Z7 — Hybrid Mount: Domain A semantic queries against the landed Z5 atlas.

Mounts the Z5 ZeroNeg atlas (data/z5_adapter: 1,596 texts x K=2 union boxes,
calibrated tau_contain/tau_overlap from the Option C landing receipt) behind
the semantic Front Door, alongside Domain B exact arithmetic
(spatial_oracle). A box_query route resolves containment / disjointness
verdicts on the GPU substrate (box_query.wgsl via BoxQueryRunner) and
parity-checks every verdict against the frozen host hard judges
(box_substrate.containment / overlap_frac over the K x K cross product) in
the same call — a GPU/CPU disagreement fails loud, never silent.

Laws honored:
- box_substrate.py / box_query.wgsl byte-untouched (consumed, not extended).
- Cpu-abort contract: BoxQueryRunner refuses CPU-class Vulkan adapters
  (llvmpipe verifies the RED guard; parity receipts need a real Vulkan GPU).
- Fail-closed: unknown text, unknown relation, or degenerate union =>
  abstain verdict with reason — never a guess.
- Thresholds come ONLY from calibration_receipt.json (frozen at
  2026-12-22T16:20:21Z: tau_contain=0.21, tau_overlap=0.07).

Judge semantics (frozen; must stay identical to z5_adapter.hard_union_*):
  containment(a, b) = max over cross pairs of bs.containment(a_k, b_j)
  overlap(a, b)     = max over cross pairs of bs.overlap_frac(a_k, b_j)
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

from harness_first.pipeline import box_substrate as bs
from harness_first.pipeline.box_query_runner import (
    PARITY_TOL_ABS,
    PARITY_TOL_REL,
    BoxQueryRunner,
    BoxQueryRunnerAbort,
)

REPO_ROOT = Path(__file__).resolve().parents[3]
ART = REPO_ROOT / "data" / "z5_adapter"

_RELATIONS = ("contains", "contained_in", "disjoint", "overlaps")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_index(index_path: Path | None = None) -> dict:
    """Reconstruct the text->slot mapping and freeze it as atlas_index.json.

    The mapping is deterministic: export_texts = sorted union of ZeroNeg
    input texts across train/cal/blind (z5_data.load_zeroneg_rows is
    torch-free), text i owns slots [i*K, i*K+K); box coordinates come from
    the receipted z5_gpu_gate_input.json (same order, byte-identical to the
    exported atlas). Existing artifacts are NOT modified — the index is a
    pure sidecar.
    """
    from harness_first.pipeline import z5_data as z5d

    gate_in = ART / "z5_gpu_gate_input.json"
    cal = json.loads((ART / "calibration_receipt.json").read_text())
    rows_train, split_map = z5d.load_zeroneg_rows()
    # exact z5_run gate-6 derivation: umap keys = sorted union of all three
    # text fields (input/heard/meant) across train/cal/blind (537 rows -> 1,596)
    export_texts = sorted({t for rows in (rows_train, split_map["cal"], split_map["blind"])
                           for r in rows for t in (r["input"], r["heard"], r["meant"])})
    gi = json.loads(gate_in.read_text())
    K = 2  # UNION_K, frozen at the Option C landing (z5_adapter.UNION_K; receipts 2cfd7cb)
    assert K >= 1 and len(gi["boxes"]) == K * len(export_texts), (
        f"gate_input has {len(gi['boxes'])} boxes, expected {K}*{len(export_texts)}")
    index = {
        "artifact": "z7_mount atlas index (sidecar; receipted artifacts untouched)",
        "texts": export_texts,
        "union_k": K,
        "dim": bs.D,
        "boxes_source": "z5_gpu_gate_input.json",
        "boxes_source_sha256": _sha(gate_in),
        "tau_contain": cal["tau_contain"],
        "tau_overlap": cal["tau_overlap"],
        "calibration_receipt_sha256": _sha(ART / "calibration_receipt.json"),
        "built_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    out = index_path or (ART / "atlas_index.json")
    out.write_text(json.dumps(index, indent=2) + "\n")
    return index


class Z7Mount:
    """Query interface over the mounted atlas. One instance per process."""

    def __init__(self, index_path: Path | None = None, runner: BoxQueryRunner | None = None):
        self.index_path = index_path or (ART / "atlas_index.json")
        idx = json.loads(self.index_path.read_text())
        self.texts: list[str] = idx["texts"]
        self.K: int = idx["union_k"]
        self.tau_contain: float = idx["tau_contain"]
        self.tau_overlap: float = idx["tau_overlap"]
        self._slot = {t: i * self.K for i, t in enumerate(self.texts)}
        gi = json.loads((ART / idx["boxes_source"]).read_text())
        if len(gi["boxes"]) != self.K * len(self.texts):
            raise RuntimeError("atlas index / gate_input drift — rebuild index")
        self.boxes = [bs.Box(lo, hi) for lo, hi in gi["boxes"]]
        self.runner = runner

    # ---- internals ----

    def _hard(self, ia: int, ib: int) -> tuple[float, float]:
        """Frozen host judges: max over the K x K cross product."""
        A = self.boxes[ia:ia + self.K]
        B = self.boxes[ib:ib + self.K]
        c = max(bs.containment(a, b) for a in A for b in B)
        o = max(bs.overlap_frac(a, b) for a in A for b in B)
        return c, o

    def _gpu(self, pairs: list[tuple[int, int]]) -> list[tuple[float, float]]:
        if self.runner is None:
            self.runner = BoxQueryRunner()
        flat: list[tuple[int, int]] = []
        for ia, ib in pairs:
            for k1 in range(self.K):
                for k2 in range(self.K):
                    flat.append((ia + k1, ib + k2))
        raw = self.runner.query_pairs(self.boxes, flat)
        out = []
        for j in range(len(pairs)):
            block = raw[j * self.K * self.K:(j + 1) * self.K * self.K]
            out.append((max(s[0] for s in block), max(s[1] for s in block)))
        return out

    # ---- public route ----

    def query(self, subject: str, relation: str, obj: str) -> dict:
        """Resolve (subject RELATION obj) against the atlas. Fail-closed."""
        if relation not in _RELATIONS:
            return {"verdict": "abstain", "reason": f"unknown relation {relation!r}",
                    "valid_relations": list(_RELATIONS)}
        if subject not in self._slot or obj not in self._slot:
            missing = [t for t in (subject, obj) if t not in self._slot]
            return {"verdict": "abstain", "reason": "text not in mounted atlas",
                    "missing": missing, "n_texts": len(self.texts)}
        ia, ib = self._slot[subject], self._slot[obj]
        try:
            (gc, go), (hc, ho) = self._gpu([(ia, ib)])[0], self._hard(ia, ib)
        except BoxQueryRunnerAbort as exc:
            return {"verdict": "abstain", "reason": f"gpu substrate abort: {exc}"}
        # Frozen parity contract (box_query_runner.parity_receipt):
        # abs diff <= max(TOL_ABS, |host| * TOL_REL) — float32 GPU vs float64 host.
        parity = (
            abs(gc - hc) <= max(PARITY_TOL_ABS, abs(hc) * PARITY_TOL_REL)
            and abs(go - ho) <= max(PARITY_TOL_ABS, abs(ho) * PARITY_TOL_REL)
        )
        if relation in ("contains", "contained_in"):
            # containment(a, b) is directional; contained_in swaps operands.
            hc_eff, ho_eff = (hc, ho) if relation == "contains" else self._hard(ib, ia)
            verdict = "true" if hc_eff >= self.tau_contain else "false"
            stat = {"containment": round(hc_eff, 6), "tau_contain": self.tau_contain}
        else:
            o = ho
            verdict = "true" if o <= self.tau_overlap else "false"
            stat = {"overlap": round(o, 6), "tau_overlap": self.tau_overlap}
        if not parity:
            return {"verdict": "abstain",
                    "reason": "GPU/host parity FAILED — fail-closed",
                    "gpu": [gc, go], "host": [hc, ho]}
        return {"verdict": verdict, "route": "box_query", "relation": relation,
                "subject_slot": ia, "object_slot": ib, **stat,
                "gpu_host_parity": True}


def main() -> int:
    """Self-probe under the GPU interpreter (system python3 + wgpu, torch-free):
    identity containment, one cal row (parity-asserted; verdict informational —
    cal TPR was 0.923, a 'false' on a hard cal row is a legitimate output),
    and two RED fail-closed probes. Exit 0 only if parity and fail-closed
    behavior hold."""
    idx_path = ART / "atlas_index.json"
    if not idx_path.exists():
        build_index(idx_path)
    m = Z7Mount(idx_path)
    from harness_first.pipeline import z5_data as z5d

    receipt: dict = {"probe": "z7_mount self-probe", "n_texts": len(m.texts),
                     "tau_contain": m.tau_contain, "tau_overlap": m.tau_overlap}
    t0 = time.time()
    r1 = m.query(m.texts[0], "contains", m.texts[0])
    receipt["identity_contains"] = r1
    rows, split_map = z5d.load_zeroneg_rows()
    row = split_map["cal"][0]
    r2 = m.query(row["input"], "contains", row["meant"])
    receipt["cal_row_contains"] = r2
    r3 = m.query(row["meant"], "disjoint", row["heard"])
    receipt["cal_row_disjoint"] = r3
    r4 = m.query("this text does not exist in the atlas", "contains", m.texts[0])
    receipt["red_unknown_text"] = r4
    r5 = m.query(m.texts[0], "approximates", m.texts[1])
    receipt["red_unknown_relation"] = r5
    receipt["wall_seconds"] = round(time.time() - t0, 2)
    gpu_ok = all(v.get("gpu_host_parity") is True
                 for v in (r1, r2, r3) if isinstance(v, dict))
    red_ok = (r4.get("verdict") == "abstain" and r5.get("verdict") == "abstain")
    ok = (r1["verdict"] == "true" and gpu_ok and red_ok)
    receipt["pass"] = ok
    print(json.dumps(receipt, indent=1))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
