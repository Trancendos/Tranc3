"""Own tests for workers/fabulousa-service (stories ST-FAB-001, ST-FAB-002, BACKLOG-LOW4-001).

No network: Penpot and Figma calls are replaced. Penpot is the primary backend and Figma only an
optional fallback, so the offline tests also prove the service works with neither configured.
"""

import importlib.util
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SECRET = "test-secret-not-empty"
HEADERS = {"x-internal-secret": SECRET}
WORKER = Path(__file__).resolve().parent.parent / "workers" / "fabulousa-service" / "worker.py"


@pytest.fixture()
def worker(monkeypatch):
    monkeypatch.setenv("INTERNAL_SECRET", SECRET)
    monkeypatch.delenv("FIGMA_TOKEN", raising=False)
    root = str(WORKER.parent.parent.parent)
    if root not in sys.path:
        monkeypatch.syspath_prepend(root)
    spec = importlib.util.spec_from_file_location("fabulousa_worker_under_test", WORKER)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    module._cache.clear()
    return module


@pytest.fixture()
def client(worker):
    return TestClient(worker.app)


def _penpot_down(worker, monkeypatch):
    async def fail(path, *a, **k):
        raise RuntimeError("down")

    monkeypatch.setattr(worker, "_penpot_get", fail)
    monkeypatch.setattr(worker, "_penpot_post", fail)


def test_health_reports_ok(client):
    body = client.get("/health").json()
    assert body["status"] == "ok" and body["service"] == "fabulousa-service"


def test_status_with_penpot_down_and_no_figma(client, worker, monkeypatch):
    _penpot_down(worker, monkeypatch)
    body = client.get("/fabulousa/status").json()
    assert body["penpot_reachable"] is False
    assert body["figma_fallback_configured"] is False


def test_status_with_penpot_up(client, worker, monkeypatch):
    async def ok(path, *a, **k):
        return {}

    monkeypatch.setattr(worker, "_penpot_get", ok)
    assert client.get("/fabulousa/status").json()["penpot_reachable"] is True


def test_routes_refuse_a_missing_or_wrong_secret(client):
    assert client.get("/fabulousa/projects").status_code == 403
    assert (
        client.get("/fabulousa/projects", headers={"x-internal-secret": "wrong"}).status_code == 403
    )


def test_projects_offline_returns_degraded_without_raising(client, worker, monkeypatch):
    _penpot_down(worker, monkeypatch)
    body = client.get("/fabulousa/projects", headers=HEADERS).json()
    assert body == {"projects": [], "total": 0, "degraded": True}


def test_projects_from_penpot_are_cached_for_later_degraded_reads(client, worker, monkeypatch):
    async def penpot(path, *a, **k):
        if "get-teams" in path:
            return [{"id": "t1", "name": "Team"}]
        return [{"id": "f1", "name": "File", "modifiedAt": "2026-01-01"}]

    monkeypatch.setattr(worker, "_penpot_get", penpot)
    live = client.get("/fabulousa/projects", headers=HEADERS).json()
    assert live["total"] == 1 and live["degraded"] is False
    _penpot_down(worker, monkeypatch)
    cached = client.get("/fabulousa/projects", headers=HEADERS).json()
    assert cached["total"] == 1 and cached["degraded"] is True


def test_assets_offline_is_degraded_and_empty(client, worker, monkeypatch):
    _penpot_down(worker, monkeypatch)
    body = client.get("/fabulousa/assets", headers=HEADERS).json()
    assert body["degraded"] is True and body["assets"] == []


def test_create_project_returns_503_when_penpot_is_down(client, worker, monkeypatch):
    _penpot_down(worker, monkeypatch)
    assert (
        client.post("/fabulousa/projects", headers=HEADERS, json={"name": "x"}).status_code == 503
    )


def test_create_project_validates_the_name(client):
    assert client.post("/fabulousa/projects", headers=HEADERS, json={"name": ""}).status_code == 422


def test_export_rejects_an_unknown_format(client):
    r = client.post("/fabulousa/export", headers=HEADERS, json={"project_id": "p", "format": "gif"})
    assert r.status_code == 422


def test_figma_without_token_raises_a_clear_error(worker):
    import asyncio

    with pytest.raises(RuntimeError, match="FIGMA_TOKEN not set"):
        asyncio.run(worker._figma_get("/me"))
