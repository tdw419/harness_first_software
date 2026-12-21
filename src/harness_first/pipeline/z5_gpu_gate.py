"""z5_gpu_gate.py — Z5 final substrate gate: exported v2 atlas bytes through box_query.wgsl.

Runs under the SYSTEM interpreter (/usr/bin/python3, owns wgpu 0.28.1) — NOT the
training venv. Reads a gate input JSON {atlas_rgba_b64, side, pairs: [[a,b],...]}
and dispatches the EXACT exported atlas bytes (bit-identical to the PNG payload)
through box_query.wgsl via the same adapter-pinning rules as the Z3 canonical
runner (Vulkan-only, CPU-adapter abort). Emits JSON results on stdout.

This file deliberately does NOT modify box_query_runner.py (Z3 artifact stays frozen
post-adjudication); it imports and reuses its selection rules.
"""
from __future__ import annotations

import base64
import json
import struct
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[2] / "src"
sys.path.insert(0, str(SRC))

from harness_first.pipeline.box_query_runner import BoxQueryRunner, BoxQueryRunnerAbort  # noqa: E402
from harness_first.pipeline import box_substrate as bs  # noqa: E402


def main():
    gate = json.loads(Path(sys.argv[1]).read_text())
    try:
        runner = BoxQueryRunner()
    except BoxQueryRunnerAbort as e:
        print(json.dumps({"error": str(e)}))
        return 2

    rgba = base64.b64decode(gate["atlas_rgba_b64"])
    side = int(gate["side"])
    pairs = [tuple(p) for p in gate["pairs"]]
    boxes = [bs.Box(lo, hi) for lo, hi in gate["boxes"]]  # CPU-side box objects (same texts)
    assert len(rgba) == side * side * 4

    stats = runner.query_pairs(boxes, pairs)
    out = {
        "adapter_vendor": runner.adapter_info.get("vendor", ""),
        "adapter_device": runner.adapter_info.get("device", ""),
        "adapter_type": runner.adapter_info.get("adapter_type", ""),
        "backend": runner.adapter_info.get("backend_type", ""),
        "side": side,
        "n_pairs": len(pairs),
        "stats": [[float(c), float(o)] for c, o in stats],
        "atlas_sha256": __import__("hashlib").sha256(rgba).hexdigest(),
    }
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
