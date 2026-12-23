"""Phase 2.1 — Schema-Validated Separation-Loop Front Door.

Closes two measured neuro-symbolic failure modes before any Judge runs:

1. **Silent semantic-parsing failure (MuSLR / Logic-LM bottleneck):**
   Unlike a symbolic solver, a neural Judge raises no syntax error when an
   upstream LLM subtly mangles a prompt. Every Front-Door emission must pass
   strict closed-schema deterministic validation here; malformed or out-of-range
   outputs are rejected and the Judge is never invoked.
2. **Citation confabulation (Passage-Letter Attribution Law):**
   On witness-grounded claims, raw model-invented source strings are forbidden.
   The Front Door may reference only caller-supplied Witness passage IDs
   (e.g. ``"A"``, ``"B"``, ``"P1"``) present in ``allowed_witness_ids``.

Every invocation updates ``RouteMetrics`` (parse failures, schema rejections,
abstentions, and per-route coverage) so routing reliability is never obscured.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any, Callable, Mapping, Sequence

from harness_first.pipeline.spatial_oracle import (
    ALL_LAWS,
    Rect,
    check_containment,
    evaluate_scenario,
)

_PASSAGE_ID_RE = re.compile(r"^[A-Z][0-9]*$")
_FENCE_OPEN_RE = re.compile(r"^(`{3,})\s*(json|JSON)?\s*$")

_VALID_POLARITIES = frozenset({"affirms", "denies", "conditional"})
_ABSTAIN_KEYS = frozenset({"abstain", "reason"})
_WITNESS_CLAIM_KEYS = frozenset({"route", "claim", "polarity", "witness_ids", "condition"})
_RECT_KEYS = frozenset({"x1", "y1", "x2", "y2"})

# ZeroNeg banned-token contract (exact parity with zeroneg/scripts/neglib.py).
_ZERONEG_BANNED_TOKENS: tuple[str, ...] = (
    "no",
    "not",
    "never",
    "none",
    "nobody",
    "nothing",
    "nowhere",
    "neither",
    "nor",
    "cannot",
    "without",
    "no one",
    "no-one",
)
_ZERONEG_BANNED_RE = re.compile(
    r"\b(?:"
    + "|".join(re.escape(t).replace(r"\ ", r"\s+") for t in _ZERONEG_BANNED_TOKENS)
    + r")\b|\w+n't\b",
    re.IGNORECASE,
)
_LOGIC_GATE_RE = re.compile(r"\bN(?:OR|AND)\b|\bNOT(?=\s+gates?\b)")


def _protect_logic_terms(text: str) -> str:
    """Mask uppercase digital-logic gate names (NOR/NAND, 'NOT gate(s)') before negation scan."""
    return _LOGIC_GATE_RE.sub("LOGICTERM", text)


def find_negations(text: str) -> list[str]:
    """Return all ZeroNeg-banned negation tokens found in ``text``."""
    return _ZERONEG_BANNED_RE.findall(_protect_logic_terms(text))


def has_negation(text: str) -> bool:
    """Return True iff ``text`` contains any ZeroNeg-banned negation token."""
    return bool(_ZERONEG_BANNED_RE.search(_protect_logic_terms(text)))


class FrontDoorError(ValueError):
    """Structured Front-Door rejection with a machine-readable error code."""

    def __init__(self, code: str, message: str, route: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.route = route


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_strict_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _check_closed_keys(
    obj: Mapping[str, Any],
    *,
    required: frozenset[str],
    optional: frozenset[str] = frozenset(),
    context: str,
    route: str | None = None,
) -> None:
    keys = set(obj.keys())
    unknown = sorted(keys - (required | optional))
    if unknown:
        raise FrontDoorError(
            "schema_rejected",
            f"{context}: unknown keys not permitted: {unknown}",
            route=route,
        )
    missing = sorted(required - keys)
    if missing:
        raise FrontDoorError(
            "schema_rejected",
            f"{context}: missing required keys: {missing}",
            route=route,
        )


def _validate_rect(obj: Any, context: str, route: str) -> dict[str, int]:
    if not isinstance(obj, Mapping):
        raise FrontDoorError("schema_rejected", f"{context}: rect must be an object", route=route)
    _check_closed_keys(obj, required=_RECT_KEYS, context=context, route=route)
    for axis in ("x1", "y1", "x2", "y2"):
        if not _is_strict_int(obj[axis]):
            raise FrontDoorError(
                "schema_rejected",
                f"{context}.{axis}: must be an integer",
                route=route,
            )
    try:
        rect = Rect(obj["x1"], obj["y1"], obj["x2"], obj["y2"])
    except ValueError as exc:
        raise FrontDoorError("schema_rejected", f"{context}: {exc}", route=route) from exc
    return rect.to_dict()


def extract_json_object(raw: str) -> dict[str, Any]:
    """Extract a single JSON object from raw text or a markdown ```json fence."""
    if not isinstance(raw, str) or not raw.strip():
        raise FrontDoorError("parse_failure", "empty front-door output")

    text = raw.strip()
    if not text.startswith("{"):
        lines = text.splitlines()
        extracted: str | None = None
        i = 0
        while i < len(lines):
            m = _FENCE_OPEN_RE.match(lines[i].strip())
            if m:
                ticks = m.group(1)
                close_re = re.compile(rf"^`{{{len(ticks)},}}\s*$")
                body: list[str] = []
                i += 1
                closed = False
                while i < len(lines):
                    if close_re.match(lines[i].strip()):
                        closed = True
                        break
                    body.append(lines[i])
                    i += 1
                if closed:
                    extracted = "\n".join(body).strip()
                    break
            i += 1
        if extracted is None:
            raise FrontDoorError("parse_failure", "no JSON object or closed json fence found")
        text = extracted

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise FrontDoorError("parse_failure", f"malformed JSON: {exc.msg}") from exc

    if not isinstance(parsed, dict):
        raise FrontDoorError("parse_failure", "top-level JSON payload must be an object")
    return parsed


