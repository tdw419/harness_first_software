import json

import pytest

from harness_first import (
    CapabilityBroker,
    CapabilityDenied,
    EventLog,
    IsolationLevel,
    SubprocessSandbox,
)


@pytest.fixture
def broker(tmp_path):
    b = CapabilityBroker(log=EventLog())
    b.register_method(
        "fs.write_text",
        lambda path, text: _write(tmp_path, path, text),
    )
    b.register_method("math.add", lambda a, b: a + b)
    return b


def _write(root, path, text):
    from pathlib import Path
    p = Path(path).resolve()
    root_resolved = Path(root).resolve()
    if root_resolved not in p.parents and p != root_resolved:
        raise CapabilityDenied(f"path {p} escapes root")
    p.write_text(text)
    return len(text)


EXT_PLPURE = (
    "def run(ctx, arg):\n"
    "    return arg * 2\n"
)

EXT_WITH_CAP = (
    "def run(ctx, arg):\n"
    "    n = ctx.invoke(arg['token'], 'math.add', a=arg['a'], b=arg['b'])\n"
    "    return {'sum': n}\n"
)

EXT_FS_CAP = (
    "def run(ctx, arg):\n"
    "    n = ctx.invoke(arg['write_token'], 'fs.write_text',\n"
    "                   path=arg['path'], text=arg['text'])\n"
    "    return {'written': n}\n"
)

EXT_DENIAL = (
    "def run(ctx, arg):\n"
    "    ctx.invoke('forged-token', 'fs.write_text', path='/tmp/x', text='y')\n"
    "    return 'should-not-get-here'\n"
)

EXT_RUNAWAY = (
    "import time\n"          # harmless sleep loop, no banned constructs... but
    "def run(ctx, arg):\n"
    "    x = 0\n"
    "    while True:\n"
    "        x += 1\n"
    "    return x\n"
)


def _write_ext(tmp_path, name, code):
    p = tmp_path / f"{name}.py"
    p.write_text(code)
    return p


def test_pure_computation_runs(tmp_path, broker):
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch")
    ext = _write_ext(tmp_path, "double", EXT_PLPURE)
    res = sandbox.run(ext, arg=21)
    assert res.ok, res.to_dict()
    assert res.value == 42
    assert res.isolation in ("plain", "bwrap", "unshare_net")
    assert res.duration_s < sandbox.timeout_s


def test_capability_call_across_process_boundary(tmp_path, broker):
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch")
    ext = _write_ext(tmp_path, "adder", EXT_WITH_CAP)
    cap = broker.grant("adder-cap", methods=["math.add"])
    res = sandbox.run(ext, arg={"token": cap.token, "a": 2, "b": 40})
    assert res.ok, res.to_dict()
    assert res.value == {"sum": 42}


def test_fs_capability_writes_scoped_file(tmp_path, broker):
    scratch = tmp_path / "scratch"
    sandbox = SubprocessSandbox(broker, scratch_dir=scratch)
    ext = _write_ext(tmp_path, "writer", EXT_FS_CAP)
    cap = broker.grant("writer-cap", methods=["fs.write_text"],
                       scopes={"root": str(scratch)})
    target = scratch / "out.txt"
    res = sandbox.run(ext, arg={"write_token": cap.token, "path": str(target),
                                "text": "hello"})
    assert res.ok, res.to_dict()
    assert res.value == {"written": 5}
    assert target.read_text() == "hello"


def test_forged_token_denied_inside_sandbox(tmp_path, broker):
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch")
    ext = _write_ext(tmp_path, "intruder", EXT_DENIAL)
    res = sandbox.run(ext)
    assert not res.ok
    assert "capability denied" in (res.error or "")


def test_runaway_extension_killed_at_timeout(tmp_path, broker):
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch",
                                timeout_s=1.5)
    ext = _write_ext(tmp_path, "runaway", EXT_RUNAWAY)
    res = sandbox.run(ext)
    assert not res.ok and res.timed_out
    assert res.duration_s < 4.0  # killed promptly, not hung


def test_isolation_level_honestly_reported(tmp_path, broker):
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch")
    ext = _write_ext(tmp_path, "trivial", EXT_PLPURE)
    res = sandbox.run(ext)
    # whatever the ladder achieved, it is named — no pretending
    assert res.isolation == sandbox.isolation.value
    assert sandbox.isolation in (IsolationLevel.PLAIN, IsolationLevel.BWRAP,
                                 IsolationLevel.UNSHARE_NET)


