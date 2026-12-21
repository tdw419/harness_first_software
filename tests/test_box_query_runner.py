"""tests/test_box_query_runner.py — Z3 gate: canonical Vulkan host runner for box_query.wgsl.

Exit-gate per docs/GEOMETRIC_REASONING_ROADMAP.md:
  - forced-llvmpipe (lavapipe ICD) must make the runner exit NON-ZERO (CPU-abort RED leg);
  - hardware parity 710/710 holds through the RTX 5090 Vulkan adapter (hardware leg).

Both legs run the runner as a SUBPROCESS under the system interpreter that owns wgpu
(/usr/bin/python3) — the harness venv has no wgpu and does not need one, and the RED leg
requires ICD-forcing env vars that must not poison the test process.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
RUNNER_MODULE = "harness_first.pipeline.box_query_runner"
SRC_DIR = REPO_ROOT / "src"
LVP_ICD = Path("/usr/share/vulkan/icd.d/lvp_icd.json")


def _base_env(**extra):
    repo_src = str(SRC_DIR)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.environ.get("HOME", ""),
        "PYTHONPATH": repo_src,  # ONLY the repo src — never inherit a foreign PYTHONPATH
        "XDG_RUNTIME_DIR": tempfile.gettempdir(),
    }
    env.update(extra)
    return env


def _run_probe(extra_env=None, timeout=300):
    return subprocess.run(
        ["/usr/bin/python3", "-m", RUNNER_MODULE, "--self-probe"],
        capture_output=True,
        text=True,
        timeout=timeout,
        cwd=str(REPO_ROOT),
        env=_base_env(**(extra_env or {})),
    )


def _system_python_exists():
    return os.path.exists("/usr/bin/python3")


pytestmark = pytest.mark.skipif(not _system_python_exists(), reason="system python3 (owns wgpu) not available")


def test_llvmpipe_icd_present_for_red_leg():
    """The RED leg needs the lavapipe ICD on disk; loud failure, not silent skip."""
    assert LVP_ICD.exists(), f"lavapipe ICD missing at {LVP_ICD} — forced-llvmpipe RED leg cannot run"


def test_hardware_vulkan_parity_710_through_canonical_runner():
    """Hardware leg: 710/710 parity on a DiscreteGPU Vulkan adapter, never CPU."""
    r = _run_probe()
    assert r.returncode == 0, f"self-probe failed rc={r.returncode}\nstdout={r.stdout[-800:]}\nstderr={r.stderr[-800:]}"
    receipt = json.loads(r.stdout[r.stdout.index("{"):])
    assert receipt["backend"] == "Vulkan", receipt
    assert receipt["adapter_type"] not in ("CPU", "Unknown"), receipt
    assert receipt["parity_hits"] == 710 and receipt["parity_total"] == 710, receipt
    assert receipt["ok"] is True, receipt
    # machine-precision expectation: worst observed error ~7e-15; the tol is the contract ceiling
    assert receipt["worst_abs_err_containment"] <= receipt["tol_abs"], receipt
    assert receipt["worst_abs_err_overlap"] <= receipt["tol_abs"], receipt


def test_forced_llvmpipe_cpu_abort_is_red():
    """RED leg: lavapipe-only Vulkan environment must abort NON-ZERO before device creation."""
    env_extra = {
        "VK_DRIVER_FILES": str(LVP_ICD),
        "VK_ICD_FILENAMES": str(LVP_ICD),  # older loader name, harmless if ignored
    }
    r = _run_probe(extra_env=env_extra)
    assert r.returncode != 0, f"forced-llvmpipe run must NOT succeed; stdout={r.stdout[-400:]}"
    assert "ABORT" in r.stderr, f"abort message missing; stderr={r.stderr[-600:]}"
    assert "CPU" in r.stderr, f"abort must name the rejected CPU adapter class; stderr={r.stderr[-600:]}"
    # abort happens in adapter selection — no device/pipeline work, no parity numbers printed
    assert '"parity_hits"' not in r.stdout, "RED run must never emit a parity receipt"


def test_guard_refuses_cpu_adapter_even_if_handed_one():
    """Class-level guard: a runner constructed with a CPU adapter must abort (no import needed)."""
    code = (
        "import sys; sys.path.insert(0, %r); "
        "from harness_first.pipeline.box_query_runner import BoxQueryRunner, BoxQueryRunnerAbort\n"
        "info = {'adapter_type': 'CPU', 'backend_type': 'Vulkan', 'device': 'fake llvmpipe'}\n"
        "class FakeAdapter:\n    info = info\n"
        "try:\n"
        "    BoxQueryRunner(adapter=(FakeAdapter(), info))\n"
        "    print('NO-ABORT')\n"
        "except BoxQueryRunnerAbort as e:\n"
        "    print('ABORTED:', e)\n"
    ) % str(SRC_DIR)
    r = subprocess.run(
        ["/usr/bin/python3", "-c", code],
        capture_output=True,
        text=True,
        timeout=120,
        cwd=str(REPO_ROOT),
        env=_base_env(),
    )
    assert r.returncode == 0, r.stderr[-400:]
    assert "ABORTED" in r.stdout and "NO-ABORT" not in r.stdout, r.stdout
