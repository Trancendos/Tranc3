"""Bounded delivery of Town Hall PLM outbox records to an audit receiver.

The injected publisher MUST be a trusted, timeout-bounded transport which
returns a receipt only after durable storage of the exact body, including on
idempotent replays. A matching receipt is not independent proof of persistence
or chain integrity. This module deliberately configures no network or schedule.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime, timezone

_EVENT_ID = re.compile(r"OB-[0-9A-F]{32}")
_HASH = re.compile(r"[0-9a-f]{64}")
_STAGES = ("concept", "initiation", "design", "build", "validation", "release", "closed")


def _body(event):
    if event["event_type"] != "plm.gate.passed" or not _EVENT_ID.fullmatch(event["id"]):
        raise ValueError("unsupported event")
    payload = event["payload"]
    source, destination = payload["from_stage"], payload["to_stage"]
    if _STAGES.index(destination) != _STAGES.index(source) + 1:
        raise ValueError("invalid stage transition")
    if payload["decision"] not in ("passed", "waived"):
        raise ValueError("invalid decision")
    for name in ("deliverable_id", "approver"):
        if not isinstance(payload[name], str) or not payload[name].strip() or len(payload[name]) > 256:
            raise ValueError("invalid actor or deliverable")
    waived = payload["waived_criteria"]
    if not isinstance(waived, list) or len(waived) > 100 or any(
        not isinstance(item, str) or not item or len(item) > 256 for item in waived
    ):
        raise ValueError("invalid waiver list")
    if bool(waived) != (payload["decision"] == "waived"):
        raise ValueError("inconsistent decision")
    timestamp = event["created_at"]
    if isinstance(timestamp, bool) or not isinstance(timestamp, (float, int)):
        raise ValueError("invalid timestamp")
    return {
        "event_id": event["id"],
        "timestamp": datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
        "service": "townhall",
        "action": event["event_type"],
        "actor": payload["approver"],
        "resource": payload["deliverable_id"],
        "outcome": "success",
        "severity": "info",
        "details": {"from_stage": source, "to_stage": destination,
                    "decision": payload["decision"], "waived_criteria": list(waived)},
    }


def _matches(receipt, body):
    if not isinstance(receipt, Mapping):
        return False
    row_id = receipt.get("id")
    return (
        type(row_id) is int and row_id > 0
        and receipt.get("event_id") == body["event_id"]
        and receipt.get("timestamp") == body["timestamp"]
        and all(isinstance(receipt.get(key), str) and _HASH.fullmatch(receipt[key])
                for key in ("hash", "prev_hash"))
    )


def dispatch_once(outbox, publish, *, limit=1, lease_seconds=120):
    """Claim a bounded batch, acknowledge only matching durable receipts.

    Unconfirmed events remain leased until expiry for later safe retry. Caller
    must use a trusted, idempotent publisher with a bounded request duration.
    Counts are operational metadata, not a release decision or authorization.
    """
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit must be 1..50")
    if type(lease_seconds) is not int or not 1 <= lease_seconds <= 600:
        raise ValueError("lease_seconds must be 1..600")
    events = outbox.claim_outbox(limit, lease_seconds)
    result = {"claimed": len(events), "acknowledged": 0, "unconfirmed": 0}
    for event in events:
        try:
            body = _body(event)
            if not isinstance(event["claim_token"], str) or not event["claim_token"]:
                raise ValueError("missing lease token")
            receipt = publish(body)
            confirmed = _matches(receipt, body) and outbox.ack_outbox(
                event["id"], event["claim_token"]
            ) is True
        except Exception:
            # Do not export raw transport failures or tokens to an audit report.
            # The unacknowledged lease is the retry mechanism.
            confirmed = False
        result["acknowledged" if confirmed else "unconfirmed"] += 1
    return result
