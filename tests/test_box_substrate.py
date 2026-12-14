"""Tests for box_substrate (Track B2 Step 1) — math, asymmetry, abstention, bit-exact atlas."""
import math
import random
import struct

import pytest

from harness_first.pipeline.box_substrate import (
    D, Box, softplus, intersection, containment, overlap_frac, query,
    pack_atlas, unpack_atlas, boxes_to_flat, d2xy,
)


def rbox(rng, scale=1.0):
    lo = [rng.uniform(-scale, scale) for _ in range(D)]
    hi = [l + rng.uniform(1.0, 2.0) for l in lo]
    return Box(lo, hi)


def test_softplus_positive_and_monotone():
    for x in (-50, -1, 0, 1, 50):
        assert softplus(x) > 0
    assert softplus(-2) < softplus(0) < softplus(2)
    assert softplus(40) == pytest.approx(40, rel=1e-6)
    assert softplus(-40) == pytest.approx(math.exp(-40), rel=1e-6)


def test_from_params_uses_softplus_size():
    b = Box.from_params([0.0] * D, [2.0] * D)
    assert all(h - l == pytest.approx(softplus(2.0)) for l, h in zip(b.lo, b.hi))


def test_intersection_hand_case():
    a = Box([0.0] * D, [2.0] * D)
    b = Box([1.0] * D, [3.0] * D)
    inter = intersection(a, b)
    assert inter is not None
    assert inter.volume == pytest.approx(1.0 ** D)


def test_intersection_disjoint_is_none():
    a = Box([0.0] * D, [1.0] * D)
    b = Box([2.0] * D, [3.0] * D)
    assert intersection(a, b) is None


def test_containment_is_asymmetric():
    rng = random.Random(7)
    big = rbox(rng, 2.0)
    small = Box([v + 0.1 for v in big.lo], [v - 0.1 for v in big.hi])
    # P(B|A) = Vol(A∩B)/Vol(A) = fraction of A covered by B. dog ⊂ animal:
    # fraction of animal covered by dog is small; fraction of dog covered by
    # animal is 1. Same intersection, different denominators — asymmetry.
    p_big_cov_small = containment(small, big)   # fraction of small inside big
    p_small_cov_big = containment(big, small)   # fraction of big covered by small
    assert p_big_cov_small == pytest.approx(1.0)
    assert p_small_cov_big < 0.01               # cosine symmetry broken


def test_disjoint_overlap_zero():
    a = Box([0.0] * D, [1.0] * D)
    b = Box([1.5] * D, [2.5] * D)
    assert overlap_frac(a, b) == 0.0
    assert query(a, b)["verdict"] is False


def test_volume_zero_abstains():
    # Degenerate premise = explicit min-side floor (EPS_SIDE), not f32 underflow.
    z = Box([1e-40] * D, [2e-40] * D)
    other = Box([0.0] * D, [1.0] * D)
    assert query(z, other)["verdict"] == "ABSTAIN"
    assert query(other, z)["verdict"] == "ABSTAIN"


def test_no_false_abstain_on_small_learned_boxes():
    # 0.06^32 ≈ 8e-40 underflows raw f32 but log-space handles it cleanly.
    small = Box([0.0] * D, [0.06] * D)
    parent = Box([-0.01] * D, [0.07] * D)
    out = query(small, parent)
    assert out["verdict"] is True
    assert out["containment"] == pytest.approx(1.0)
    # broad parent: fraction of BIG covered by small = (0.06/20)^32 — no overflow in log space
    big = Box([-10.0] * D, [10.0] * D)
    assert query(big, small)["containment"] < 1e-10


def test_query_nested_true():
    # Convention (child, parent): 'is small inside big?' — matches WGSL pair order.
    rng = random.Random(3)
    big = rbox(rng)
    small = Box([v + 0.05 for v in big.lo], [v - 0.05 for v in big.hi])
    out = query(small, big)
    assert out["verdict"] is True
    assert out["containment"] == pytest.approx(1.0)
    assert out["overlap"] == pytest.approx(1.0)


def test_atlas_side_must_be_power_of_two():
    rng = random.Random(5)
    boxes = [rbox(rng) for _ in range(1)]
    with pytest.raises(ValueError):
        pack_atlas(boxes, side=6)  # non-power-of-2 silently corrupts d2xy


def test_hilbert_covers_grid_bijectively():
    side = 8
    cells = {d2xy(side, d) for d in range(side * side)}
    assert len(cells) == side * side
    assert all(0 <= x < side and 0 <= y < side for x, y in cells)


def test_atlas_roundtrip_bit_exact():
    rng = random.Random(11)
    boxes = [rbox(rng) for _ in range(10)]
    rgba, side = pack_atlas(boxes)
    flat = boxes_to_flat(boxes)
    assert len(rgba) == side * side * 4
    back = unpack_atlas(rgba, side, len(flat))
    # bit-exact: compare raw f32 patterns, not floats
    raw_want = struct.pack(f"<{len(flat)}f", *flat)
    raw_got = struct.pack(f"<{len(back)}f", *back)
    assert raw_want == raw_got


def test_atlas_explicit_side_rejects_small():
    rng = random.Random(5)
    boxes = [rbox(rng) for _ in range(4)]
    with pytest.raises(ValueError):
        pack_atlas(boxes, side=4)  # 4*4=16 px < 4*64=256 floats


def test_wgsl_kernel_present_and_contractual():
    import pathlib
    wgsl = pathlib.Path(__file__).parents[1] / "src" / "harness_first" / "pipeline" / "box_query.wgsl"
    src = wgsl.read_text()
    assert "@compute" in src and "workgroup_size" in src
    assert "D: u32 = 32u" in src
    assert "bitcast<f32>" in src                       # reads raw f32 bits
    assert "max(0.0, min(ah, bh) - max(al, bl))" in src  # branch-free intersection
    assert "log_i - log_a" in src                      # log-space containment (no f32 under/overflow)
    assert "exp(log_i - min(log_a, log_b))" in src     # overlap fraction
    assert "any_disjoint" in src                       # disjoint gating
