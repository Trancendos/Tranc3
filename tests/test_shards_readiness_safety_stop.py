"""Source-level regression guard for the temporary Shards safety stop."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_shard_invoke_fails_closed_until_verified_backend():
    tree = ast.parse((ROOT / "workers/infinity-shards-service/worker.py").read_text())
    fn = next(
        n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "invoke_shard"
    )
    assert isinstance(fn.body[-1], ast.Raise)
    call = fn.body[-1].exc
    assert isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
    assert call.func.id == "HTTPException"
    assert any(
        k.arg == "status_code" and isinstance(k.value, ast.Constant) and k.value.value == 503
        for k in call.keywords
    )
    assert not any(isinstance(n, ast.Name) and n.id == "_dispatch_capability" for n in ast.walk(fn))
    assert not any(
        isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and "INSERT INTO shard_invocations" in n.value
        for n in ast.walk(fn)
    )


def test_shards_page_has_no_direct_worker_credentials_or_requests():
    page = (ROOT / "web/src/pages/InfinityShardsPage.tsx").read_text()
    for forbidden in ("X-Internal-Secret", "fetch(", "/infinity-shards-svc"):
        assert forbidden not in page
    assert "Live capability controls unavailable" in page
