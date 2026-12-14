// box_query.wgsl — Track B2 Step 1: branch-free D=32 box-intersection compute kernel.
// Reads the Hilbert RGBA atlas layout produced by box_substrate.pack_atlas:
//   float32 bit patterns stored 1-per-RGBA-pixel, Hilbert index -> pixel (x,y),
//   little-endian; stream = [box_i.lo(32), box_i.hi(32)] consecutive floats.
// Convention parity with box_substrate.query(a, b) — (child, parent):
// pairs = [child_idx, parent_idx]; out[0] = Vol(child∩parent)/Vol(child)
// = P(parent|child), out[1] = overlap fraction.
// Volumes accumulate in LOG space (Vilnis/Dasgupta box math): raw f32 products
// underflow at D=32 for side 0.06 (0.06^32 ≈ 8e-40 < 1.18e-38) and overflow for
// side 20 (20^32 ≈ 4e41 > 3.4e38). Log-sum + exp is exact across all scales.

const D: u32 = 32u;

struct Params {
    side: u32,       // atlas grid side (power of 2)
    pad0: u32, pad1: u32, pad2: u32,
};

@group(0) @binding(0) var<storage, read> params: Params;
@group(0) @binding(1) var<storage, read> atlas: array<u32>;   // f32 bits, hilbert order
@group(0) @binding(2) var<storage, read> pairs: array<u32>;   // [a_idx, b_idx] * Q
@group(0) @binding(3) var<storage, read_write> out_stats: array<f32>; // [contain, overlap] * Q

// Hilbert index -> linear pixel offset (inverse of the CPU packer's d2xy walk).
fn hilbert_offset(side: u32, d: u32) -> u32 {
    var x: u32 = 0u;
    var y: u32 = 0u;
    var t: u32 = d;
    var s: u32 = 1u;
    loop {
        if (s >= side) { break; }
        let rx = 1u & (t / 2u);
        let ry = 1u & (t ^ rx);
        if (ry == 0u) {
            if (rx == 1u) {
                x = s - 1u - x;
                y = s - 1u - y;
            }
            let xt = x;
            x = y;
            y = xt;
        }
        x = x + s * rx;
        y = y + s * ry;
        t = t / 4u;
        s = s * 2u;
    }
    return y * side + x;
}

fn load_f32(box_idx: u32, slot: u32, axis: u32) -> f32 {
    // slot 0 = lo, slot 1 = hi; flat position = box_idx*64 + slot*32 + axis
    let h = box_idx * 64u + slot * 32u + axis;
    return bitcast<f32>(atlas[hilbert_offset(params.side, h)]);
}

@compute @workgroup_size(64)
fn main(@builtin(global_invocation_id) gid: vec3<u32>) {
    let q = gid.x;
    if (q >= arrayLength(&pairs) / 2u) { return; }
    let a_idx = pairs[q * 2u];
    let b_idx = pairs[q * 2u + 1u];

    var log_a: f32 = 0.0;
    var log_b: f32 = 0.0;
    var log_i: f32 = 0.0;
    var any_disjoint: bool = false;
    for (var axis: u32 = 0u; axis < D; axis = axis + 1u) {
        let al = load_f32(a_idx, 0u, axis);
        let ah = load_f32(a_idx, 1u, axis);
        let bl = load_f32(b_idx, 0u, axis);
        let bh = load_f32(b_idx, 1u, axis);
        log_a = log_a + log(ah - al);
        log_b = log_b + log(bh - bl);
        // branch-free intersection extent: max(0, min(ah,bh) - max(al,bl))
        let ext = max(0.0, min(ah, bh) - max(al, bl));
        any_disjoint = any_disjoint || (ext == 0.0);
        log_i = log_i + log(max(ext, 1e-30));   // keep log finite; gated below
    }
    let contain = select(exp(log_i - log_a), 0.0, any_disjoint);       // P(parent|child)
    let overlap = select(exp(log_i - min(log_a, log_b)), 0.0, any_disjoint);
    out_stats[q * 2u] = contain;
    out_stats[q * 2u + 1u] = overlap;
}