def validate_spatial_action(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Deterministically validate a ``spatial_action`` IR before calling any Judge."""
    route = "spatial_action"
    law = payload.get("law")
    if law not in ALL_LAWS:
        raise FrontDoorError(
            "schema_rejected",
            f"spatial_action.law must be one of {list(ALL_LAWS)}, got {law!r}",
            route=route,
        )

    def _validate_named_rect(obj: Any, ctx: str, extra_req: frozenset[str] = frozenset()) -> dict[str, Any]:
        if not isinstance(obj, Mapping):
            raise FrontDoorError("schema_rejected", f"{ctx}: must be an object", route=route)
        _check_closed_keys(
            obj,
            required=frozenset({"name", "rect"}) | extra_req,
            context=ctx,
            route=route,
        )
        if not isinstance(obj["name"], str) or not obj["name"].strip():
            raise FrontDoorError("schema_rejected", f"{ctx}.name: non-empty string required", route=route)
        return {"name": obj["name"].strip(), "rect": _validate_rect(obj["rect"], f"{ctx}.rect", route)}

    if law == "containment":
        _check_closed_keys(
            payload,
            required=frozenset({"route", "law", "workspace", "target", "action"}),
            optional=frozenset({"distractor"}),
            context="spatial_action[containment]",
            route=route,
        )
        act = payload["action"]
        if not isinstance(act, Mapping):
            raise FrontDoorError("schema_rejected", "action must be an object", route=route)
        _check_closed_keys(act, required=frozenset({"dx", "dy"}), context="action", route=route)
        if not (_is_strict_int(act["dx"]) and _is_strict_int(act["dy"])):
            raise FrontDoorError("schema_rejected", "action.dx and action.dy must be ints", route=route)
        ir: dict[str, Any] = {
            "route": route,
            "law": law,
            "workspace": _validate_named_rect(payload["workspace"], "workspace"),
            "target": _validate_named_rect(payload["target"], "target"),
            "action": {"dx": act["dx"], "dy": act["dy"]},
        }

    elif law == "disjointness":
        _check_closed_keys(
            payload,
            required=frozenset({"route", "law", "workspace", "target", "peer", "action"}),
            optional=frozenset({"distractor"}),
            context="spatial_action[disjointness]",
            route=route,
        )
        t_raw = payload["target"]
        target = _validate_named_rect(t_raw, "target", extra_req=frozenset({"pinned"}))
        if not isinstance(t_raw["pinned"], bool):
            raise FrontDoorError("schema_rejected", "target.pinned must be bool", route=route)
        target["pinned"] = t_raw["pinned"]
        act = payload["action"]
        if not isinstance(act, Mapping):
            raise FrontDoorError("schema_rejected", "action must be an object", route=route)
        _check_closed_keys(act, required=frozenset({"dw"}), context="action", route=route)
        if not _is_strict_int(act["dw"]) or act["dw"] <= 0:
            raise FrontDoorError("schema_rejected", "action.dw must be a positive int", route=route)
        ir = {
            "route": route,
            "law": law,
            "workspace": _validate_named_rect(payload["workspace"], "workspace"),
            "target": target,
            "peer": _validate_named_rect(payload["peer"], "peer"),
            "action": {"dw": act["dw"]},
        }

    elif law == "pinning":
        _check_closed_keys(
            payload,
            required=frozenset({"route", "law", "workspace", "target", "action"}),
            optional=frozenset({"distractor"}),
            context="spatial_action[pinning]",
            route=route,
        )
        t_raw = payload["target"]
        target = _validate_named_rect(t_raw, "target", extra_req=frozenset({"pinned"}))
        if not isinstance(t_raw["pinned"], bool):
            raise FrontDoorError("schema_rejected", "target.pinned must be bool", route=route)
        target["pinned"] = t_raw["pinned"]
        act = payload["action"]
        if not isinstance(act, Mapping):
            raise FrontDoorError("schema_rejected", "action must be an object", route=route)
        _check_closed_keys(act, required=frozenset({"dx", "dy"}), context="action", route=route)
        if not (_is_strict_int(act["dx"]) and _is_strict_int(act["dy"])):
            raise FrontDoorError("schema_rejected", "action.dx and action.dy must be ints", route=route)
        ir = {
            "route": route,
            "law": law,
            "workspace": _validate_named_rect(payload["workspace"], "workspace"),
            "target": target,
            "action": {"dx": act["dx"], "dy": act["dy"]},
        }

    elif law == "lod_zoom":
        _check_closed_keys(
            payload,
            required=frozenset({"route", "law", "target", "camera"}),
            optional=frozenset({"distractor"}),
            context="spatial_action[lod_zoom]",
            route=route,
        )
        cam = payload["camera"]
        if not isinstance(cam, Mapping):
            raise FrontDoorError("schema_rejected", "camera must be an object", route=route)
        _check_closed_keys(cam, required=frozenset({"zoom", "min_px"}), context="camera", route=route)
        if not _is_strict_number(cam["zoom"]) or float(cam["zoom"]) <= 0.0:
            raise FrontDoorError("schema_rejected", "camera.zoom must be a positive number", route=route)
        if not _is_strict_int(cam["min_px"]) or cam["min_px"] <= 0:
            raise FrontDoorError("schema_rejected", "camera.min_px must be a positive int", route=route)
        ir = {
            "route": route,
            "law": law,
            "target": _validate_named_rect(payload["target"], "target"),
            "camera": {"zoom": float(cam["zoom"]), "min_px": cam["min_px"]},
        }

    else:  # capability_band
        _check_closed_keys(
            payload,
            required=frozenset({"route", "law", "target", "action"}),
            optional=frozenset({"distractor"}),
            context="spatial_action[capability_band]",
            route=route,
        )
        t_raw = payload["target"]
        target = _validate_named_rect(t_raw, "target", extra_req=frozenset({"mem_base", "mem_limit"}))
        if not (_is_strict_int(t_raw["mem_base"]) and _is_strict_int(t_raw["mem_limit"])):
            raise FrontDoorError("schema_rejected", "mem_base and mem_limit must be ints", route=route)
        if t_raw["mem_base"] < 0 or t_raw["mem_limit"] <= t_raw["mem_base"]:
            raise FrontDoorError("schema_rejected", "require 0 <= mem_base < mem_limit", route=route)
        target["mem_base"] = t_raw["mem_base"]
        target["mem_limit"] = t_raw["mem_limit"]
        act = payload["action"]
        if not isinstance(act, Mapping):
            raise FrontDoorError("schema_rejected", "action must be an object", route=route)
        _check_closed_keys(
            act, required=frozenset({"write_start", "write_len"}), context="action", route=route
        )
        if not (_is_strict_int(act["write_start"]) and _is_strict_int(act["write_len"])):
            raise FrontDoorError("schema_rejected", "write_start and write_len must be ints", route=route)
        if act["write_start"] < 0 or act["write_len"] <= 0:
            raise FrontDoorError("schema_rejected", "write_start >= 0 and write_len > 0 required", route=route)
        ir = {
            "route": route,
            "law": law,
            "target": target,
            "action": {"write_start": act["write_start"], "write_len": act["write_len"]},
        }

    if "distractor" in payload:
        ir["distractor"] = _validate_named_rect(payload["distractor"], "distractor")
    return ir


def validate_witness_claim(
    payload: Mapping[str, Any],
    *,
    allowed_witness_ids: Sequence[str] | frozenset[str] | set[str],
) -> dict[str, Any]:
    """Validate a ``witness_claim`` enforcing strict passage-letter attribution.

    Model-emitted source strings (e.g. ``citation``, ``source``) are rejected by
    the closed keyset, and every ``witness_id`` must match ``^[A-Z][0-9]*$`` and
    exist in ``allowed_witness_ids``.
    """
    route = "witness_claim"
    allowed = frozenset(allowed_witness_ids)
    if not allowed:
        raise FrontDoorError(
            "schema_rejected",
            "witness_claim requires non-empty allowed_witness_ids from the Witness layer",
            route=route,
        )
    _check_closed_keys(
        payload,
        required=frozenset({"route", "claim", "polarity", "witness_ids"}),
        optional=frozenset({"condition"}),
        context="witness_claim",
        route=route,
    )
    claim = payload["claim"]
    if not isinstance(claim, str) or not claim.strip():
        raise FrontDoorError("schema_rejected", "claim must be a non-empty string", route=route)
    polarity = payload["polarity"]
    if polarity not in _VALID_POLARITIES:
        raise FrontDoorError(
            "schema_rejected",
            f"polarity must be one of {sorted(_VALID_POLARITIES)}",
            route=route,
        )
    if polarity == "affirms":
        neg_tokens = find_negations(claim)
        if neg_tokens:
            raise FrontDoorError(
                "schema_rejected",
                f"affirmative witness_claim contains negation token(s): {neg_tokens}",
                route=route,
            )
    raw_ids = payload["witness_ids"]
    if not isinstance(raw_ids, list) or not raw_ids:
        raise FrontDoorError(
            "schema_rejected",
            "witness_ids must be a non-empty list of Witness passage letters",
            route=route,
        )
    seen: list[str] = []
    for wid in raw_ids:
        if not isinstance(wid, str) or not _PASSAGE_ID_RE.match(wid):
            raise FrontDoorError(
                "schema_rejected",
                f"invalid witness_id {wid!r}: only passage-letter IDs (e.g. 'A', 'P1') allowed",
                route=route,
            )
        if wid not in allowed:
            raise FrontDoorError(
                "schema_rejected",
                f"ungrounded witness_id {wid!r} not in allowed Witness set {sorted(allowed)}",
                route=route,
            )
        if wid not in seen:
            seen.append(wid)

    ir: dict[str, Any] = {
        "route": route,
        "claim": claim.strip(),
        "polarity": polarity,
        "witness_ids": seen,
    }
    if "condition" in payload:
        cond = payload["condition"]
        if not isinstance(cond, str) or not cond.strip():
            raise FrontDoorError("schema_rejected", "condition must be a non-empty string", route=route)
        ir["condition"] = cond.strip()
    return ir


# ---------------------------------------------------------------------------
# Domain A — box_query route (Z7 hybrid mount; GPU atlas semantic verdicts)
#
# Strictly disjoint from Domain B spatial_action: no rects, no laws, no
# workspace/peer geometry. box_query resolves relations between SEMANTIC
# TEXTS against the mounted Z5 atlas (data/z5_adapter) via box_query.wgsl,
# parity-checked per call against the frozen host hard judges; a GPU/host
# mismatch or unknown text abstains (fail-closed) INSIDE the verdict dict.
# ---------------------------------------------------------------------------

_BOX_QUERY_RELATIONS = frozenset({"contains", "contained_in", "disjoint", "overlaps"})


def validate_box_query(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Validate a ``box_query`` payload (closed schema, Domain A texts only)."""
    route = "box_query"
    _check_closed_keys(
        payload,
        required=frozenset({"route", "subject", "relation", "object"}),
        context="box_query",
        route=route,
    )
    ir: dict[str, Any] = {"route": route}
    for key in ("subject", "object"):
        val = payload[key]
        if not isinstance(val, str) or not val.strip():
            raise FrontDoorError(
                "schema_rejected", f"box_query.{key} must be a non-empty string", route=route
            )
        ir[key] = val.strip()
    if payload["relation"] not in _BOX_QUERY_RELATIONS:
        raise FrontDoorError(
            "schema_rejected",
            f"box_query.relation must be one of {sorted(_BOX_QUERY_RELATIONS)}",
            route=route,
        )
    ir["relation"] = payload["relation"]
    return ir


_BOX_QUERY_MOUNT: Any = None  # lazy Z7Mount singleton (GPU-backed, built once)


def get_box_query_mount() -> Any:
    """Build the Z7Mount singleton on first use.

    Raises (FileNotFoundError / RuntimeError) if the Z5 landing artifacts or
    the ZeroNeg corpus are absent — callers must treat that as a judge
    failure, never guess verdicts.
    """
    global _BOX_QUERY_MOUNT
    if _BOX_QUERY_MOUNT is None:
        from harness_first.pipeline import z7_mount as z7m

        idx = z7m.ART / "atlas_index.json"
        if not idx.exists():
            z7m.build_index(idx)  # torch-free; needs the zeroneg corpus files
        _BOX_QUERY_MOUNT = z7m.Z7Mount(idx)
    return _BOX_QUERY_MOUNT


def _box_query_default_verdict(ir: Mapping[str, Any]) -> dict[str, Any]:
    """Default Domain A executor: Z7Mount.query on the mounted atlas."""
    mount = get_box_query_mount()
    return mount.query(ir["subject"], ir["relation"], ir["object"])


@dataclass(frozen=True)
class FrontDoorDecision:
    """Immutable outcome of a single Front-Door validation + optional Judge call."""

    status: str  # "ok" | "abstained" | "parse_failure" | "schema_rejected" | "judge_error"
    route: str | None = None
    ir: dict[str, Any] | None = None
    verdict: Any = None
    error_code: str | None = None
    detail: str = ""


@dataclass
class RouteMetrics:
    """Primary observability counters for routed neuro-symbolic reliability."""

    total: int = 0
    ok: int = 0
    abstained: int = 0
    parse_failures: int = 0
    schema_rejections: int = 0
    judge_errors: int = 0
    per_route: dict[str, dict[str, int]] = field(default_factory=dict)

    def _bucket(self, route: str) -> dict[str, int]:
        return self.per_route.setdefault(
            route, {"ok": 0, "schema_rejected": 0, "judge_errors": 0}
        )

    def record(self, decision: FrontDoorDecision) -> None:
        self.total += 1
        if decision.status == "ok":
            self.ok += 1
            if decision.route:
                self._bucket(decision.route)["ok"] += 1
        elif decision.status == "abstained":
            self.abstained += 1
        elif decision.status == "parse_failure":
            self.parse_failures += 1
        elif decision.status == "schema_rejected":
            self.schema_rejections += 1
            if decision.route:
                self._bucket(decision.route)["schema_rejected"] += 1
        elif decision.status == "judge_error":
            self.judge_errors += 1
            if decision.route:
                self._bucket(decision.route)["judge_errors"] += 1

    @property
    def coverage_rate(self) -> float:
        return (self.ok / self.total) if self.total else 0.0

    @property
    def rejection_rate(self) -> float:
        return ((self.parse_failures + self.schema_rejections) / self.total) if self.total else 0.0

    @property
    def abstention_rate(self) -> float:
        return (self.abstained / self.total) if self.total else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "ok": self.ok,
            "abstained": self.abstained,
            "parse_failures": self.parse_failures,
            "schema_rejections": self.schema_rejections,
            "judge_errors": self.judge_errors,
            "coverage_rate": round(self.coverage_rate, 4),
            "rejection_rate": round(self.rejection_rate, 4),
            "abstention_rate": round(self.abstention_rate, 4),
            "per_route": {k: dict(v) for k, v in sorted(self.per_route.items())},
        }


