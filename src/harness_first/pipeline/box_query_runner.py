"""box_query_runner.py — Track B2 Step 3 (Z3): canonical Vulkan host runner for box_query.wgsl.

Roadmap Z3 contract:
  - The ONLY durable host runner for box_query.wgsl (the 710/710 parity previously
    measured through a scratch runner is re-proven THROUGH this module).
  - Explicit Vulkan pin from birth: adapters are enumerated, non-Vulkan backends are
    ignored, CPU-class Vulkan adapters (llvmpipe / lavapipe, adapter_type "CPU") are
    hard-aborted BEFORE any device is created. A runner that silently fell back to
    software rasterization would report GPU parity that no GPU ever computed.
  - RED gate: forcing the lavapipe ICD (VK_DRIVER_FILES=lvp_icd.json) must make this
    runner exit non-zero (tests/test_box_query_runner.py).
  - Hardware parity gate: deterministic 710-query corpus (seed 20261215, N=64 boxes)
    matches box_substrate CPU reference within tolerance through the RTX 5090 Vulkan
    adapter. `--self-probe` emits the JSON receipt; exit 0 iff parity holds AND the
    adapter guard passed.

Run under the system interpreter that owns wgpu (`/usr/bin/python3`), NOT the harness
venv (wgpu is not installed there and never needs to be).
"""
from __future__ import annotations

import json
import random
import struct
import sys
import time
from pathlib import Path

from . import box_substrate as bs

WGSL_PATH = Path(__file__).resolve().parent / "box_query.wgsl"

PARITY_SEED = 20261215
PARITY_N_BOXES = 64
PARITY_Q = 710
PARITY_TOL_ABS = 2e-5
PARITY_TOL_REL = 2e-5

PREFERRED_VENDOR_IDS = (4318,)  # NVIDIA first; any other hardware Vulkan adapter is acceptable
FORBIDDEN_ADAPTER_TYPES = {"CPU"}


class BoxQueryRunnerAbort(RuntimeError):
    """Raised when no acceptable hardware Vulkan adapter exists (RED path)."""


def select_adapter():
    """Enumerate adapters and pin an explicit hardware Vulkan adapter.

    Rules (Z3 contract):
      backend_type must be exactly "Vulkan";
      adapter_type in {"CPU"} -> forbidden (llvmpipe/lavapipe report "CPU");
      NVIDIA discrete preferred, any other hardware Vulkan adapter acceptable;
      zero acceptable adapters -> BoxQueryRunnerAbort (never a silent fallback).
    Returns (adapter, info_dict).
    """
    import wgpu  # lazy: system python only

    adapters = wgpu.gpu.enumerate_adapters_sync()
    candidates = []
    rejected = []
    for a in adapters:
        info = dict(a.info)
        if str(info.get("backend_type", "")) != "Vulkan":
            continue
        atype = str(info.get("adapter_type", ""))
        if atype in FORBIDDEN_ADAPTER_TYPES:
            rejected.append(f"{info.get('device','?')} (adapter_type={atype})")
            continue
        candidates.append((a, info))
    if not candidates:
        raise BoxQueryRunnerAbort(
            "VULKAN CPU-ADAPTER ABORT: no hardware Vulkan adapter available; "
            f"CPU-class Vulkan adapters rejected: {', '.join(rejected) or 'none'}. "
            "Refusing to report GPU parity that no GPU computed."
        )
    candidates.sort(key=lambda t: 0 if int(t[1].get("vendor_id") or 0) in PREFERRED_VENDOR_IDS else 1)
    return candidates[0]


