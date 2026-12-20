"""Tests for the 4-Panel Geometric Comic-Strip Reasoner & Loopback Server (Option C)."""
from __future__ import annotations

import json
from pathlib import Path
import threading
import urllib.request

import pytest

from harness_first.pipeline.comic_strip import (
    DECK_FX_WIRE_ENVELOPE,
    PRESET_SCENARIOS,
    NormalizedStripStore,
    _fit_deck_lines,
    build_comic_strip,
)
from harness_first.pipeline.comic_strip_server import start_server
from harness_first.pipeline.front_door import has_negation
from harness_first.pipeline.spatial_oracle import evaluate_scenario


def _assert_deck_fx_contract(deck_fx: dict) -> None:
    """Assert exact docs/DECK_FX_UI_SPEC.md wire-envelope & ASCII card contract."""
    env = deck_fx["wire_envelope"]
    assert env == DECK_FX_WIRE_ENVELOPE
    assert (env["win_w"], env["win_h"]) == (256, 200)
    assert env["n_pages"] == 4
    assert env["n_widgets"] == 32
    assert env["clr_counts"] == [0, 0, 0, 0]

    cards = deck_fx["cards"]
    assert len(cards) == 4
    assert [c["page"] for c in cards] == ["index", "card1", "card2", "card3"]
    assert [c["endpoint"] for c in cards] == [
        "api:deck_index",
        "api:deck_c1",
        "api:deck_c2",
        "api:deck_c3",
    ]
    for card in cards:
        assert len(card["header"]) <= 38
        assert 1 <= len(card["lines"]) <= 10
        for ch in card["header"]:
            assert 0x20 <= ord(ch) <= 0x7E
        for line in card["lines"]:
            assert len(line) <= 38, f"line exceeds 38 cols: {line!r}"
            for ch in line:
                assert 0x20 <= ord(ch) <= 0x7E, f"non-ASCII char {ch!r} in {line!r}"


def test_all_presets_run_real_pipeline_and_satisfy_deck_fx_and_z2_contracts() -> None:
    assert len(PRESET_SCENARIOS) == 6
    for preset in PRESET_SCENARIOS:
        strip = build_comic_strip(
            prompt=preset["prompt"],
            raw_front_door_output=preset["raw_front_door_output"],
            allowed_witness_ids=preset.get("allowed_witness_ids", ()),
            judge_fn=None,
            source_tag="preset",
        )
        assert strip["strip_sha256"].startswith("sha256:")
        assert strip["ext"]["x-store-role"] == "eval_only_never_train"
        _assert_deck_fx_contract(strip["deck_fx"])

        p1 = strip["panels"]["p1_framing"]
        p2 = strip["panels"]["p2_oracle_check"]
        p3 = strip["panels"]["p3_z2_repair"]

        if preset["id"] == "z1_negation_reject":
            assert p1["status"] == "schema_rejected"
            assert p1["z1_gate_rejected"] is True
            assert p2["oracle_verdict"] is None
            assert p3["triggered"] is True
            assert p3["all_affirmative"] is True
        elif preset["id"] == "lod_zoom_pass":
            assert p2["oracle_verdict"] is True
            assert p2["tone"] == "allow"
            assert p3["triggered"] is False
        else:
            # All 4 spatial denial presets trigger Z2 repair with oracle-legal repaired IR
            assert p2["oracle_verdict"] is False
            assert p2["tone"] == "deny"
            assert p3["triggered"] is True
            assert p3["all_affirmative"] is True
            for line in p3["constraints"]:
                assert has_negation(line) is False
            assert p3["repaired_ir"] is not None
            assert evaluate_scenario(p3["repaired_ir"]) is True
            assert p3["repaired_oracle_valid"] is True


def test_advisory_judge_never_overrides_oracle_truth_or_panel_tone() -> None:
    disjoint_preset = PRESET_SCENARIOS[0]  # oracle verdict is False (collision)

    def contradicting_judge(_ir: dict) -> str:
        return "True"  # deliberately contradicts deterministic oracle

    strip = build_comic_strip(
        prompt=disjoint_preset["prompt"],
        raw_front_door_output=disjoint_preset["raw_front_door_output"],
        judge_fn=contradicting_judge,
        judge_model="geos-reasoner-v0",
    )
    p2 = strip["panels"]["p2_oracle_check"]
    p4 = strip["panels"]["p4_verdict"]

    # Deterministic oracle owns verdict and panel color
    assert p2["oracle_verdict"] is False
    assert p2["tone"] == "deny"
    assert p4["verdict"] is False
    assert p4["tone"] == "deny"

    # Judge is recorded strictly as advisory with explicit mismatch flag
    adv = p2["advisory_judge"]
    assert adv["advisory_only"] is True
    assert adv["verdict"] is True
    assert adv["agrees_with_oracle"] is False
    assert "MISMATCH-ORACLE-WINS" in p2["advisory_label"]


