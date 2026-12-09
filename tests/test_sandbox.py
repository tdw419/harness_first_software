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