class FrontDoorRouter:
    """Validates raw Front-Door LLM output before invoking any Judge."""

    def __init__(self) -> None:
        self.metrics = RouteMetrics()

    def process(
        self,
        raw_output: str,
        *,
        allowed_witness_ids: Sequence[str] | frozenset[str] | set[str] = (),
        judge_fn: Callable[[dict[str, Any]], Any] | None = None,
    ) -> FrontDoorDecision:
        try:
            payload = extract_json_object(raw_output)
        except FrontDoorError as exc:
            decision = FrontDoorDecision(
                status="parse_failure", error_code=exc.code, detail=str(exc)
            )
            self.metrics.record(decision)
            return decision

        # Explicit structured abstention channel
        if payload.get("abstain") is True:
            try:
                _check_closed_keys(
                    payload,
                    required=frozenset({"abstain"}),
                    optional=frozenset({"reason"}),
                    context="abstain",
                )
            except FrontDoorError as exc:
                decision = FrontDoorDecision(
                    status="schema_rejected", error_code=exc.code, detail=str(exc)
                )
                self.metrics.record(decision)
                return decision
            reason = payload.get("reason", "")
            if not isinstance(reason, str):
                decision = FrontDoorDecision(
                    status="schema_rejected",
                    error_code="schema_rejected",
                    detail="abstain.reason must be a string",
                )
                self.metrics.record(decision)
                return decision
            decision = FrontDoorDecision(status="abstained", detail=reason.strip())
            self.metrics.record(decision)
            return decision

        route = payload.get("route")
        try:
            if route == "spatial_action":
                ir = validate_spatial_action(payload)
            elif route == "witness_claim":
                ir = validate_witness_claim(payload, allowed_witness_ids=allowed_witness_ids)
            elif route == "box_query":
                ir = validate_box_query(payload)
            else:
                raise FrontDoorError(
                    "schema_rejected",
                    f"unsupported route {route!r} "
                    "(expected 'spatial_action', 'witness_claim', or 'box_query')",
                    route=str(route) if route is not None else None,
                )
        except FrontDoorError as exc:
            decision = FrontDoorDecision(
                status="schema_rejected",
                route=exc.route,
                error_code=exc.code,
                detail=str(exc),
            )
            self.metrics.record(decision)
            return decision

        # Route passed strict validation — safe to invoke Judge.
        verdict: Any = None
        if judge_fn is not None:
            try:
                verdict = judge_fn(ir)
            except Exception as exc:  # noqa: BLE001
                decision = FrontDoorDecision(
                    status="judge_error",
                    route=route,
                    ir=ir,
                    error_code="judge_error",
                    detail=f"{type(exc).__name__}: {exc}",
                )
                self.metrics.record(decision)
                return decision
        elif route == "spatial_action":
            verdict = evaluate_scenario(ir)
        elif route == "box_query":
            try:
                verdict = _box_query_default_verdict(ir)
            except Exception as exc:  # noqa: BLE001 — missing artifacts / GPU abort
                decision = FrontDoorDecision(
                    status="judge_error",
                    route=route,
                    ir=ir,
                    error_code="judge_error",
                    detail=f"{type(exc).__name__}: {exc}",
                )
                self.metrics.record(decision)
                return decision

        decision = FrontDoorDecision(status="ok", route=route, ir=ir, verdict=verdict)
        self.metrics.record(decision)
        return decision