def test_byte_deterministic_strip_sha256_and_normalized_store_leak_law(tmp_path: Path) -> None:
    preset = PRESET_SCENARIOS[1]
    s1 = build_comic_strip(
        prompt=preset["prompt"],
        raw_front_door_output=preset["raw_front_door_output"],
        eval_blocklist=True,
        source_tag="real_registry",
        scene_sha256="sha256:deadbeef",
    )
    s2 = build_comic_strip(
        prompt=preset["prompt"],
        raw_front_door_output=preset["raw_front_door_output"],
        eval_blocklist=True,
        source_tag="real_registry",
        scene_sha256="sha256:deadbeef",
    )
    assert s1["strip_sha256"] == s2["strip_sha256"]
    assert s1["ext"]["x-eval-blocklist"] == "true"
    assert s1["ext"]["x-store-role"] == "eval_only_never_train"

    store = NormalizedStripStore(tmp_path / "strips.jsonl")
    sha_a, inserted_a = store.save(s1)
    sha_b, inserted_b = store.save(s2)
    assert sha_a == sha_b
    assert inserted_a is True
    assert inserted_b is False  # deduplicated
    assert store.count() == 1

    replayed = store.get(sha_a)
    assert replayed is not None
    assert replayed["strip_sha256"] == sha_a
    assert replayed["ext"]["x-eval-blocklist"] == "true"

    # LEAK LAW guard: store refuses strips missing eval_only_never_train tag
    bad_strip = {**s1, "ext": {"x-store-role": "train"}}
    with pytest.raises(ValueError, match="LEAK LAW"):
        store.save(bad_strip)


def test_fit_deck_lines_truncates_overflow_and_sanitizes_unicode() -> None:
    lines = _fit_deck_lines([f"Line {i} — café " + ("x" * 50) for i in range(15)])
    assert len(lines) == 10
    assert lines[-1] == "... +6 MORE"
    for line in lines:
        assert len(line) <= 38
        assert all(0x20 <= ord(ch) <= 0x7E for ch in line)


def test_loopback_http_server_roundtrip_and_deck_fx_endpoint(tmp_path: Path) -> None:
    srv = start_server(host="127.0.0.1", port=0, store_path=tmp_path / "strips.jsonl")
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"
    try:
        with urllib.request.urlopen(f"{base}/") as r:
            html = r.read().decode("utf-8")
            assert r.status == 200
            assert "4-PANEL COMIC-STRIP REASONER" in html

        with urllib.request.urlopen(f"{base}/api/health") as r:
            health = json.loads(r.read().decode("utf-8"))
            assert health["status"] == "ok"
            assert health["store_role"] == "eval_only_never_train"

        preset = PRESET_SCENARIOS[0]
        req_body = json.dumps(
            {
                "prompt": preset["prompt"],
                "raw_front_door_output": preset["raw_front_door_output"],
                "use_ollama_front_door": False,
                "use_judge": False,
                "eval_blocklist": True,
                "source_tag": "eval_row",
            }
        ).encode("utf-8")

        def post_strip() -> dict:
            req = urllib.request.Request(
                f"{base}/api/strip",
                data=req_body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req) as resp:
                return json.loads(resp.read().decode("utf-8"))

        first = post_strip()
        second = post_strip()
        assert first["strip_sha256"] == second["strip_sha256"]
        assert first["store_inserted"] is True
        assert second["store_inserted"] is False
        assert first["ext"]["x-eval-blocklist"] == "true"

        sha = first["strip_sha256"]
        with urllib.request.urlopen(f"{base}/api/strips") as r:
            listing = json.loads(r.read().decode("utf-8"))
            assert listing["count"] == 1
            assert listing["strips"][0]["strip_sha256"] == sha

        with urllib.request.urlopen(f"{base}/api/strips/{sha}") as r:
            replayed = json.loads(r.read().decode("utf-8"))
            assert replayed["strip_sha256"] == sha

        with urllib.request.urlopen(f"{base}/api/strips/{sha}/deck_fx") as r:
            deck = json.loads(r.read().decode("utf-8"))
            _assert_deck_fx_contract(deck)
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(timeout=5)
