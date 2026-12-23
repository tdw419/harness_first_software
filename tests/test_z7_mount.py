"""Z7 hybrid-mount tests: routing logic (CPU-only, GPU monkeypatched) + a
GPU smoke probe skipped when wgpu / the Z5 artifacts are unavailable.

The GPU leg mirrors box_query_runner's frozen parity contract; the RED
fail-closed behavior (unknown text / unknown relation / parity break) is
asserted without any GPU.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness_first.pipeline import box_substrate as bs
from harness_first.pipeline import z5_data as z5d
from harness_first.pipeline import z7_mount

ART = z7_mount.ART


def _artifacts_present() -> bool:
    return (ART / "z5_gpu_gate_input.json").exists() and (
        ART / "calibration_receipt.json"
    ).exists() and z5d.ZERONEG_DIR.exists()


pytestmark_gpu = pytest.mark.skipif(
    not _artifacts_present(), reason="Z5 landing artifacts not present"
)


def _mount(tmp_path: Path) -> tuple[z7_mount.Z7Mount, dict]:
    idx = z7_mount.build_index(tmp_path / "atlas_index.json")
    return z7_mount.Z7Mount(tmp_path / "atlas_index.json"), idx


def _stub_gpu(m: z7_mount.Z7Mount, scale_c: float = 1.0, scale_o: float = 1.0) -> None:
    """Replace the GPU leg with a deterministic host-derived response.

    scale factors let tests inject deliberate GPU/host disagreement.
    """

    def fake_gpu(pairs):
        out = []
        for ia, ib in pairs:
            A = m.boxes[ia:ia + m.K]
            B = m.boxes[ib:ib + m.K]
            c = max(bs.containment(a, b) for a in A for b in B) * scale_c
            o = max(bs.overlap_frac(a, b) for a in A for b in B) * scale_o
            out.append((c, o))
        return out

    m._gpu = fake_gpu  # type: ignore[method-assign]


@pytest.mark.skipif(not _artifacts_present(), reason="Z5 artifacts not present")
class TestZ7Routing:
    def test_index_reconstruction(self, tmp_path):
        _, idx = _mount(tmp_path)
        gi = json.loads((ART / "z5_gpu_gate_input.json").read_text())
        assert len(idx["texts"]) == 1596
        assert len(gi["boxes"]) == 2 * len(idx["texts"])
        assert idx["tau_contain"] == 0.21 and idx["tau_overlap"] == 0.07

    def test_identity_and_slot_layout(self, tmp_path):
        m, idx = _mount(tmp_path)
        t = idx["texts"][42]
        assert m._slot[t] == 42 * m.K
        _stub_gpu(m)
        r = m.query(t, "contains", t)
        assert r["verdict"] == "true" and r["containment"] == pytest.approx(1.0)
        assert r["gpu_host_parity"] is True

    def test_threshold_true_and_false(self, tmp_path):
        m, idx = _mount(tmp_path)
        _stub_gpu(m)
        a, b = idx["texts"][10], idx["texts"][20]
        hc = max(
            bs.containment(x, y)
            for x in m.boxes[10 * m.K:10 * m.K + m.K]
            for y in m.boxes[20 * m.K:20 * m.K + m.K]
        )
        r = m.query(a, "contains", b)
        assert r["verdict"] == ("true" if hc >= m.tau_contain else "false")

    def test_contained_in_is_directional(self, tmp_path):
        m, idx = _mount(tmp_path)
        _stub_gpu(m)
        a, b = idx["texts"][30], idx["texts"][40]
        fwd = m.query(a, "contains", b)
        rev = m.query(b, "contained_in", a)
        assert fwd["containment"] == rev["containment"]
        assert fwd["verdict"] == rev["verdict"]

    def test_unknown_text_abstains(self, tmp_path):
        m, idx = _mount(tmp_path)
        _stub_gpu(m)
        r = m.query("not in the atlas at all", "contains", idx["texts"][0])
        assert r["verdict"] == "abstain" and "not in mounted atlas" in r["reason"]

    def test_unknown_relation_abstains(self, tmp_path):
        m, idx = _mount(tmp_path)
        _stub_gpu(m)
        r = m.query(idx["texts"][0], "resembles", idx["texts"][1])
        assert r["verdict"] == "abstain" and r.get("valid_relations")

    def test_parity_break_abstains_fail_closed(self, tmp_path):
        m, idx = _mount(tmp_path)
        # 2e-5 relative skew exceeds the frozen tolerance band on most pairs;
        # force a definite break by scaling overlap far off the host value.
        _stub_gpu(m, scale_c=1.0, scale_o=1.5)
        a, b = idx["texts"][50], idx["texts"][60]
        ho = max(
            bs.overlap_frac(x, y)
            for x in m.boxes[50 * m.K:50 * m.K + m.K]
            for y in m.boxes[60 * m.K:60 * m.K + m.K]
        )
        if abs(1.5 * ho - ho) <= max(
            z7_mount.PARITY_TOL_ABS, abs(ho) * z7_mount.PARITY_TOL_REL
        ):
            pytest.skip("pair too small to break tolerance deterministically")
        r = m.query(a, "disjoint", b)
        assert r["verdict"] == "abstain" and "parity FAILED" in r["reason"]


@pytest.mark.skipif(not _artifacts_present(), reason="Z5 artifacts not present")
def test_gpu_selfprobe_if_wgpu_available():
    pytest.importorskip("wgpu")
    m = z7_mount.Z7Mount()
    t = m.texts[0]
    r = m.query(t, "contains", t)
    assert r["verdict"] == "true" and r["gpu_host_parity"] is True