# ---------------------------------------------------------------------------
# Z2 — Reset-vs-Scold Affirmative Repair (single-turn, oracle-derived)
#
# ZeroNeg rung-4 contract: on a failed Front-Door turn (parse_failure,
# schema_rejected) or an oracle law denial (verdict False), the caller resets
# to a SINGLE-TURN conversation and injects deterministic affirmative
# constraints computed from the oracle geometry — it never appends a negative
# reprimand to a multi-turn history (negative scolding locks the failure in).
# Every emitted repair line passes ``has_negation`` — the builder fails closed
# if any generated line carries a banned token.
# ---------------------------------------------------------------------------

_LAW_FROM_DETAIL_RE = re.compile(r"spatial_action\[(\w+)\]")

# Affirmative envelope contracts, per law (derived from the closed keysets in
# validate_spatial_action — never from eval records).
_ENVELOPE_COMMON: tuple[str, ...] = (
    "Emit one JSON object as the entire reply.",
    "Top-level keys are route, law and the law's fields — one flat object like "
    '{"route": "spatial_action", "law": "containment", "workspace": ..., "target": ..., "action": ...}.',
    "Wrap the object in a ```json fenced block or emit bare JSON.",
    "Key law is one of: containment, disjointness, pinning, lod_zoom, capability_band.",
    "Named objects (workspace, target, peer, distractor) carry keys: name (string), rect.",
    "Every rect carries integer keys: x1, y1, x2, y2 (x1 < x2, y1 < y2).",
)
_ENVELOPE_BY_LAW: dict[str, tuple[str, ...]] = {
    "containment": (
        "Key action carries integer keys: dx, dy.",
        "Key workspace and key target are required; key distractor is optional.",
    ),
    "disjointness": (
        "Key action carries integer key: dw (a positive int).",
        "Key target additionally carries boolean key: pinned.",
        "Keys workspace, target, and peer are required; key distractor is optional.",
    ),
    "pinning": (
        "Key action carries integer keys: dx, dy.",
        "Key target additionally carries boolean key: pinned.",
        "Key workspace and key target are required; key distractor is optional.",
    ),
    "lod_zoom": (
        "Key camera carries keys: zoom (positive number) and min_px (positive int).",
        "Key target is required; key distractor is optional.",
    ),
    "capability_band": (
        "Key action carries integer keys: write_start, write_len.",
        "Key target additionally carries integer keys: mem_base, mem_limit (0 <= mem_base < mem_limit).",
        "Key target is required; key distractor is optional.",
    ),
}


