"""Route-level tests for workers/ice-box-service/worker.py (stories ST-ICB-002 and ST-ICB-003).

The existing tests/test_ice_box.py covers the analyser, signatures, quarantine store and the
Warp Tunnel library; nothing exercised the worker's own HTTP routes. These do, with a temporary
quarantine database (set through ICE_BOX_QUARANTINE_DB before the module is loaded).
"""

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SECRET = "test-secret-not-the-default"
HEADERS = {"x-internal-secret": SECRET}
WORKER = Path(__file__).resolve().parent.parent / "workers" / "ice-box-service" / "worker.py"
CLEAN = "def add(a, b):\n    return a + b\n"
# A string the signature library is expected to flag. If the library changes, the test that uses
# it says so rather than passing silently.
# NOTE: the eval( below is inert text sent to the scanner as test data; nothing here executes it.
MALICIOUS = "<?php eval(base64_decode($_POST['x'])); system($_GET['c']); ?>"


@pytest.fixture()
def worker(monkeypatch, tmp_path):
    monkeypatch.setenv("INTERNAL_SECRET", SECRET)
    monkeypatch.setenv("SECRET_KEY", "ice-box-test-secret-key-at-least-32chars!")
    monkeypatch.setenv("ICE_BOX_QUARANTINE_DB", str(tmp_path / "q.db"))
    root = str(WORKER.parent.parent.parent)
    if root not in sys.path:
        monkeypatch.syspath_prepend(root)
    spec = importlib.util.spec_from_file_location("ice_box_worker_under_test", WORKER)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def client(worker):
    return TestClient(worker.app)


def _scan(client, content, **extra):
    return client.post("/scan", headers=HEADERS, json={"content": content, **extra})


def test_health_and_stats_need_no_secret(client):
    health = client.get("/health").json()
    assert health["status"] == "healthy" and health["signatures_loaded"] > 0
    stats = client.get("/stats").json()
    assert stats["signatures"]["total"] == health["signatures_loaded"]
    assert stats["strict_mode"] is False


def test_scan_requires_the_secret(client):
    assert client.post("/scan", json={"content": CLEAN}).status_code == 403
    wrong = client.post("/scan", headers={"x-internal-secret": "nope"}, json={"content": CLEAN})
    assert wrong.status_code == 403


def test_release_is_fail_closed_when_the_secret_is_unset(worker, monkeypatch):
    monkeypatch.delenv("INTERNAL_SECRET", raising=False)
    c = TestClient(worker.app)
    r = c.post("/quarantine/x/release", headers=HEADERS, json={"reason": "r"})
    assert r.status_code == 503


def test_scan_clean_content_is_allowed_and_not_quarantined(client):
    body = _scan(client, CLEAN).json()
    assert body["allow"] is True
    assert body["quarantine_id"] is None
    assert body["findings_count"] == 0


def test_scan_malicious_content_is_blocked_and_quarantined(client):
    body = _scan(client, MALICIOUS).json()
    assert body["findings_count"] >= 1, "signature library no longer flags the test payload"
    assert body["allow"] is False
    assert body["quarantine_id"]


def test_scan_without_auto_quarantine_reports_but_does_not_store(client):
    body = _scan(client, MALICIOUS, auto_quarantine=False).json()
    assert body["quarantine_id"] is None
    assert body["findings_count"] >= 1
    assert client.get("/quarantine", headers=HEADERS).json()["total"] == 0


def test_quarantine_list_and_detail_after_a_blocked_scan(client):
    qid = _scan(client, MALICIOUS).json()["quarantine_id"]
    listing = client.get("/quarantine", headers=HEADERS).json()
    assert listing["total"] == 1 and listing["records"][0]["quarantine_id"] == qid
    detail = client.get("/quarantine/%s" % qid, headers=HEADERS).json()
    assert detail["released_at"] is None
    assert detail["content_hash"] == listing["records"][0]["content_hash"]


def test_quarantine_detail_404_for_unknown_id(client):
    assert client.get("/quarantine/does-not-exist", headers=HEADERS).status_code == 404


def test_release_marks_the_record_and_removes_it_from_the_active_list(client):
    qid = _scan(client, MALICIOUS).json()["quarantine_id"]
    r = client.post(
        "/quarantine/%s/release" % qid,
        headers=HEADERS,
        json={"reason": "false positive", "reviewed_by": "reviewer"},
    )
    assert r.status_code == 200 and r.json() == {"released": True, "quarantine_id": qid}
    assert client.get("/quarantine", headers=HEADERS).json()["total"] == 0
    detail = client.get("/quarantine/%s" % qid, headers=HEADERS).json()
    assert detail["release_reason"] == "false positive" and detail["reviewed_by"] == "reviewer"


def test_release_twice_and_unknown_are_404(client):
    qid = _scan(client, MALICIOUS).json()["quarantine_id"]
    body = {"reason": "r"}
    assert (
        client.post("/quarantine/%s/release" % qid, headers=HEADERS, json=body).status_code == 200
    )
    assert (
        client.post("/quarantine/%s/release" % qid, headers=HEADERS, json=body).status_code == 404
    )
    assert client.post("/quarantine/nope/release", headers=HEADERS, json=body).status_code == 404


def test_release_requires_a_reason(client):
    qid = _scan(client, MALICIOUS).json()["quarantine_id"]
    assert client.post("/quarantine/%s/release" % qid, headers=HEADERS, json={}).status_code == 422


def test_stats_reflect_quarantine_activity(client):
    assert client.get("/stats").json()["quarantine"] == {
        "total": 0,
        "active": 0,
        "malicious": 0,
        "released": 0,
    }
    _scan(client, MALICIOUS)
    assert client.get("/stats").json()["quarantine"] == {
        "total": 1,
        "active": 1,
        "malicious": 1,
        "released": 0,
    }


def test_scan_empty_content_is_allowed_not_an_error(client):
    r = client.post("/scan", headers=HEADERS, json={"content": ""})
    assert r.status_code == 200
    assert r.json()["verdict"] != "malicious"


def test_scan_missing_content_is_rejected_with_422(client):
    assert client.post("/scan", headers=HEADERS, json={}).status_code == 422
