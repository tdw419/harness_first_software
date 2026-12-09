import json

import pytest

from harness_first.pipeline.receipt import (
    ACTIONS_MAX,
    ERROR_RING_MAX,
    ReceiptError,
    make_receipt,
    redact,
)


def test_redact_strips_secret_keys_recursively():
    data = {
        "config": {"api_key": "sk-123", "password": "hunter2",
                   "TOKEN": "t", "safe": "value"},
        "items": [{"access_token": "x", "note": "keep"}],
    }
    out = redact(data)
    assert out == {"config": {"safe": "value"}, "items": [{"note": "keep"}]}


def test_redact_scrubs_home_paths():
    out = redact("trace at /home/jericho/.config/app/cache.json")
    assert "/home/jericho" not in out
    assert out.startswith("trace at ~/.config")


def test_invariants_reject_structured_values():
    with pytest.raises(ReceiptError, match="boolean, count, or enum"):
        make_receipt("stars missing", {"titles": ["Song A"]}, [])


def test_action_name_only_law():
    with pytest.raises(ReceiptError, match="name-only law"):
        make_receipt("symptom", {}, ["import_itunes_xml", "/home/jericho/music/f.mp3"])


def test_rings_are_capped():
    receipt = make_receipt(
        "symptom",
        {"tracks_count": 33096, "cache_path_is_set": False},
        [f"action_{i}" for i in range(50)],
        error_ring=[f"traceback {i}" for i in range(10)],
    )
    assert len(receipt.recent_actions) == ACTIONS_MAX
    assert receipt.recent_actions[-1] == "action_49"
    assert len(receipt.error_ring) == ERROR_RING_MAX


def test_oversized_description_capped():
    receipt = make_receipt("x" * 9000, {}, [])
    assert len(receipt.description) == 4000


def test_ui_snapshot_redacted_and_capped():
    big = {"query": "user search text", "nodes": [{"k": "v" * 5000}]}
    receipt = make_receipt("symptom", {}, [], ui_snapshot=big)
    snap = receipt.ui_snapshot
    assert snap is not None and snap.get("truncated") is True
    assert snap["len"] > 2048


def test_full_receipt_json_is_safe():
    receipt = make_receipt(
        "imported ratings but no stars; cache at /home/jericho/x",
        {"cache_path_is_set": False, "rated_count": 0},
        ["import_itunes_xml", "render_table"],
        error_ring=["error mentioning /home/jericho/secret_key.txt"],
    )
    text = receipt.to_json()
    assert "/home/jericho" not in text
    data = json.loads(text)
    assert data["invariants"]["cache_path_is_set"] is False


def test_redact_passes_primitives_through():
    assert redact(42) == 42
    assert redact(None) is None
    assert redact(True) is True
