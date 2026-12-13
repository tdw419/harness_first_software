"""r17 — Landlock NET_PORT confinement + stdlib plain-HTTP egress proxy.

Gates (RED-first, 2026-12-13):
  * domain allowlist enforcement — two-state + distinct-input gate
    (allowed host 200 / disallowed host 403 / CONNECT 405: three
    DISTINCT outcomes; an all-equal outcome is a broken proxy, not a pass)
  * Landlock NET_PORT kernel enforcement — child under the shim may
    CONNECT only to the proxy port; direct-to-upstream connect and any
    bind() are kernel-denied (EACCES). Skips on ABI < 4 hosts.
  * load-bearing invariant — WorktreeVerifier gates stay strictly
    zero-network: the wrap_cmd call carries allow_tcp_ports=() and a
    verifier-shaped confinement kernel-denies a localhost TCP connect.
  * clean lifecycle teardown — the server thread exists WHILE the proxy
    is open (non-zero activity) and is gone after exit.
"""
from __future__ import annotations

import json
import socket
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from harness_first.common.isolation import (
    IsolationLevel,
    _landlock_enforces,
    landlock_caps,
    probe,
    wrap_cmd,
)


# ---------------------------------------------------------------- helpers

class _Upstream(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"pong"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):  # silence
        pass


def _start_upstream():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Upstream)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, t


def _via_proxy(proxy_url, url):
    """GET url THROUGH the proxy (absolute-URI request line)."""
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy_url}))
    return opener.open(url, timeout=10)


# ------------------------------------------------- 1. domain allowlist

def test_proxy_allows_allowlisted_host_and_audits():
    from harness_first.common.egress_proxy import AllowlistEgressProxy
    srv, _ = _start_upstream()
    try:
        audit: list[dict] = []
        with AllowlistEgressProxy(allowed_hosts={"127.0.0.1"},
                                  audit_log=audit) as proxy:
            with _via_proxy(proxy.proxy_url,
                            f"http://127.0.0.1:{srv.server_port}/ping") as r:
                assert r.status == 200
                assert r.read() == b"pong"
            allowed = [e for e in audit if e["decision"] == "allowed"]
            assert allowed, f"no allowed audit record: {audit}"
            assert allowed[0]["host"] == "127.0.0.1"
            assert allowed[0]["status"] == 200
    finally:
        srv.shutdown()


def test_proxy_denies_disallowed_host_and_audits():
    from harness_first.common.egress_proxy import AllowlistEgressProxy
    audit: list[dict] = []
    with AllowlistEgressProxy(allowed_hosts={"127.0.0.1"},
                              audit_log=audit) as proxy:
        with pytest.raises(urllib.error.HTTPError) as exc:
            _via_proxy(proxy.proxy_url, "http://example.invalid/secret")
        assert exc.value.code == 403
    denied = [e for e in audit if e["decision"] == "denied"]
    assert denied, f"no denied audit record: {audit}"
    assert denied[0]["host"] == "example.invalid"
    assert denied[0]["status"] == 403


def test_proxy_refuses_connect_tunnel():
    """MVP is plain HTTP only: CONNECT must be refused explicitly."""
    from harness_first.common.egress_proxy import AllowlistEgressProxy
    with AllowlistEgressProxy(allowed_hosts={"127.0.0.1"}) as proxy:
        s = socket.create_connection(("127.0.0.1", proxy.port), timeout=5)
        try:
            s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n"
                      b"Host: example.com:443\r\n\r\n")
            status = s.recv(4096).split(b" ", 2)[1]
        finally:
            s.close()
    assert status == b"405"


def test_proxy_distinct_inputs_distinct_outcomes():
    """DISTINCT-INPUT gate: allowed / disallowed / CONNECT give three
    DISTINCT statuses (200, 403, 405) — identical outcomes for every
    input would mean the allowlist is not doing the deciding."""
    from harness_first.common.egress_proxy import AllowlistEgressProxy
    srv, _ = _start_upstream()
    statuses = set()
    try:
        with AllowlistEgressProxy(allowed_hosts={"127.0.0.1"}) as proxy:
            statuses.add(_via_proxy(
                proxy.proxy_url,
                f"http://127.0.0.1:{srv.server_port}/ping").status)
            try:
                _via_proxy(proxy.proxy_url, "http://example.invalid/x")
            except urllib.error.HTTPError as e:
                statuses.add(e.code)
            s = socket.create_connection(("127.0.0.1", proxy.port), timeout=5)
            s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
            statuses.add(int(s.recv(4096).split(b" ", 2)[1]))
            s.close()
    finally:
        srv.shutdown()
    assert statuses == {200, 403, 405}


