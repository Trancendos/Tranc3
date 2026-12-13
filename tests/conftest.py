# tests/conftest.py
# Shared test fixtures and configuration.
# Sets required environment variables before any test module is imported,
# so that src.core.config (which creates a singleton at import time) doesn't fail.

import os

import pytest

# These must be set BEFORE any test module imports src.core.config,
# which instantiates Tranc3Config() at module level and requires both.
# Use `or` fallback so CI-injected empty strings are replaced safely.
for _var, _default in (
    ("SECRET_KEY", "test-secret-key-for-unit-tests-0000001"),
    ("JWT_SECRET", "test-jwt-secret-for-unit-tests-00001"),
    ("DATABASE_URL", "sqlite:///./test.db"),
    ("REDIS_URL", "redis://localhost:6379/0"),
    ("MASTER_KEY_SEED", "test-master-key-seed-for-unit-tests-0001"),
    ("INTERNAL_SECRET", "test-internal-secret-for-unit-tests-001"),
):
    os.environ[_var] = os.environ.get(_var) or _default


#: A Location name containing a literal "/", for the route tests.
#:
#: Until 2026-12-12 the estate had a real one — "ChronosSphere / ArcStream" —
#: and four route-test files used it to prove that `{location:path}` resolves an
#: embedded slash and that the literal "/seats", "/history" and "/brochure"
#: suffixes are still matched by route ordering rather than swallowed by the
#: converter. The owner split that Location in two, which left no
#: slash-containing Location anywhere and took the fixture with it.
#:
#: The mechanism outlived the fixture, so the fixture is synthetic. It cannot
#: merely be a row inserted into a registry: `RoleRegistry.get_history` and the
#: /access and /relations routes all validate the name against
#: `PLATFORM_ENTITIES`, so a name absent from it 404s before the converter is
#: ever exercised. The entity is therefore a copy of a real one under a
#: slash-containing name, added to that dict for the duration of one test.
SLASH_LOCATION_NAME = "Test Location / With Slash"


@pytest.fixture
def slash_location(monkeypatch):
    """Add `SLASH_LOCATION_NAME` to PLATFORM_ENTITIES for one test.

    Every module binds the same dict object by reference, so setting a key on
    it is visible everywhere without patching each import site. Request this
    fixture *before* any fixture that builds a registry: the registries seed
    themselves from PLATFORM_ENTITIES at construction.
    """
    from dataclasses import replace

    from src.entities.platform import PLATFORM_ENTITIES

    template = PLATFORM_ENTITIES["ChronosSphere"]
    monkeypatch.setitem(
        PLATFORM_ENTITIES,
        SLASH_LOCATION_NAME,
        replace(template, location=SLASH_LOCATION_NAME),
    )
    return SLASH_LOCATION_NAME
