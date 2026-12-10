import json
import os

import pytest

from harness_first.pipeline.receipt import (
    ACTIONS_MAX,
    ERROR_RING_MAX,
    ReceiptError,
    make_receipt,
    redact,
)

HOME = os.path.expanduser("~")


def test_redact_strips_secret_keys_recursively():
    data = {
        "config": {"api_key": "sk-123", "password": "hunter2",
                   "TOKEN": "t", "safe": "value"},
        "items": [{"access_token": "x", "note": "keep"}],
    }
    out = redact(data)
    assert out == {"config": {"safe": "value"}, "items": [{"note": "keep"}]}


def test_redact_scrubs_home_paths():
    # exercise the scrub against the runtime user's real home directory
    out = redact(f"trace at {HOME}/.config/app/cache.json")
    assert HOME not in out
    assert out.startswith("trace at ~/.config")


def test_invariants_reject_structured_values():
    with pytest.raises(ReceiptError, match="boolean, count, or enum"):
        make_receipt("stars missing", {"titles": ["Song A"]}, [])


def test_action_name_only_law():
    with pytest.raises(ReceiptError, match="name-only law"):
        make_receipt("symptom", {}, ["import_itunes_xml", f"{HOME}/music/f.mp3"])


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
        f"imported ratings but no stars; cache at {HOME}/x",
        {"cache_path_is_set": False, "rated_count": 0},
        ["import_itunes_xml", "render_table"],
        error_ring=[f"error mentioning {HOME}/secret_key.txt"],
    )
    text = receipt.to_json()
    assert HOME not in text
    data = json.loads(text)
    assert data["invariants"]["cache_path_is_set"] is False


def test_redact_passes_primitives_through():
    assert redact(42) == 42
    assert redact(None) is None
    assert redact(True) is True


# -- audit hardening: scrub bearer tokens / URL creds / key prefixes --------

def test_redact_scrubs_bearer_url_cred_and_key_prefixes():
    dirty = ("Authorization: Bearer abc123def456; db=postgres://app:hunter2@db/x; "
             "k=sk-abcdefghijklmnop1234; ak=AKIAIOSFODNN7EXAMPLE; "
             "gh=ghp_0123456789abcdefABCDEF")
    out = redact(dirty)
    assert "abc123def456" not in out
    assert "hunter2" not in out
    assert "postgres://app:[REDACTED]@db/x" in out
    assert "sk-abcdefghijklmnop1234" not in out and "[REDACTED]" in out
    assert "AKIAIOSFODNN7EXAMPLE" not in out
    assert "ghp_0123456789abcdefABCDEF" not in out


def test_receipt_error_ring_scrubs_secrets():
    receipt = make_receipt(
        "upload failed",
        {"ok": False},
        [],
        error_ring=["requests.exceptions.HTTPError: 401 for Bearer realtoken123456"],
    )
    assert "realtoken123456" not in receipt.to_json()


def test_url_without_credentials_untouched():
    url = "see https://example.com/docs and http://localhost:11434/v1"
    assert redact(url) == url


def test_plain_words_with_sk_prefix_not_redacted():
    dirty = "he rode a skateboard past the sketchbook factory"
    assert redact(dirty) == dirty


def test_url_cred_does_not_swallow_across_second_at_sign():
    dirty = "login postgres://app:hunter2@db/x then email me@host.com ok"
    out = redact(dirty)
    assert "hunter2" not in out
    assert "postgres://app:[REDACTED]@db/x" in out
    assert "me@host.com" in out   # the second @ stayed put