def test_proxy_never_logs_upstream_path_or_secrets():
    """Audit records carry host/port/decision/status — not raw request
    material (no paths, no query strings)."""
    from harness_first.common.egress_proxy import AllowlistEgressProxy
    srv, _ = _start_upstream()
    audit: list[dict] = []
    try:
        with AllowlistEgressProxy(allowed_hosts={"127.0.0.1"},
                                  audit_log=audit) as proxy:
            _via_proxy(proxy.proxy_url,
                       f"http://127.0.0.1:{srv.server_port}/ping?token=x"
                       ).read()
    finally:
        srv.shutdown()
    blob = json.dumps(audit)
    assert "/ping" not in blob and "token" not in blob


# --------------------------------- 2. Landlock NET_PORT kernel enforcement

HAS_LANDLOCK = _landlock_enforces()
_LL_CAPS = landlock_caps() if HAS_LANDLOCK else {"abi": 0, "net": False}
_NETPORT = pytest.mark.skipif(
    not (HAS_LANDLOCK and _LL_CAPS.get("abi", 0) >= 4
         and _LL_CAPS.get("net")),
    reason="landlock NET_PORT needs ABI >= 4 + net bits")


_CHILD_NETPROBE = (
    "import http.client, socket, sys\n"
    "proxy_port, upstream_port = int(sys.argv[1]), int(sys.argv[2])\n"
    "# (a) fetch the allowed upstream THROUGH the proxy\n"
    "try:\n"
    "    c = http.client.HTTPConnection('127.0.0.1', proxy_port, timeout=10)\n"
    "    c.request('GET', 'http://127.0.0.1:%d/ping' % upstream_port)\n"
    "    r = c.getresponse(); body = r.read()\n"
    "    print('PROXY_FETCH_OK' if (r.status == 200 and body == b'pong')\n"
    "          else 'PROXY_FETCH_BAD %d %r' % (r.status, body))\n"
    "    c.close()\n"
    "except OSError as e:\n"
    "    print('PROXY_FETCH_FAIL errno=%s' % e.errno)\n"
    "# (b) DIRECT connect to the upstream port — must be kernel-denied\n"
    "try:\n"
    "    s = socket.socket(); s.connect(('127.0.0.1', upstream_port))\n"
    "    print('DIRECT_ALLOWED')\n"
    "except PermissionError:\n"
    "    print('DIRECT_DENIED')\n"
    "# (c) bind() — never granted, must be kernel-denied\n"
    "try:\n"
    "    s = socket.socket(); s.bind(('127.0.0.1', proxy_port))\n"
    "    print('BIND_ALLOWED')\n"
    "except PermissionError:\n"
    "    print('BIND_DENIED')\n"
)


@_NETPORT
def test_landlock_child_connects_via_proxy_only():
    from harness_first.common.egress_proxy import AllowlistEgressProxy
    srv, _ = _start_upstream()
    try:
        with AllowlistEgressProxy(allowed_hosts={"127.0.0.1"}) as proxy:
            cmd = wrap_cmd(
                IsolationLevel.LANDLOCK,
                ["python3", "-c", _CHILD_NETPROBE,
                 str(proxy.port), str(srv.server_port)],
                allow_net=False,
                allow_tcp_ports=(proxy.port,),
                ro_paths=["/"], rw_paths=[],
            )
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=60)
        assert proc.returncode == 0, proc.stderr[-400:]
        assert "PROXY_FETCH_OK" in proc.stdout, proc.stdout
        assert "DIRECT_DENIED" in proc.stdout, proc.stdout
        assert "BIND_DENIED" in proc.stdout, proc.stdout
        assert "DIRECT_ALLOWED" not in proc.stdout
        assert "BIND_ALLOWED" not in proc.stdout
    finally:
        srv.shutdown()


