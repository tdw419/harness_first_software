import time

import pytest

from harness_first import CapabilityBroker, CapabilityDenied, EventLog


@pytest.fixture
def broker(tmp_path):
    b = CapabilityBroker(log=EventLog())
    calls = {"fs.read_text": [], "fs.write_text": []}
    b.register_method("fs.read_text", lambda path: "file-content")
    b.register_method("fs.write_text", lambda path, text: None)
    return b


def test_default_deny_unknown_token(broker):
    with pytest.raises(CapabilityDenied, match="unknown capability"):
        broker.invoke("no-such-token", "fs.read_text", path="/tmp/x")


def test_grant_then_invoke_ok(broker, tmp_path):
    cap = broker.grant("reader", methods=["fs.read_text"],
                       scopes={"root": str(tmp_path)})
    assert broker.invoke(cap.token, "fs.read_text", path=str(tmp_path / "f")) == "file-content"


def test_method_not_covered_denied(broker, tmp_path):
    cap = broker.grant("reader", methods=["fs.read_text"],
                       scopes={"root": str(tmp_path)})
    with pytest.raises(CapabilityDenied, match="does not cover"):
        broker.invoke(cap.token, "fs.write_text", path=str(tmp_path / "f"), text="x")


def test_scope_escape_denied(broker, tmp_path):
    cap = broker.grant("reader", methods=["fs.read_text"],
                       scopes={"root": str(tmp_path)})
    with pytest.raises(CapabilityDenied, match="escapes capability root"):
        broker.invoke(cap.token, "fs.read_text", path="/etc/passwd")


def test_revocation_denies(broker, tmp_path):
    cap = broker.grant("reader", methods=["fs.read_text"],
                       scopes={"root": str(tmp_path)})
    broker.revoke(cap)
    with pytest.raises(CapabilityDenied, match="revoked"):
        broker.invoke(cap.token, "fs.read_text", path=str(tmp_path))


def test_ttl_expiry_denies(broker, tmp_path):
    cap = broker.grant("reader", methods=["fs.read_text"],
                       scopes={"root": str(tmp_path)}, ttl_s=0.05)
    time.sleep(0.08)
    with pytest.raises(CapabilityDenied, match="expired"):
        broker.invoke(cap.token, "fs.read_text", path=str(tmp_path))


def test_rate_limit_denies_burst(broker, tmp_path):
    cap = broker.grant("fast", methods=["fs.read_text"],
                       scopes={"root": str(tmp_path)}, rate_per_sec=3)
    path = str(tmp_path / "f")
    for _ in range(3):
        broker.invoke(cap.token, "fs.read_text", path=path)
    with pytest.raises(CapabilityDenied, match="rate limit"):
        broker.invoke(cap.token, "fs.read_text", path=path)


def test_denials_are_audited(broker, tmp_path):
    log = EventLog()
    b = CapabilityBroker(log=log)
    b.register_method("fs.read_text", lambda path: "x")
    with pytest.raises(CapabilityDenied):
        b.invoke("bad-token", "fs.read_text", path="/tmp")
    denials = log.events("capability.denied")
    assert len(denials) == 1
    assert "unknown capability" in denials[0].payload["reason"]


def test_unknown_method_grant_rejected(broker):
    with pytest.raises(ValueError, match="unknown methods"):
        broker.grant("sneaky", methods=["net.fetch"])


# --- P1-2 regression tests -------------------------------------------------


def test_p1_2_missing_root_scope_raises_capability_denied_and_audits():
    log = EventLog()
    b = CapabilityBroker(log=log)
    b.register_method("fs.read_text", lambda path: "secret")
    cap = b.grant("no-root", methods=["fs.read_text"], scopes={})
    with pytest.raises(CapabilityDenied, match="root"):
        b.invoke(cap.token, "fs.read_text", path="/etc/passwd")
    assert len(log.events("capability.denied")) == 1


def test_p1_2_handler_raised_capability_denied_is_audited():
    log = EventLog()
    b = CapabilityBroker(log=log)

    def guarded(x):
        raise CapabilityDenied("handler rejected x")

    b.register_method("custom.op", guarded)
    cap = b.grant("op", methods=["custom.op"])
    with pytest.raises(CapabilityDenied, match="handler rejected"):
        b.invoke(cap.token, "custom.op", x=1)
    denials = log.events("capability.denied")
    assert len(denials) == 1
    assert "handler rejected" in denials[0].payload["reason"]


def test_p1_2_zero_or_negative_rate_limit_denies_all(tmp_path):
    log = EventLog()
    b = CapabilityBroker(log=log)
    b.register_method("fs.read_text", lambda path: "ok")
    for rate in (0, -5):
        cap = b.grant(f"r{rate}", methods=["fs.read_text"],
                      scopes={"root": str(tmp_path)}, rate_per_sec=rate)
        with pytest.raises(CapabilityDenied, match="rate limit"):
            b.invoke(cap.token, "fs.read_text", path=str(tmp_path / "a"))
