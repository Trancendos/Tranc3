from pathlib import Path
import subprocess
import sys

import pytest

from scripts.audit_python_requirements import audit


@pytest.mark.parametrize("code", [0, 1, 2])
def test_propagate_scanner_result(tmp_path, monkeypatch, code):
    monkeypatch.chdir(tmp_path)
    Path("requirements.txt").write_text("example==1\n")
    calls = []

    def run(args, **kw):
        calls.append(args)
        return subprocess.CompletedProcess(args, code)

    monkeypatch.setattr(subprocess, "run", run)
    assert audit(["requirements.txt"]) == (0 if code == 0 else 1)
    assert calls == [
        [sys.executable, "-m", "pip_audit", "--strict", "-r", str(tmp_path / "requirements.txt")]
    ]


def test_all_manifests_checked_even_after_failure(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name in ["requirements.txt", "requirements-security.txt"]:
        Path(name).touch()
    calls = []

    def run(args, **kw):
        calls.append(args[-1])
        return subprocess.CompletedProcess(args, 1 if len(calls) == 1 else 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert audit(["requirements.txt", "requirements-security.txt"]) == 1
    assert len(calls) == 2


@pytest.mark.parametrize("name", ["missing.txt", "../requirements.txt", "x.py"])
def test_reject_invalid_path(tmp_path, monkeypatch, name):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("invalid path executed"))
    assert audit([name]) == 1


def test_no_inputs_fails():
    assert audit([]) == 1


def test_timeout_fails(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    Path("requirements.txt").touch()

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired(a[0], 1)

    monkeypatch.setattr(subprocess, "run", timeout)
    assert audit(["requirements.txt"]) == 1
