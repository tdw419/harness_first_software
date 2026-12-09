"""Capability broker (Tier 1) — the ONLY path from Tier 2 to host APIs.

Replaces ambient authority with narrow, explicitly validated host calls
(OWASP LLM01 containment layer 1). Default deny: every invocation must
carry a live capability token granted for that exact method, within scope,
under rate limit. Every denial is emitted as an audit event.
"""
from __future__ import annotations

import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .events import EventLog


class CapabilityDenied(PermissionError):
    """Raised when an invocation is not authorized by a live capability."""


@dataclass(frozen=True)
class Capability:
    token: str
    name: str
    methods: frozenset[str]
    scopes: dict[str, Any]
    rate_per_sec: float
    expires_at: float | None

    def describes(self) -> dict[str, Any]:
        return {"cap": self.name, "methods": sorted(self.methods)}


@dataclass
class _RateState:
    window_start: float = 0.0
    count: int = 0


Handler = Callable[..., Any]
ScopeCheck = Callable[[dict[str, Any], dict[str, Any]], None]


def _fs_under_root_scope(params: dict[str, Any], scopes: dict[str, Any]) -> None:
    """Scope check for fs.* methods: 'path' must stay under scopes['root']."""
    if "root" not in scopes or not scopes["root"]:
        raise CapabilityDenied("missing 'root' scope")
    root = Path(scopes["root"]).resolve()
    path = Path(params.get("path", "")).resolve()
    if root != path and root not in path.parents:
        raise CapabilityDenied(
            f"path {path} escapes capability root {root}"
        )


BUILTIN_SCOPE_CHECKS: dict[str, ScopeCheck] = {
    "fs.read_text": _fs_under_root_scope,
    "fs.write_text": _fs_under_root_scope,
    "fs.list": _fs_under_root_scope,
}


class CapabilityBroker:
    """Registers host methods, grants scoped capability tokens, validates calls."""

    def __init__(self, log: EventLog | None = None):
        # NB: `log or EventLog()` is WRONG here — EventLog defines __len__,
        # so an empty log is falsy and would be silently replaced.
        self._log = log if log is not None else EventLog()
        self._methods: dict[str, Handler] = {}
        self._scope_checks: dict[str, ScopeCheck] = dict(BUILTIN_SCOPE_CHECKS)
        self._grants: dict[str, Capability] = {}
        self._revoked: set[str] = set()
        self._rate: dict[str, _RateState] = {}

    # -- host API surface -------------------------------------------------

    def register_method(
        self,
        name: str,
        handler: Handler,
        scope_check: ScopeCheck | None = None,
    ) -> None:
        if name in self._methods:
            raise ValueError(f"method already registered: {name}")
        self._methods[name] = handler
        if scope_check is not None:
            self._scope_checks[name] = scope_check

    def has_method(self, name: str) -> bool:
        return name in self._methods

    # -- grants ------------------------------------------------------------

    def grant(
        self,
        name: str,
        methods: list[str],
        scopes: dict[str, Any] | None = None,
        rate_per_sec: float = 20.0,
        ttl_s: float | None = None,
    ) -> Capability:
        unknown = [m for m in methods if m not in self._methods]
        if unknown:
            raise ValueError(f"unknown methods: {unknown}")
        cap = Capability(
            token=secrets.token_urlsafe(24),
            name=name,
            methods=frozenset(methods),
            scopes=dict(scopes or {}),
            rate_per_sec=rate_per_sec,
            expires_at=(time.time() + ttl_s) if ttl_s is not None else None,
        )
        self._grants[cap.token] = cap
        self._log.emit("capability.grant", cap=name, methods=sorted(cap.methods))
        return cap

    def revoke(self, cap: Capability) -> None:
        self._revoked.add(cap.token)
        self._log.emit("capability.revoke", cap=cap.name)

    # -- invocation (the gate) ----------------------------------------------

    def invoke(self, token: str, method: str, **params: Any) -> Any:
        denial = self._check(token, method, params)
        if denial is not None:
            self._log.emit("capability.denied", method=method, reason=denial)
            raise CapabilityDenied(denial)
        try:
            result = self._methods[method](**params)
        except CapabilityDenied as exc:
            self._log.emit("capability.denied", method=method, reason=str(exc))
            raise
        except Exception as exc:  # host method failure — still an audit event
            self._log.emit("capability.error", method=method, error=str(exc))
            raise
        self._log.emit("capability.invoke", method=method)
        return result

    def _check(self, token: str, method: str, params: dict[str, Any]) -> str | None:
        cap = self._grants.get(token)
        if cap is None:
            return "unknown capability token"
        if token in self._revoked:
            return f"capability '{cap.name}' revoked"
        if cap.expires_at is not None and time.time() > cap.expires_at:
            return f"capability '{cap.name}' expired"
        if method not in cap.methods:
            return f"capability '{cap.name}' does not cover method '{method}'"
        check = self._scope_checks.get(method)
        if check is not None:
            try:
                check(params, cap.scopes)
            except CapabilityDenied as exc:
                return f"scope violation: {exc}"
        if not self._rate_ok(cap.token, cap.rate_per_sec):
            return f"capability '{cap.name}' over rate limit"
        return None

    def _rate_ok(self, token: str, rate_per_sec: float) -> bool:
        if rate_per_sec <= 0:
            return False
        state = self._rate.setdefault(token, _RateState())
        now = time.monotonic()
        if now - state.window_start >= 1.0:
            state.window_start = now
            state.count = 0
        state.count += 1
        return state.count <= max(1, int(rate_per_sec))
