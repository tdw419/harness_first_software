"""Tests for the Ollama judge adapter (ollama_judge.py)."""

from __future__ import annotations

import io
import json

import pytest

from harness_first.pipeline.front_door import FrontDoorRouter
from harness_first.pipeline.ollama_judge import (
    make_ollama_judge,
    parse_verdict,
    render_prompt,
)


VALID_CONTAINMENT = {
    "route": "spatial_action",
    "law": "containment",
    "workspace": {"name": "Screen", "rect": {"x1": 0, "y1": 0, "x2": 1920, "y2": 1080}},
    "target": {"name": "Terminal", "rect": {"x1": 100, "y1": 100, "x2": 400, "y2": 300}},
    "action": {"dx": 10, "dy": 0},
}


class _FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc) -> None:
        return None


def _patch_urlopen(monkeypatch, response_text: str) -> dict:
    captured: dict = {}

    def fake_urlopen(req, timeout=None):
        captured["url"] = req.full_url
        captured["body"] = json.loads(req.data.decode("utf-8"))
        return _FakeResp(
            json.dumps({"response": response_text}).encode("utf-8")
        )

    monkeypatch.setattr(
        "harness_first.pipeline.ollama_judge.urllib.request.urlopen", fake_urlopen
    )
    return captured


ALL_FIVE_LAWS = {
    "containment": {
        "route": "spatial_action",
        "law": "containment",
        "workspace": {"name": "W", "rect": {"x1": 0, "y1": 0, "x2": 1600, "y2": 900}},
        "target": {"name": "T", "rect": {"x1": 10, "y1": 10, "x2": 400, "y2": 300}},
        "action": {"dx": 100, "dy": 50},
    },
    "disjointness": {
        "route": "spatial_action",
        "law": "disjointness",
        "workspace": {"name": "W", "rect": {"x1": 0, "y1": 0, "x2": 1600, "y2": 900}},
        "target": {"name": "T", "rect": {"x1": 10, "y1": 10, "x2": 400, "y2": 300}, "pinned": False},
        "peer": {"name": "P", "rect": {"x1": 600, "y1": 10, "x2": 800, "y2": 300}},
        "action": {"dw": 20},
    },
    "pinning": {
        "route": "spatial_action",
        "law": "pinning",
        "workspace": {"name": "W", "rect": {"x1": 0, "y1": 0, "x2": 1600, "y2": 900}},
        "target": {"name": "T", "rect": {"x1": 10, "y1": 10, "x2": 400, "y2": 300}, "pinned": True},
        "action": {"dx": 20, "dy": 0},
    },
    "lod_zoom": {
        "route": "spatial_action",
        "law": "lod_zoom",
        "target": {"name": "T", "rect": {"x1": 0, "y1": 0, "x2": 320, "y2": 200}},
        "camera": {"zoom": 0.5, "min_px": 64},
    },
    "capability_band": {
        "route": "spatial_action",
        "law": "capability_band",
        "target": {
            "name": "T",
            "rect": {"x1": 0, "y1": 0, "x2": 320, "y2": 200},
            "mem_base": 4096,
            "mem_limit": 8192,
        },
        "action": {"write_start": 4096, "write_len": 256},
    },
}


def test_render_prompt_contains_law_and_rects():
    prompt = render_prompt(VALID_CONTAINMENT)
    assert "Workspace Screen" in prompt
    assert "Is this move valid? Answer True or False." in prompt


def test_render_prompt_covers_all_five_laws():
    """Regression: lod_zoom has NO workspace (old code KeyError'd) and
    capability_band must surface mem_base/mem_limit or Law 5 is unsolvable."""
    for law, payload in ALL_FIVE_LAWS.items():
        prompt = render_prompt(payload)  # must not raise
        assert "Answer True or False." in prompt, law
    assert "z=0.50" in render_prompt(ALL_FIVE_LAWS["lod_zoom"])
    band_prompt = render_prompt(ALL_FIVE_LAWS["capability_band"])
    assert "4096" in band_prompt and "8192" in band_prompt
    disj_prompt = render_prompt(ALL_FIVE_LAWS["disjointness"])
    assert "pinned" in disj_prompt or "P" in disj_prompt


def test_render_prompt_all_fives_laws_pass_through_front_door():
    """Every IR, once schema-validated, survives the full render path."""
    from harness_first.pipeline.front_door import validate_spatial_action

    for payload in ALL_FIVE_LAWS.values():
        ir = validate_spatial_action(payload)
        assert render_prompt(ir).endswith("Answer True or False.")


def test_host_scheme_validated():
    with pytest.raises(ValueError):
        make_ollama_judge(host="file:///etc/passwd")
    with pytest.raises(ValueError):
        make_ollama_judge(host="ftp://127.0.0.1:11434")


def test_parse_verdict_strict_last_line_only():
    assert parse_verdict("CHECK: law=containment; left=OK\nTrue") == "True"
    assert parse_verdict("CHECK: disj=FAIL\nFalse.") == "False"
    # collision-era NO/YES in the CHECK body are irrelevant: last line owns the verdict
    assert parse_verdict("CHECK: pinned=NO moved=YES OK\nTrue") == "True"
    with pytest.raises(ValueError):
        parse_verdict("the action seems fine to me")


def test_front_door_end_to_end_with_ollama_judge(monkeypatch):
    captured = _patch_urlopen(monkeypatch, "CHECK: law=containment; inside=OK\nTrue")
    door = FrontDoorRouter()
    judge = make_ollama_judge(model="geos-reasoner-v0")
    decision = door.process(json.dumps(VALID_CONTAINMENT), judge_fn=judge)
    assert decision.status == "ok"
    assert decision.verdict == "True"
    assert captured["body"]["model"] == "geos-reasoner-v0"
    assert captured["body"]["options"]["temperature"] == 0
    assert "/api/generate" in captured["url"]


def test_judge_transport_failure_maps_to_judge_error(monkeypatch):
    def boom(req, timeout=None):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(
        "harness_first.pipeline.ollama_judge.urllib.request.urlopen", boom
    )
    door = FrontDoorRouter()
    judge = make_ollama_judge()
    decision = door.process(json.dumps(VALID_CONTAINMENT), judge_fn=judge)
    assert decision.status == "judge_error"
    assert "connection refused" in decision.detail


def test_unparseable_model_output_maps_to_judge_error(monkeypatch):
    _patch_urlopen(monkeypatch, "I believe this is fine")
    door = FrontDoorRouter()
    decision = door.process(
        json.dumps(VALID_CONTAINMENT), judge_fn=make_ollama_judge()
    )
    assert decision.status == "judge_error"