class BoxQueryRunner:
    """Canonical host runner: box_substrate atlas + pairs -> box_query.wgsl -> stats."""

    def __init__(self, adapter=None):
        import wgpu

        self.adapter, self.adapter_info = adapter if adapter is not None else select_adapter()
        # Guard re-check from birth: never trust a caller-supplied adapter.
        if str(self.adapter_info.get("adapter_type", "")) in FORBIDDEN_ADAPTER_TYPES:
            raise BoxQueryRunnerAbort(
                f"VULKAN CPU-ADAPTER ABORT: refused adapter_type="
                f"{self.adapter_info.get('adapter_type')} ({self.adapter_info.get('device')})"
            )
        if str(self.adapter_info.get("backend_type", "")) != "Vulkan":
            raise BoxQueryRunnerAbort(
                f"VULKAN PIN VIOLATION: backend_type={self.adapter_info.get('backend_type')}, need Vulkan"
            )
        self.device = self.adapter.request_device_sync(required_limits={})
        self._wgpu = wgpu
        self._pipeline = self.device.create_compute_pipeline(
            layout="auto",
            compute={"module": self.device.create_shader_module(code=WGSL_PATH.read_text()),
                     "entry_point": "main"},
        )

    # ---- corpus (deterministic, matches tests and --self-probe) ----

    @staticmethod
    def parity_corpus():
        """Deterministic (boxes, pairs) corpus: seed 20261215, N=64 D=32 boxes, Q=710 pairs."""
        rng = random.Random(PARITY_SEED)
        boxes = []
        for _ in range(PARITY_N_BOXES):
            lo = [rng.uniform(-2.0, 2.0) for _ in range(bs.D)]
            sizes = [rng.uniform(0.05, 3.0) for _ in range(bs.D)]
            boxes.append(bs.Box.from_params(lo, sizes))
        pairs = [(rng.randrange(PARITY_N_BOXES), rng.randrange(PARITY_N_BOXES)) for _ in range(PARITY_Q)]
        return boxes, pairs

    # ---- dispatch ----

    def query_pairs(self, boxes, pairs):
        """Run box_query.wgsl over pairs; returns list of (containment, overlap) per pair.

        Bit-exact atlas path: box_substrate.pack_atlas bytes are uploaded verbatim;
        the shader walks the Hilbert curve itself (see box_query.wgsl header).
        """
        rgba, side = bs.pack_atlas(boxes)
        n_q = len(pairs)
        if n_q == 0:
            return []
        params = struct.pack("<4I", side, 0, 0, 0)
        pairs_u32 = struct.pack(f"<{2 * n_q}I", *[idx for pr in pairs for idx in pr])
        out_bytes = 8 * n_q
        U = self._wgpu.BufferUsage
        buf_params = self.device.create_buffer(size=len(params), usage=U.STORAGE | U.COPY_DST)
        buf_atlas = self.device.create_buffer(size=len(rgba), usage=U.STORAGE | U.COPY_DST)
        buf_pairs = self.device.create_buffer(size=len(pairs_u32), usage=U.STORAGE | U.COPY_DST)
        buf_out = self.device.create_buffer(size=out_bytes, usage=U.STORAGE | U.COPY_SRC | U.COPY_DST)
        buf_read = self.device.create_buffer(size=out_bytes, usage=U.COPY_DST | U.MAP_READ)
        self.device.queue.write_buffer(buf_params, 0, params)
        self.device.queue.write_buffer(buf_atlas, 0, rgba)
        self.device.queue.write_buffer(buf_pairs, 0, pairs_u32)

        def _rsrc(b):
            return {"buffer": b, "offset": 0, "size": b.size}

        bg = self.device.create_bind_group(
            layout=self._pipeline.get_bind_group_layout(0),
            entries=[
                {"binding": 0, "resource": _rsrc(buf_params)},
                {"binding": 1, "resource": _rsrc(buf_atlas)},
                {"binding": 2, "resource": _rsrc(buf_pairs)},
                {"binding": 3, "resource": _rsrc(buf_out)},
            ],
        )
        enc = self.device.create_command_encoder()
        cp = enc.begin_compute_pass()
        cp.set_pipeline(self._pipeline)
        cp.set_bind_group(0, bg)
        cp.dispatch_workgroups((n_q + 63) // 64, 1, 1)  # workgroup_size(64) in the WGSL
        cp.end()
        enc.copy_buffer_to_buffer(buf_out, 0, buf_read, 0, out_bytes)
        self.device.queue.submit([enc.finish()])
        buf_read.map_sync("read")
        data = bytes(buf_read.read_mapped())
        buf_read.unmap()
        vals = struct.unpack(f"<{2 * n_q}f", data)
        return [(vals[2 * k], vals[2 * k + 1]) for k in range(n_q)]

    # ---- parity gate ----

    def parity_receipt(self):
        """Deterministic 710-query parity vs box_substrate CPU reference; returns receipt dict."""
        boxes, pairs = self.parity_corpus()
        t0 = time.perf_counter()
        got = self.query_pairs(boxes, pairs)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        hits = 0
        worst_c = worst_o = 0.0
        for k, (ia, ib) in enumerate(pairs):
            cpu_c = bs.containment(boxes[ia], boxes[ib])
            cpu_o = bs.overlap_frac(boxes[ia], boxes[ib])
            gc, go = got[k]
            dc, do = abs(gc - cpu_c), abs(go - cpu_o)
            worst_c, worst_o = max(worst_c, dc), max(worst_o, do)
            if dc <= max(PARITY_TOL_ABS, abs(cpu_c) * PARITY_TOL_REL) and \
               do <= max(PARITY_TOL_ABS, abs(cpu_o) * PARITY_TOL_REL):
                hits += 1
        return {
            "adapter_vendor": self.adapter_info.get("vendor", ""),
            "adapter_device": self.adapter_info.get("device", ""),
            "adapter_type": self.adapter_info.get("adapter_type", ""),
            "backend": self.adapter_info.get("backend_type", ""),
            "driver": self.adapter_info.get("description", ""),
            "n_boxes": PARITY_N_BOXES,
            "n_pairs": PARITY_Q,
            "parity_hits": hits,
            "parity_total": PARITY_Q,
            "worst_abs_err_containment": worst_c,
            "worst_abs_err_overlap": worst_o,
            "tol_abs": PARITY_TOL_ABS,
            "tol_rel": PARITY_TOL_REL,
            "gpu_ms": round(elapsed_ms, 2),
            "ok": hits == PARITY_Q,
        }


def _main(argv):
    if "--self-probe" in argv:
        try:
            runner = BoxQueryRunner()
        except BoxQueryRunnerAbort as e:
            print(f"ABORT: {e}", file=sys.stderr)
            return 2
        receipt = runner.parity_receipt()
        print(json.dumps(receipt, indent=2))
        return 0 if receipt["ok"] else 1
    print("usage: python -m harness_first.pipeline.box_query_runner --self-probe", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1:]))
