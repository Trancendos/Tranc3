"""Own tests for workers/artifactory-service (story ST-ART-001..003, BACKLOG-LOW4-001).

No network: the Zot and Gitea calls are replaced, and the local artifact folder is a temp dir.
"""

import importlib.util
import logging
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

SECRET = "test-secret-not-the-default-value"
HEADERS = {"x-internal-secret": SECRET}
WORKER = Path(__file__).resolve().parent.parent / "workers" / "artifactory-service" / "worker.py"


@pytest.fixture()
def worker(monkeypatch):
    monkeypatch.setenv("INTERNAL_SECRET", SECRET)
    root = str(WORKER.parent.parent.parent)
    if root not in sys.path:
        monkeypatch.syspath_prepend(root)
    spec = importlib.util.spec_from_file_location("artifactory_worker_under_test", WORKER)
    module = importlib.util.module_from_spec(spec)
    # Registered before running so pydantic can resolve the worker's postponed annotations.
    monkeypatch.setitem(sys.modules, spec.name, module)
    spec.loader.exec_module(module)
    return module


@pytest.fixture()
def client(worker, tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "LOCAL_ARTIFACT_PATH", tmp_path)
    return TestClient(worker.app)


def test_health_reports_ok(client):
    body = client.get("/health").json()
    assert body["status"] == "ok"
    assert body["service"] == "artifactory-service"


def test_status_when_zot_is_down(client, worker, monkeypatch):
    async def fail(path):
        raise RuntimeError("down")

    monkeypatch.setattr(worker, "_zot_get", fail)
    body = client.get("/artifactory/status").json()
    assert body["zot_reachable"] is False
    assert body["zot_error"] == "Zot registry unreachable"


def test_status_when_zot_is_up(client, worker, monkeypatch):
    async def ok(path):
        return {}

    monkeypatch.setattr(worker, "_zot_get", ok)
    assert client.get("/artifactory/status").json()["zot_reachable"] is True


def test_internal_routes_need_the_secret(client):
    # The worker passes mismatch_status=403, so a missing header is exactly 403.
    assert client.get("/artifactory/repositories").status_code == 403
    assert (
        client.get("/artifactory/repositories", headers={"x-internal-secret": "wrong"}).status_code
        == 403
    )


def test_list_repositories_from_zot(client, worker, monkeypatch):
    async def catalog(path):
        return {"repositories": ["a/app", "b/lib"]}

    monkeypatch.setattr(worker, "_zot_get", catalog)
    body = client.get("/artifactory/repositories", headers=HEADERS).json()
    assert body["source"] == "zot"
    assert body["total"] == 2
    assert {r["name"] for r in body["repositories"]} == {"a/app", "b/lib"}


def test_search_falls_back_to_local_files(client, worker, monkeypatch, tmp_path):
    async def fail(path):
        raise RuntimeError("down")

    monkeypatch.setattr(worker, "_zot_get", fail)
    (tmp_path / "widget-1.0.tar").write_text("x")
    (tmp_path / "other.bin").write_text("y")
    body = client.get("/artifactory/search?q=widget", headers=HEADERS).json()
    assert body["total"] == 1
    assert body["results"][0]["name"] == "widget-1.0.tar"


def test_search_filters_zot_results_case_insensitively(client, worker, monkeypatch):
    async def catalog(path):
        return {"repositories": ["Team/App", "team/lib", "other/x"]}

    monkeypatch.setattr(worker, "_zot_get", catalog)
    body = client.get("/artifactory/search?q=TEAM", headers=HEADERS).json()
    assert body["total"] == 2
    assert {r["name"] for r in body["results"]} == {"Team/App", "team/lib"}


def test_pull_is_logged_not_executed_and_sanitised(client, caplog):
    with caplog.at_level(logging.INFO, logger="artifactory-service"):
        r = client.post(
            "/artifactory/pull", headers=HEADERS, json={"image": "app:1\nforged", "repo": "r"}
        )
    assert r.status_code == 200
    assert r.json()["logged"] is True
    line = next(rec.getMessage() for rec in caplog.records if "pull requested" in rec.getMessage())
    assert "forged" in line
    assert "\n" not in line


@pytest.mark.parametrize("path", ["/v2/../etc/passwd", "/v2/other", "/etc/passwd"])
def test_zot_path_validation_blocks_unsafe_paths(worker, path):
    with pytest.raises(ValueError):
        worker._validate_zot_path(path)


def test_zot_path_validation_allows_known_paths(worker):
    worker._validate_zot_path("/v2/")
    worker._validate_zot_path("/v2/_catalog")
    worker._validate_zot_path("/v2/team/app/tags/list")


def test_gitea_path_validation_blocks_unknown_prefix(worker):
    with pytest.raises(ValueError):
        worker._validate_gitea_path("/api/v1/admin/users")
    worker._validate_gitea_path("/api/v1/packages")
