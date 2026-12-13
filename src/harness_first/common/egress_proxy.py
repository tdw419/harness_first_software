"""Stdlib plain-HTTP domain-allowlisted egress proxy (r17).

The middle ground between "blanket TCP deny" and "unrestricted host
network" for opt-in Tier-2 / Generator workloads:

    with AllowlistEgressProxy(allowed_hosts={"127.0.0.1"}) as proxy:
        cmd = wrap_cmd(level, cmd, allow_net=False,
                       allow_tcp_ports=(proxy.port, ...))
        # the sandboxed child may TCP-CONNECT only to proxy.port
        # (Landlock NET_PORT, ABI >= 4); its HTTP client points at
        # proxy.proxy_url and only allowlisted hosts ever get through.

Design constraints (MVP, deliberately narrow):
  * stdlib only — http.server / http.client / urllib.parse / threading
  * plain HTTP ONLY: CONNECT (TLS tunneling) is refused 405, non-http
    schemes and origin-form requests are refused 403. No TLS MITM, no
    CA ceremony — deliberately deferred to a follow-up rung.
  * per-request structured audit records (ts/method/host/port/decision/
    status) appended to a caller-supplied list; request paths, query
    strings and headers are NEVER logged (no secrets in the audit).
  * hop-by-hop headers stripped both directions; response body capped
    (MAX_RESPONSE_BYTES) so one giant upstream cannot exhaust memory.
"""
from __future__ import annotations

import datetime
import http.client
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

MAX_RESPONSE_BYTES = 1 << 20          # 1 MiB upstream response cap
_HOP_BY_HOP = {
    "connection", "keep-alive", "proxy-authenticate",
    "proxy-authorization", "te", "trailer", "transfer-encoding",
    "upgrade", "proxy-connection",
}


def _filtered_headers(headers) -> dict[str, str]:
    return {k: v for k, v in headers.items()
            if k.lower() not in _HOP_BY_HOP}


def _split_target(path: str):
    """(host, port, request_path) for an absolute-URI http request, or
    None if the request is not proxy-usable (origin-form, non-http)."""
    parts = urlsplit(path)
    if parts.scheme.lower() != "http" or not parts.hostname:
        return None
    host = parts.hostname              # urlsplit lowercases
    port = parts.port or 80
    req_path = parts.path or "/"
    if parts.query:
        req_path += "?" + parts.query
    return host, port, req_path


class AllowlistEgressProxy:
    """Context-manager localhost forward proxy with a lowercase hostname
    allowlist. Exposes ``.port`` and ``.proxy_url`` once constructed."""

    def __init__(self, allowed_hosts: set[str],
                 audit_log: list[dict] | None = None,
                 bind_host: str = "127.0.0.1", bind_port: int = 0):
        self._allowed = {h.lower() for h in allowed_hosts}
        self._audit = audit_log if audit_log is not None else []
        self._audit_lock = threading.Lock()
        self._bind_host = bind_host
        outer = self

        def _audit_rec(method, host, port, decision, status):
            rec = {"ts": datetime.datetime.now(
                        datetime.timezone.utc).isoformat(),
                   "method": method, "host": host, "port": port,
                   "decision": decision, "status": status}
            with outer._audit_lock:
                outer._audit.append(rec)

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, format, *args):  # silence
                pass

            def do_GET(self):
                self._forward()

            def do_POST(self):
                self._forward()

            def do_PUT(self):
                self._forward()

            def do_DELETE(self):
                self._forward()

            def do_HEAD(self):
                self._forward()

            def do_PATCH(self):
                self._forward()

            def do_CONNECT(self):
                # MVP: plain HTTP only — TLS tunneling refused 405.
                self._deny(405, "CONNECT not supported (plain HTTP proxy)")

            # -- guts ----------------------------------------------------
            def _deny(self, status, note):
                host, port = "-", 0
                parts = urlsplit(self.path) if self.path else None
                if parts is not None and parts.hostname:
                    host, port = parts.hostname, parts.port or 0
                body = note.encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/plain")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)
                self.close_connection = True
                _audit_rec(self.command, host, port, "denied", status)

            def _forward(self):
                target = _split_target(self.path)
                if target is None:
                    self._deny(403, "only absolute-form http:// requests "
                                    "are supported")
                    return
                host, port, req_path = target
                if host not in outer._allowed:
                    self._deny(403,
                               f"host {host!r} not in egress allowlist")
                    return
                length = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(length) if length > 0 else None
                try:
                    conn = http.client.HTTPConnection(host, port, timeout=30)
                    conn.request(self.command, req_path, body=body,
                                 headers=_filtered_headers(self.headers))
                    resp = conn.getresponse()
                    data = resp.read(MAX_RESPONSE_BYTES + 1)
                except OSError as exc:
                    self._deny(502, f"upstream unreachable: "
                                f"{exc.__class__.__name__}")
                    return
                if len(data) > MAX_RESPONSE_BYTES:
                    conn.close()
                    self._deny(502, f"upstream response exceeds "
                               f"{MAX_RESPONSE_BYTES} byte cap")
                    return
                out_headers = {k: v for k, v in resp.getheaders()
                               if k.lower() not in _HOP_BY_HOP
                               and k.lower() != "content-length"}
                self.send_response(resp.status)
                for k, v in out_headers.items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)
                conn.close()
                _audit_rec(self.command, host, port, "allowed", resp.status)

        self._httpd = ThreadingHTTPServer((bind_host, bind_port), _Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, daemon=True,
            name="hfs_egress_proxy")
        self._thread.start()

    # ------------------------------------------------------------ surface
    @property
    def port(self) -> int:
        return self._httpd.server_address[1]

    @property
    def proxy_url(self) -> str:
        return f"http://{self._bind_host}:{self.port}"

    @property
    def audit(self) -> list[dict]:
        return self._audit

    def __enter__(self) -> "AllowlistEgressProxy":
        return self

    def __exit__(self, *exc) -> None:
        self._httpd.shutdown()      # stop serve_forever loop
        self._httpd.server_close()  # close the listening socket
        self._thread.join(timeout=5)
