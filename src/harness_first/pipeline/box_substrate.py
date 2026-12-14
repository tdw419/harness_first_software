"""box_substrate.py — Track B2 Step 1: D=32 Box-Geometry substrate (pure stdlib).

Box math (exact, no vectors):
  box_min[D], box_max = box_min + softplus(raw_size)   (strictly positive side lengths)
  Vol(A ∩ B) = prod_i max(0, min(a_max_i, b_max_i) - max(a_min_i, b_min_i))
  P(B|A) = Vol(A ∩ B) / Vol(A)                          (asymmetric: dog⊂animal ≠ animal⊂dog)
  overlap(A,B) = Vol(A ∩ B) / min(Vol(A), Vol(B))       (disjoint ≈ 0)
  Volume-0 abstention: zero-volume premise → ABSTAIN, never a vote.

Hilbert RGBA pixel atlas (bit-exact, zero precision loss):
  1 float32 = 4 bytes = 1 RGBA pixel; cells visited along the Hilbert curve of a
  power-of-2 grid; little-endian IEEE-754 bit patterns written verbatim.
  Layout contract (mirrored by box_query.wgsl):
    stream = [box0.min[0..D-1], box0.max[0..D-1], box1.min..., ...] as f32 bits
    hilbert_index h -> pixel (x, y) via d2xy on side 2^k; byte order within pixel = R,G,B,A.
"""
from __future__ import annotations

import math
import struct

D = 32  # box dimensionality
BYTES_PER_FLOAT = 4


def softplus(x: float) -> float:
    """log(1 + e^x), overflow-safe; strictly positive for all real x."""
    if x > 30.0:
        return x
    if x < -30.0:
        return math.exp(x)
    return math.log1p(math.exp(x))


class Box:
    """A D-dimensional box with strictly positive side lengths."""

    __slots__ = ("lo", "hi")

    def __init__(self, lo, hi):
        if len(lo) != D or len(hi) != D:
            raise ValueError(f"expected D={D}, got {len(lo)}/{len(hi)}")
        if any(h <= l for l, h in zip(lo, hi)):
            raise ValueError("box_max must exceed box_min on every axis")
        self.lo = tuple(float(v) for v in lo)
        self.hi = tuple(float(v) for v in hi)

    @classmethod
    def from_params(cls, lo, raw_size):
        """box_max = box_min + softplus(raw_size): softplus guarantees positive size."""
        return cls(lo, [l + softplus(s) for l, s in zip(lo, raw_size)])

    @property
    def min_side(self) -> float:
        return min(h - l for l, h in zip(self.lo, self.hi))

    @property
    def log_volume(self) -> float:
        """Sum of per-axis log side lengths — D=32-safe (no under/overflow)."""
        return sum(math.log(h - l) for l, h in zip(self.lo, self.hi))

    @property
    def volume(self) -> float:
        return math.exp(self.log_volume)


EPS_SIDE = 1e-30  # degenerate-premise floor (explicit, not f32-product underflow)


def intersection(a: Box, b: Box):
    """Per-axis overlap interval; None if empty on any axis."""
    lo = tuple(max(al, bl) for al, bl in zip(a.lo, b.lo))
    hi = tuple(min(ah, bh) for ah, bh in zip(a.hi, b.hi))
    if any(h <= l for l, h in zip(lo, hi)):
        return None
    return Box(lo, hi)


def _extents_log(a: Box, b: Box):
    """Per-axis log intersection extents; None if empty on any axis."""
    logv = 0.0
    for al, ah, bl, bh in zip(a.lo, a.hi, b.lo, b.hi):
        ext = min(ah, bh) - max(al, bl)
        if ext <= 0.0:
            return None
        logv += math.log(ext)
    return logv


