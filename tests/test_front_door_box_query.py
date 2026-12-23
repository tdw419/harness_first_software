"""Front-door box_query route (Z7 hybrid mount) tests.

Domain A/Domain B disjointness is asserted in BOTH directions: rect geometry
may never enter box_query, and semantic texts may never enter spatial_action.
GPU-dependent paths are covered by a real integration probe, skipped when the
Z5 artifacts or wgpu are unavailable.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from harness_first.pipeline import front_door as fd
from harness_first.pipeline.front_door import (
    FrontDoorError,
    FrontDoorRouter,
    validate_box_query,
)


def _payload(**over) -> dict:
    p = {
        "route": "box_query",
        "subject": "  the server room is unlocked  ",
        "relation": "contains",
        "object": "the door is open",
    }
    p.update(over)
    return p


class StubMount:
    """Deterministic stand-in for Z7Mount (no GPU, no artifacts)."""

    def __init__(self, verdict: str = "true") -> None:
        self.verdict = verdict
        self.calls: list[tuple[str, str, str]] = []

    def query(self, subject: str, relation: str, obj: str) -> dict:
        self.calls.append((subject, relation, obj))
        return {"verdict": self.verdict, "route": "box_query", "relation": relation}

    def as_judge_fn(self):
        """Adapter matching the router's judge_fn(ir) contract."""
        return lambda ir: self.query(ir["subject"], ir["relation"], ir["object"])


class TestSchema:
    def test_valid_payload_normalizes(self) -> None:
        ir = validate_box_query(_payload())
        assert ir == {
            "route": "box_query",
            "subject": "the server room is unlocked",  # stripped
            "relation": "contains",
            "object": "the door is open",
        }

    def test_closed_schema_rejects_extra_key(self) -> None:
        with pytest.raises(FrontDoorError):
            validate_box_query(_payload(source="P1"))  # citation smuggling

    def test_closed_schema_rejects_missing_key(self) -> None:
        p = _payload()
        del p["object"]
        with pytest.raises(FrontDoorError):
            validate_box_query(p)

    def test_unknown_relation_rejected(self) -> None:
        with pytest.raises(FrontDoorError):
            validate_box_query(_payload(relation="approximates"))

    def test_non_string_subject_rejected(self) -> None:
        with pytest.raises(FrontDoorError):
            validate_box_query(_payload(subject={"name": "x", "rect": {}}))

    def test_all_four_relations_valid(self) -> None:
        for rel in ("contains", "contained_in", "disjoint", "overlaps"):
            assert validate_box_query(_payload(relation=rel))["relation"] == rel


class TestDomainDisjointness:
    def test_rects_never_enter_box_query(self) -> None:
        # A spatial_action-shaped payload rerouted to box_query must be rejected.
        smuggled = _payload(law="containment", workspace={"name": "w", "rect": {"x1": 0, "y1": 0, "x2": 10, "y2": 10}})
        with pytest.raises(FrontDoorError):
            validate_box_query(smuggled)
        router = FrontDoorRouter()
        d = router.process(json.dumps(smuggled))
        assert d.status == "schema_rejected"

    def test_texts_never_enter_spatial_action(self) -> None:
        router = FrontDoorRouter()
        d = router.process(json.dumps(_payload(route="spatial_action")))
        assert d.status == "schema_rejected"
        assert d.route == "spatial_action"

    def test_unknown_route_error_lists_all_three(self) -> None:
        router = FrontDoorRouter()
        d = router.process(json.dumps({"route": "telepathy"}))
        assert d.status == "schema_rejected"
        assert "box_query" in d.detail


class TestRouterFlow:
    def test_judge_fn_passthrough_and_metrics(self) -> None:
        router = FrontDoorRouter()
        stub = StubMount("true")
        d = router.process(json.dumps(_payload()), judge_fn=stub.as_judge_fn())
        assert d.status == "ok" and d.route == "box_query"
        assert d.verdict["verdict"] == "true"
        # judge received the normalized IR (stripped subject)
        assert stub.calls[0][0] == "the server room is unlocked"
        assert router.metrics.per_route["box_query"]["ok"] == 1
        assert router.metrics.total == 1

    def test_judge_error_recorded(self) -> None:
        router = FrontDoorRouter()

        def boom(_ir):
            raise RuntimeError("atlas exploded")

        d = router.process(json.dumps(_payload()), judge_fn=boom)
        assert d.status == "judge_error"
        assert router.metrics.per_route["box_query"]["judge_errors"] == 1

    def test_mount_verdict_false_flows_as_ok(self) -> None:
        # A 'false' verdict is a legitimate answered verdict, not an abstention.
        router = FrontDoorRouter()
        stub = StubMount("false")
        d = router.process(json.dumps(_payload()), judge_fn=stub.as_judge_fn())
        assert d.status == "ok" and d.verdict["verdict"] == "false"

    def test_mount_abstain_flows_as_ok_with_verdict(self) -> None:
        # The mount's fail-closed abstain travels inside the verdict payload —
        # the explicit JSON abstain channel is a separate, pre-validation path.
        router = FrontDoorRouter()
        stub = StubMount("abstain")
        d = router.process(json.dumps(_payload()), judge_fn=stub.as_judge_fn())
        assert d.status == "ok" and d.verdict["verdict"] == "abstain"

    def test_default_executor_uses_lazy_mount(self, monkeypatch, tmp_path: Path) -> None:
        stub = StubMount("true")
        monkeypatch.setattr(fd, "_BOX_QUERY_MOUNT", stub)
        router = FrontDoorRouter()
        d = router.process(json.dumps(_payload()))
        assert d.status == "ok" and d.verdict["verdict"] == "true"
        assert stub.calls[0][1] == "contains"

    def test_default_executor_missing_artifacts_is_judge_error(
        self, monkeypatch, tmp_path: Path
    ) -> None:
        import harness_first.pipeline.z7_mount as z7m

        # Force the lazy singleton to rebuild against a missing artifact dir.
        monkeypatch.setattr(fd, "_BOX_QUERY_MOUNT", None)
        monkeypatch.setattr(z7m, "ART", tmp_path / "no_such_dir")
        router = FrontDoorRouter()
        try:
            d = router.process(json.dumps(_payload()))
            assert d.status == "judge_error"
            assert "FileNotFoundError" in d.detail
        finally:
            fd._BOX_QUERY_MOUNT = None  # never leak the poisoned singleton


@pytest.mark.skipif(
    not (Path("data/z5_adapter/atlas_index.json").exists()
         or Path("data/z5_adapter/z5_gpu_gate_input.json").exists()),
    reason="Z5 landing artifacts not present",
)
def test_gpu_integration_real_mount() -> None:
    pytest.importorskip("wgpu")
    fd._BOX_QUERY_MOUNT = None  # force a real GPU-backed mount
    try:
        router = FrontDoorRouter()
        m = fd.get_box_query_mount()
        t = m.texts[0]
        d = router.process(
            json.dumps({"route": "box_query", "subject": t, "relation": "contains", "object": t})
        )
        assert d.status == "ok"
        assert d.verdict["verdict"] == "true"
        assert d.verdict["gpu_host_parity"] is True
        assert d.verdict["containment"] == pytest.approx(1.0)
    finally:
        fd._BOX_QUERY_MOUNT = None