# ------------------------- 3. load-bearing invariant: verifier zero-net

def test_verifier_pytest_gate_wraps_with_empty_allow_tcp_ports(monkeypatch):
    """WorktreeVerifier._pytest must wrap with allow_net=False AND an
    explicitly EMPTY allow_tcp_ports — zero NET_PORT rules, ever."""
    from harness_first.pipeline.verifier import WorktreeVerifier
    import harness_first.pipeline.verifier as verifier_mod

    captured: dict = {}

    def _spy_wrap_cmd(level, cmd, **kwargs):
        captured.update(kwargs)
        return cmd        # unwrapped: we only inspect, don't execute

    monkeypatch.setattr(verifier_mod, "wrap_cmd", _spy_wrap_cmd)
    v = WorktreeVerifier(repo_path=".", timeout_s=30)
    v._pytest(wt=v.repo, targets=("tests/test_egress_proxy.py",))
    assert captured.get("allow_net") is False
    assert "allow_tcp_ports" in captured, (
        "verifier gate must pass allow_tcp_ports explicitly")
    assert captured["allow_tcp_ports"] == ()


@_NETPORT
def test_verifier_shaped_confinement_kernel_denies_localhost_tcp():
    """The exact confinement shape _pytest() uses (allow_net=False, no
    NET_PORT rules) kernel-denies a TCP connect to a LISTENING
    localhost port — EACCES, not a fallback or an empty pass."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        child = (
            "import socket, sys\n"
            "try:\n"
            "    s = socket.socket(); s.connect(('127.0.0.1', %d))\n"
            "    print('TCP_ALLOWED')\n"
            "except PermissionError:\n"
            "    print('TCP_DENIED')\n" % port
        )
        cmd = wrap_cmd(IsolationLevel.LANDLOCK,
                       ["python3", "-c", child],
                       allow_net=False, allow_tcp_ports=(),
                       ro_paths=["/"], rw_paths=[])
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=60)
        assert proc.returncode == 0, proc.stderr[-400:]
        assert "TCP_DENIED" in proc.stdout, proc.stdout
    finally:
        srv.close()


def test_wrap_cmd_accepts_allow_tcp_ports_and_spec_carries_them(tmp_path):
    """The spec JSON the shim receives must carry allow_tcp_ports when
    given — and NOTHING (no key / empty) when not. Two-state."""
    from harness_first.common.isolation import _landlock_spec
    spec = json.loads(open(_landlock_spec(
        ro=["/"], rw=[], net=True, scopes=False, tier="full",
        allow_tcp_ports=(46111, 46112))).read())
    assert spec["allow_tcp_ports"] == [46111, 46112]
    bare = json.loads(open(_landlock_spec(
        ro=["/"], rw=[], net=True, scopes=False, tier="full")).read())
    assert not bare.get("allow_tcp_ports")


# ------------------------------------------------- 4. clean lifecycle

def test_proxy_context_manager_clean_teardown():
    """TWO-STATE: the server thread exists WHILE the proxy is open and
    is gone (thread joined, socket refused) after the with-block."""
    from harness_first.common.egress_proxy import AllowlistEgressProxy
    audit: list[dict] = []
    with AllowlistEgressProxy(allowed_hosts={"127.0.0.1"},
                              audit_log=audit) as proxy:
        port = proxy.port
        threads = [t.name for t in threading.enumerate()]
        assert any("hfs_egress" in n for n in threads), threads
        # the server actually answered at least once (non-zero activity)
        s = socket.create_connection(("127.0.0.1", port), timeout=5)
        s.sendall(b"CONNECT example.com:443 HTTP/1.1\r\n\r\n")
        assert s.recv(4096).startswith(b"HTTP/1.")
        s.close()
    # AFTER: thread gone
    threads = [t.name for t in threading.enumerate()]
    assert not any("hfs_egress" in n for n in threads), threads
    # AFTER: socket refused (closed, not leaked)
    try:
        socket.create_connection(("127.0.0.1", port), timeout=2).close()
        leaked = True
    except OSError:
        leaked = False
    assert not leaked, f"proxy socket still open on {port} after exit"