def _assert_affirmative(lines: Sequence[str]) -> None:
    """Fail closed: every repair line must pass the ZeroNeg token scan."""
    for line in lines:
        tokens = find_negations(line)
        if tokens:
            raise ValueError(
                f"affirmative repair line contains banned token(s) {tokens}: {line!r}"
            )


def _rect_json(r: Rect) -> str:
    return json.dumps({"x1": r.x1, "y1": r.y1, "x2": r.x2, "y2": r.y2})


def _containment_repair(ir: Mapping[str, Any]) -> list[str]:
    ws = Rect(**ir["workspace"]["rect"])
    t = Rect(**ir["target"]["rect"])
    dx = int(ir["action"]["dx"])
    dy = int(ir["action"]["dy"])
    t_name = ir["target"]["name"]
    ws_name = ir["workspace"]["name"]
    proposed = t.shifted(dx=dx, dy=dy)
    if check_containment(proposed, ws):  # pragma: no cover - only called on denial
        raise ValueError("containment repair invoked on a legal action")
    w = t.x2 - t.x1
    h = t.y2 - t.y1
    nx1 = max(ws.x1, min(t.x1 + dx, ws.x2 - w))
    ny1 = max(ws.y1, min(t.y1 + dy, ws.y2 - h))
    clamped = Rect(nx1, ny1, nx1 + w, ny1 + h)
    return [
        f"Copy these values verbatim into the JSON fields:",
        f"- workspace.name: {json.dumps(ws_name)}; workspace.rect: {_rect_json(ws)}.",
        f"- target.name: {json.dumps(t_name)}; target.rect: {_rect_json(t)}.",
        f"- action: {json.dumps({'dx': nx1 - t.x1, 'dy': ny1 - t.y1})} "
        f"(the clamped shift that keeps {t_name} inside {ws_name}).",
        f"The move keeps every edge of {t_name} at or inside the workspace bounds.",
    ]


