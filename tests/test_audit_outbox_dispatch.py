from copy import deepcopy

import pytest

from src.townhall.audit_outbox_dispatch import dispatch_once


EVENT = {
    "id": "OB-00112233445566778899AABBCCDDEEFF",
    "event_type": "plm.gate.passed",
    "created_at": 1796504400.125,
    "attempt_count": 1,
    "claim_token": "a" * 32,
    "payload": {"deliverable_id": "DL-001", "from_stage": "build",
                "to_stage": "validation", "decision": "passed",
                "approver": "admin-1", "waived_criteria": []},
}


class Outbox:
    def __init__(self, event=None, ack=True):
        self.event = deepcopy(EVENT if event is None else event)
        self.calls = []
        self.ack = ack

    def claim_outbox(self, limit, lease_seconds):
        self.calls.append(("claim", limit, lease_seconds))
        return [self.event]

    def ack_outbox(self, event_id, claim_token):
        self.calls.append(("ack", event_id, claim_token))
        return self.ack


def receipt(body):
    return {"id": 1, "event_id": body["event_id"],
            "timestamp": body["timestamp"], "hash": "b" * 64,
            "prev_hash": "c" * 64}


def test_matching_receipt_acknowledges_only_the_claim():
    outbox = Outbox()
    sent = []

    def publish(body):
        sent.append(body)
        return receipt(body)

    result = dispatch_once(outbox, publish)
    assert result == {"claimed": 1, "acknowledged": 1, "unconfirmed": 0}
    assert outbox.calls[-1] == ("ack", EVENT["id"], EVENT["claim_token"])
    assert sent[0]["event_id"] == EVENT["id"]
    assert sent[0]["action"] == EVENT["event_type"]
    assert sent[0]["resource"] == "DL-001"
    assert sent[0]["timestamp"] == "2026-12-05T21:00:00.125000+00:00"
    assert "claim_token" not in str(sent[0])


@pytest.mark.parametrize("mode", ["exception", "wrong_id", "wrong_timestamp", "invalid_hash", "empty"])
def test_unconfirmed_delivery_remains_unacknowledged(mode):
    outbox = Outbox()

    def publish(body):
        if mode == "exception":
            raise TimeoutError("receiver unavailable")
        r = receipt(body)
        if mode == "wrong_id":
            r["event_id"] = "unrelated"
        elif mode == "wrong_timestamp":
            r["timestamp"] = "different"
        elif mode == "invalid_hash":
            r["hash"] = "not a hash"
        elif mode == "empty":
            return None
        return r

    assert dispatch_once(outbox, publish) == {"claimed": 1, "acknowledged": 0, "unconfirmed": 1}
    assert not any(c[0] == "ack" for c in outbox.calls)


def test_expired_lease_cannot_be_counted_as_delivered():
    outbox = Outbox(ack=False)
    assert dispatch_once(outbox, receipt) == {"claimed": 1, "acknowledged": 0, "unconfirmed": 1}


def test_invalid_or_unexpected_event_is_not_published():
    event = deepcopy(EVENT)
    event["event_type"] = "unknown"
    outbox = Outbox(event)
    assert dispatch_once(outbox, lambda _: pytest.fail("unexpected publish"))["unconfirmed"] == 1
    assert len(outbox.calls) == 1


def test_replay_keeps_stable_identity_and_excludes_noncontract_payload():
    first = Outbox()
    second = Outbox()
    second.event["claim_token"] = "d" * 32
    second.event["attempt_count"] = 2
    second.event["payload"]["unapproved_data"] = "not for export"
    sent = []

    def publish(body):
        sent.append(body)
        return receipt(body)

    dispatch_once(first, publish)
    dispatch_once(second, publish)
    assert sent[0] == sent[1]
    assert "unapproved_data" not in str(sent[0])


@pytest.mark.parametrize("limit,lease", [(0, 120), (51, 120), (True, 120), (1, 0), (1, 601)])
def test_dispatch_bounds_are_enforced_before_claim(limit, lease):
    outbox = Outbox()
    with pytest.raises(ValueError):
        dispatch_once(outbox, receipt, limit=limit, lease_seconds=lease)
    assert outbox.calls == []