def containment(a: Box, b: Box) -> float:
    """Vol(A∩B)/Vol(A) in log-volume space — fraction of A covered by B.

    Asymmetric by denominator; disjoint → 0.0. Zero under/overflow at D=32
    (0.06^32 and 20.0^32 both compute cleanly).
    """
    if a.min_side <= EPS_SIDE:
        raise ValueError("degenerate premise: min side <= eps")
    logv_i = _extents_log(a, b)
    if logv_i is None:
        return 0.0
    return math.exp(logv_i - a.log_volume)


def overlap_frac(a: Box, b: Box) -> float:
    """Vol(A∩B)/min(VolA,VolB) in log space; 0.0 when disjoint."""
    if a.min_side <= EPS_SIDE or b.min_side <= EPS_SIDE:
        raise ValueError("degenerate premise: min side <= eps")
    logv_i = _extents_log(a, b)
    if logv_i is None:
        return 0.0
    return math.exp(logv_i - min(a.log_volume, b.log_volume))


def query(a: Box, b: Box) -> dict:
    """Convention (child, parent): 'is a inside b?' => P(parent|child).

    p = Vol(a∩b)/Vol(a) (fraction of child a inside parent b); overlap =
    Vol(a∩b)/min(VolA,VolB). Degenerate premises (min side <= eps) abstain.
    Matches box_query.wgsl pair order [a_idx, b_idx] -> vol_i/vol_a exactly.
    """
    try:
        p = containment(a, b)
        q = overlap_frac(a, b)
    except ValueError:
        return {"verdict": "ABSTAIN", "containment": None, "overlap": None}
    return {"verdict": bool(p >= 0.5 and q >= 0.5), "containment": p, "overlap": q}


# ---------------- Hilbert curve (side = power of 2) ----------------

def d2xy(n: int, d: int):
    """Hilbert index d in [0, n*n) -> (x, y) on an n x n grid (n power of 2)."""
    x = y = 0
    t = d
    s = 1
    while s < n:
        rx = 1 & (t // 2)
        ry = 1 & (t ^ rx)
        if ry == 0:
            if rx == 1:
                x = s - 1 - x
                y = s - 1 - y
            x, y = y, x
        x += s * rx
        y += s * ry
        t //= 4
        s *= 2
    return x, y


# ---------------- Hilbert RGBA atlas packer (bit-exact) ----------------

def _pack_floats(flat: list) -> bytes:
    """(N*2*D) floats -> f32 bit patterns, little-endian, verbatim."""
    return struct.pack(f"<{len(flat)}f", *flat)


def pack_atlas(boxes, side=None):
    """Pack (N,2,D) boxes into a power-of-2 RGBA atlas along the Hilbert curve.

    Returns (rgba_bytes, side). Bit-exact: unpack reproduces the exact f32 patterns.
    """
    flat = []
    for b in boxes:
        flat.extend(b.lo)
        flat.extend(b.hi)
    total = len(flat)
    if side is None:
        side = 1
        while side * side < total:  # 1 float32 per pixel
            side *= 2
    if side <= 0 or (side & (side - 1)) != 0:
        raise ValueError("atlas side must be a power of 2")
    if side * side < total:
        raise ValueError(f"atlas side {side} too small for {total} floats")
    raw = _pack_floats(flat)
    out = bytearray(side * side * 4)  # zero-fill; unused cells = 0.0f sentinel
    for i in range(total):
        hx, hy = d2xy(side, i)
        off = 4 * (hy * side + hx)
        out[off:off + 4] = raw[4 * i:4 * i + 4]
    return bytes(out), side


def unpack_atlas(rgba: bytes, side: int, count: int):
    """Exact inverse of pack_atlas for the first `count` floats (round-trip oracle)."""
    flat = []
    for i in range(count):
        hx, hy = d2xy(side, i)
        off = 4 * (hy * side + hx)
        (v,) = struct.unpack("<f", rgba[off:off + 4])
        flat.append(v)
    return flat


def boxes_to_flat(boxes):
    """(N,2,D) -> interleaved [lo0..loD-1, hi0..hiD-1, ...] float list."""
    flat = []
    for b in boxes:
        flat.extend(b.lo)
        flat.extend(b.hi)
    return flat