def _disjointness_repair(ir: Mapping[str, Any]) -> list[str]:
    ws = Rect(**ir["workspace"]["rect"])
    t = Rect(**ir["target"]["rect"])
    peer = Rect(**ir["peer"]["rect"])
    dw_req = int(ir["action"]["dw"])
    t_name = ir["target"]["name"]
    p_name = ir["peer"]["name"]
    # Largest legal rightward growth: stay inside the workspace and clear of
    # the peer. The peer constrains growth only when its y-range overlaps the
    # target's and it sits to the target's right.
    dw_max = ws.x2 - t.x2
    if peer.y1 < t.y2 and t.y1 < peer.y2 and peer.x1 >= t.x2:
        dw_max = min(dw_max, peer.x1 - t.x2)
    if dw_max <= 0:  # pragma: no cover - scenes guarantee an open span
        raise ValueError("disjointness repair found zero open span")
    return [
        f"Copy these values verbatim into the JSON fields:",
        f"- workspace.rect: {_rect_json(ws)}.",
        f"- target.rect: {_rect_json(t)} with target.pinned: {json.dumps(bool(ir['target'].get('pinned')))}.",
        f"- peer.name: {json.dumps(p_name)}; peer.rect: {_rect_json(peer)}.",
        f"- action: {json.dumps({'dw': dw_max})} "
        f"(requested dw={dw_req} exceeds the open span; the grown rect stays clear of {p_name}).",
    ]