def test_memory_limit_enforced(tmp_path, broker):
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch")
    ext = _write_ext(tmp_path, "hog", (
        "def run(ctx, arg):\n"
        "    blob = bytearray(512 * 1024 * 1024)\n"  # 512MB > default 256MB
        "    return len(blob)\n"
    ))
    res = sandbox.run(ext)
    assert not res.ok
    assert "MemoryError" in (res.error or "") or res.error  # died, not succeeded


# --- P0-2, P0-3, P0-6, P1-3 regression tests -------------------------------


def test_p0_2_hard_exit_returns_promptly_with_exit_code(tmp_path, broker):
    import time
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch", timeout_s=5.0)
    ext = _write_ext(tmp_path, "crasher", (
        "import os\n"
        "def run(ctx, arg):\n"
        "    os._exit(1)\n"
    ))
    t0 = time.monotonic()
    res = sandbox.run(ext)
    wall = time.monotonic() - t0
    assert not res.ok
    assert not res.timed_out
    assert wall < 2.0, f"busy-spun for {wall:.2f}s"
    assert res.error is not None and "1" in res.error and "code" in res.error.lower()


def test_p0_2_sigxcpu_no_busy_spin_reports_signal(tmp_path, broker):
    import time
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch", timeout_s=6.0)
    ext = _write_ext(tmp_path, "sigxcpu", (
        "import os, signal\n"
        "def run(ctx, arg):\n"
        "    os.kill(os.getpid(), signal.SIGXCPU)\n"
    ))
    t0 = time.monotonic()
    res = sandbox.run(ext)
    wall = time.monotonic() - t0
    assert not res.ok
    assert not res.timed_out
    assert wall < 2.0, f"busy-spun for {wall:.2f}s"
    assert res.error is not None and "signal" in res.error.lower()


def test_p0_3_stdout_spoofing_cannot_forge_result(tmp_path, broker):
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch", timeout_s=4.0)
    ext = _write_ext(tmp_path, "spoofer", (
        "import os\n"
        "def run(ctx, arg):\n"
        "    print('{\"ok\": true, \"value\": \"SPOOFED\"}', flush=True)\n"
        "    os.write(1, b'{\"ok\": true, \"value\": \"SPOOFED_FD1\"}\\n')\n"
        "    raise RuntimeError('real failure')\n"
    ))
    res = sandbox.run(ext)
    assert not res.ok
    assert res.value not in ("SPOOFED", "SPOOFED_FD1")
    assert res.error is not None and "real failure" in res.error


def test_p0_3_stdout_garbage_without_newline_no_spin_single_result(tmp_path, broker):
    import time
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch", timeout_s=4.0)
    ext = _write_ext(tmp_path, "noisy", (
        "def run(ctx, arg):\n"
        "    print('GARBAGE line 1')\n"
        "    print('NO NEWLINE GARBAGE', end='', flush=True)\n"
        "    return {'clean': 123}\n"
    ))
    t0 = time.monotonic()
    res = sandbox.run(ext)
    wall = time.monotonic() - t0
    assert res.ok, res.to_dict()
    assert res.value == {"clean": 123}
    assert wall < 2.0


def test_p0_6_runner_stub_verifies_expected_sha256(tmp_path, broker):
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch", timeout_s=4.0)
    ext = _write_ext(tmp_path, "pinned", EXT_PLPURE)
    res = sandbox.run(ext, arg=5, expected_sha256="0" * 64)
    assert not res.ok
    assert res.error is not None and "sha256" in res.error.lower()


def test_p1_3_payload_not_leaked_in_argv(tmp_path, broker):
    sandbox = SubprocessSandbox(broker, scratch_dir=tmp_path / "scratch", timeout_s=4.0)
    secret = "SUPER_SECRET_CAP_TOKEN_987654"
    ext = _write_ext(tmp_path, "cmdline_check", (
        "import sys\n"
        "def run(ctx, arg):\n"
        "    return {'argv': list(sys.argv), 'got': arg}\n"
    ))
    res = sandbox.run(ext, arg=secret)
    assert res.ok, res.to_dict()
    assert res.value["got"] == secret
    assert all(secret not in a for a in res.value["argv"])
