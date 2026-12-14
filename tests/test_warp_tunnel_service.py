"""Own tests for workers/warp-tunnel/worker.py (stories ST-WTP-002 and ST-WTP-003, BACKLOG-LOW4-001).

Every test runs against a temporary SQLite file and a temporary quarantine folder: the module's
DB_PATH and QUARANTINE_DIR are redirected after import, so nothing is written under the worker.
"""

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SECRET = "test-secret-not-the-default"
HEADERS = {"x-internal-secret": SECRET}
WORKER = Path(__file__).resolve().parent.parent / "workers" / "warp-tunnel" / "worker.py"
EICAR = b"X5O!P%@AP EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"


@pytest.fixture()
def worker(monkeypatch, tmp_path):
    monkeypatch.setenv("INTERNAL_SECRET", SECRET)
    root = str(WORKER.parent.parent.parent)
    if root not in sys.path:
        monkeypatch.syspath_prepend(root)
    spec = importlib.util.spec_from_file_location("warp_tunnel_worker_under_test", WORKER)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "DB_PATH", tmp_path / "wt.db")
    monkeypatch.setattr(module, "QUARANTINE_DIR", tmp_path / "quarantine")
    (tmp_path / "quarantine").mkdir()
    module.init_db()
    return module


@pytest.fixture()
def client(worker):
    return TestClient(worker.app)


def _scan(client, name, content):
    return client.post("/scan", headers=HEADERS, files={"file": (name, content)})


# --- scan logic -------------------------------------------------------------


def test_clean_content_is_clean(worker):
    assert worker._scan_content(b"hello world") == ("clean", [])


def test_eicar_is_critical(worker):
    level, found = worker._scan_content(EICAR)
    assert level == "critical" and "eicar_test" in found


def test_suspicious_but_not_critical(worker):
    level, found = worker._scan_content(b"cmd.exe /c whoami")
    assert level == "suspicious" and found == ["cmd_injection"]


def test_pe_header_is_critical(worker):
    assert worker._scan_content(b"\x4d\x5a\x90\x00rest")[0] == "critical"


# --- routes -----------------------------------------------------------------


def test_health_counts_start_at_zero(client):
    body = client.get("/health").json()
    assert body["status"] == "healthy" and body["total_scanned"] == 0


def test_scan_clean_file_is_stored_not_quarantined(client, tmp_path):
    r = _scan(client, "ok.txt", b"hello")
    assert r.status_code == 201
    body = r.json()
    assert body["threat_level"] == "clean" and body["quarantined"] is False
    assert list((tmp_path / "quarantine").iterdir()) == []


def test_scan_threat_is_quarantined_to_the_temp_folder(client, tmp_path):
    body = _scan(client, "bad.bin", EICAR).json()
    assert body["threat_level"] == "critical" and body["quarantined"] is True
    files = list((tmp_path / "quarantine").iterdir())
    assert len(files) == 1 and files[0].read_bytes() == EICAR


def test_filename_cannot_escape_the_quarantine_folder(client, tmp_path):
    _scan(client, "../../evil.bin", EICAR)
    inside = list((tmp_path / "quarantine").iterdir())
    assert len(inside) == 1 and inside[0].parent == tmp_path / "quarantine"
    assert not (tmp_path.parent / "evil.bin").exists()


def test_safe_filename_cases(worker):
    assert worker._safe_filename(None) == "unknown"
    assert worker._safe_filename("../a/b.txt") == "b.txt"
    assert worker._safe_filename("x" * 400) == "x" * 255


def test_scan_rejects_oversized_files(client, worker, monkeypatch):
    monkeypatch.setattr(worker, "MAX_FILE_SIZE", 4)
    assert _scan(client, "big.bin", b"12345").status_code == 413


def test_routes_need_the_secret(client):
    assert client.get("/stats").status_code == 401
    assert client.get("/stats", headers={"x-internal-secret": "wrong"}).status_code == 401


def test_hash_lookup_unknown_then_known(client):
    sha = _scan(client, "ok.txt", b"hello").json()["sha256"]
    known = client.post("/scan/hash", headers=HEADERS, json={"sha256": sha}).json()
    assert known["known"] is True and known["history"][0]["filename"] == "ok.txt"
    unknown = client.post("/scan/hash", headers=HEADERS, json={"sha256": "0" * 64}).json()
    assert unknown["known"] is False


def test_hash_lookup_requires_a_hash(client):
    assert client.post("/scan/hash", headers=HEADERS, json={}).status_code == 400


def test_scan_history_filters_and_paging(client):
    _scan(client, "ok.txt", b"hello")
    _scan(client, "bad.bin", EICAR)
    allscans = client.get("/scans", headers=HEADERS).json()
    assert allscans["total"] == 2
    crit = client.get("/scans?threat_level=critical", headers=HEADERS).json()
    assert crit["total"] == 1
    quarantined = client.get("/scans?quarantined=true", headers=HEADERS).json()
    assert quarantined["total"] == 1
    page = client.get("/scans?limit=1&offset=1", headers=HEADERS).json()
    assert len(page["scans"]) == 1 and page["total"] == 2


def test_get_scan_found_and_missing(client):
    job = _scan(client, "ok.txt", b"hello").json()
    assert client.get("/scans/%d" % job["id"], headers=HEADERS).json()["sha256"] == job["sha256"]
    assert client.get("/scans/9999", headers=HEADERS).status_code == 404


def test_release_quarantine_clears_the_flag_and_removes_the_file(client, tmp_path):
    job = _scan(client, "bad.bin", EICAR).json()
    assert client.delete("/quarantine/%d" % job["id"], headers=HEADERS).status_code == 204
    assert list((tmp_path / "quarantine").iterdir()) == []
    assert client.get("/scans/%d" % job["id"], headers=HEADERS).json()["quarantined"] == 0
    assert client.delete("/quarantine/9999", headers=HEADERS).status_code == 404


def test_stats_group_by_threat_level(client):
    _scan(client, "ok.txt", b"hello")
    _scan(client, "bad.bin", EICAR)
    body = client.get("/stats", headers=HEADERS).json()
    assert body["total_scanned"] == 2 and body["quarantined"] == 1
    levels = {row["threat_level"]: row["c"] for row in body["by_threat_level"]}
    assert levels == {"clean": 1, "critical": 1}


def test_metrics_text_counts_requests(client):
    # The route returns a plain str, which FastAPI serialises as a JSON string.
    def counter(text, name):
        line = next((ln for ln in text.splitlines() if ln.startswith(name + " ")), None)
        assert line is not None, f"metric {name} missing from /metrics"
        return float(line.split()[1])

    before = counter(client.get("/metrics").json(), "requests_total")
    client.get("/stats", headers=HEADERS)
    after = client.get("/metrics").json()
    assert counter(after, "requests_total") > before
    assert "uptime_seconds" in after