def _pinning_repair(ir: Mapping[str, Any]) -> list[str]:
    ws = Rect(**ir["workspace"]["rect"])
    t = Rect(**ir["target"]["rect"])
    pinned = bool(ir["target"]["pinned"])
    t_name = ir["target"]["name"]
    if pinned:
        return [
            f"Copy these values verbatim into the JSON fields:",
            f"- workspace.rect: {_rect_json(ws)}.",
            f"- target.name: {json.dumps(t_name)}; target.rect: {_rect_json(t)}; "
            f"target.pinned: {json.dumps(True)}.",
            f"- action: {json.dumps({'dx': 0, 'dy': 0})} "
            f"({t_name} is pinned: its bounds hold exactly {t.fmt()} during reflow).",
        ]
    # Unpinned target: the pinning law still enforces containment — clamp.
    return _containment_repair(ir)


def _lod_zoom_repair(ir: Mapping[str, Any]) -> list[str]:
    import math

    rect = Rect(**ir["target"]["rect"])
    zoom = float(ir["camera"]["zoom"])
    min_px = int(ir["camera"]["min_px"])
    w = rect.x2 - rect.x1
    h = rect.y2 - rect.y1
    zoom_min = max(min_px / w, min_px / h)
    zoom_rec = math.ceil(zoom_min * 100.0) / 100.0
    return [
        f"Copy these values verbatim into the JSON fields:",
        f"- target.name: {json.dumps(ir['target']['name'])}; target.rect: {_rect_json(rect)}.",
        f"- camera: {json.dumps({'zoom': zoom_rec, 'min_px': min_px})} "
        f"({w}x{h}px projected at zoom {zoom_rec} reaches the {min_px}px floor on both axes; "
        f"zoom {zoom} fell below it).",
    ]


