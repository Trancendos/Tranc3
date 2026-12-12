"""The file->Location map refuses to guess, so the tests check that it refuses.

Each ladder gets a planted case it must resolve and a planted case it must
leave alone, following IMMUNE-SYSTEM.md: a sensor that cannot see reports the
same as a clean estate, so it has to prove it can see.
"""

from __future__ import annotations

import os

import pytest

from src.cmdb import path_owner
from src.cmdb.path_owner import DECLARED_CODE_OWNERS, REPO_ROOT, resolve_path
from src.entities.platform import PLATFORM_ENTITIES


def test_every_location_has_a_compact_name():
    assert len(path_owner._names()) == len(PLATFORM_ENTITIES) == 43


@pytest.mark.parametrize(
    ("path", "location", "ladder"),
    [
        ("src/cryptex/threat_detector.py", "Cryptex", "name"),
        ("docs/solution-packs/the-library.md", "The Library", "name"),
        ("src/workflow/executor.py", "The Digital Grid", "declared:src/workflow"),
        ("src/mcp/server.py", "The Spark", "worker_path"),
        ("workers/the-studio/main.py", "The Studio", "worker_path"),
    ],
)
def test_ladders_resolve_planted_paths(path, location, ladder):
    owner = resolve_path(path)
    assert owner.kind == "location"
    assert owner.location == location
    assert owner.resolved_by.startswith(ladder.split(":")[0])


@pytest.mark.parametrize(
    "path",
    ["src/zz_no_such_location/x.py", "docs/zz-nobody/notes.md", "tests/test_zz_nothing.py"],
)
def test_unknown_paths_stay_unmapped(path):
    owner = resolve_path(path)
    assert owner.kind == "unmapped" and owner.location is None


def test_partial_word_does_not_match_a_name():
    """'src/library_tools' is not The Library: the compact name must match whole."""
    assert resolve_path("src/library_tools/x.py").kind == "unmapped"


def test_import_ladder_needs_every_import_to_agree(monkeypatch):
    monkeypatch.setattr(path_owner, "_imported_paths", lambda p: ["src/mcp", "src/workflow"])
    assert resolve_path("tests/test_zz_planted.py").kind == "shared"
    monkeypatch.setattr(path_owner, "_imported_paths", lambda p: ["src/mcp"])
    assert resolve_path("tests/test_zz_planted.py").location == "The Spark"
    monkeypatch.setattr(path_owner, "_imported_paths", lambda p: ["src/mcp", "src/zz_unknown"])
    assert resolve_path("tests/test_zz_planted.py").kind == "unmapped"


@pytest.mark.parametrize("prefix", sorted(DECLARED_CODE_OWNERS))
def test_declared_entries_have_not_rotted(prefix):
    """A prefix that matches nothing on disk is a claim about a path that moved."""
    assert os.path.exists(os.path.join(REPO_ROOT, prefix)), prefix
    location, reason = DECLARED_CODE_OWNERS[prefix]
    assert location is None or location in PLATFORM_ENTITIES, location
    assert reason.strip(), "a mapping without a reason is indistinguishable from a guess"


@pytest.mark.parametrize("prefix", sorted(DECLARED_CODE_OWNERS))
def test_declared_entries_are_not_duplicate_claims(prefix):
    """If surface_owner already answers for a path, a second claim here can only drift."""
    from src.dvms.surface_owner import resolve_surface

    assert resolve_surface(prefix).kind == "unmapped", f"{prefix} is already resolved upstream"