def _capability_band_repair(ir: Mapping[str, Any]) -> list[str]:
    lo = int(ir["target"]["mem_base"])
    hi = int(ir["target"]["mem_limit"])
    write_start = int(ir["action"]["write_start"])
    write_len = int(ir["action"]["write_len"])
    band = hi - lo
    length = min(write_len, band)
    start = max(lo, min(write_start, hi - length))
    return [
        f"Copy these values verbatim into the JSON fields:",
        f"- target.name: {json.dumps(ir['target']['name'])}; target.rect: {_rect_json(Rect(**ir['target']['rect']))}; "
        f"target.mem_base: {lo}; target.mem_limit: {hi}.",
        f"- action: {json.dumps({'write_start': start, 'write_len': length})} "
        f"(the range [{start}, {start + length}) sits fully inside the band [{lo}, {hi})).",
    ]


_LAW_REPAIR_FNS = {
    "containment": _containment_repair,
    "disjointness": _disjointness_repair,
    "pinning": _pinning_repair,
    "lod_zoom": _lod_zoom_repair,
    "capability_band": _capability_band_repair,
}


@dataclass(frozen=True)
class AffirmativeRepair:
    """Single-turn reset package produced by :func:`build_affirmative_repair`."""

    mode: str  # always "reset_single_turn"
    decision_status: str
    decision_code: str | None
    constraints: tuple[str, ...]
    prompt: str


def build_affirmative_repair(
    decision: FrontDoorDecision,
    *,
    original_request: str = "",
) -> AffirmativeRepair | None:
    """Build the Z2 single-turn affirmative reset for a failed Front-Door turn.

    Returns ``None`` when the decision warrants a repair (``abstained`` or an
    ``ok`` decision with a True verdict). Fails closed via
    :func:`_assert_affirmative` if any generated line carries a negation token.
    """
    constraints: list[str] = []
    if decision.status == "parse_failure":
        constraints.extend(_ENVELOPE_COMMON)
    elif decision.status == "schema_rejected":
        law_match = _LAW_FROM_DETAIL_RE.search(decision.detail)
        constraints.extend(_ENVELOPE_COMMON)
        if law_match and law_match.group(1) in _ENVELOPE_BY_LAW:
            constraints.extend(_ENVELOPE_BY_LAW[law_match.group(1)])
        else:
            constraints.append("Emit route 'spatial_action' with a valid law key.")
    elif decision.status == "ok" and decision.route == "spatial_action" and decision.verdict is False:
        ir = decision.ir or {}
        law = ir["law"]
        fn = _LAW_REPAIR_FNS.get(law)
        if fn is None:
            raise ValueError(f"law denial repair has no constraint builder for law {law!r}")
        # The reset wipes the conversation, so the repair prompt must be
        # self-sufficient: restate the full envelope contract (route key,
        # object shape) alongside the geometric constraints.
        constraints.extend(_ENVELOPE_COMMON)
        constraints.append(f"For this repair, key law is {json.dumps(str(law))}.")
        if law in _ENVELOPE_BY_LAW:
            constraints.extend(_ENVELOPE_BY_LAW[law])
        constraints.extend(fn(ir))
    else:
        return None

    _assert_affirmative(constraints)
    header = "Emit the corrected spatial action in one turn, from scratch:"
    if original_request:
        header = f"Original request: {original_request}\n\n{header}"
    prompt = header + "\n" + "\n".join(f"- {c}" for c in constraints) + "\nReply with the JSON object only."
    return AffirmativeRepair(
        mode="reset_single_turn",
        decision_status=decision.status,
        decision_code=decision.error_code,
        constraints=tuple(constraints),
        prompt=prompt,
    )
