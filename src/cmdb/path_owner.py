"""Which Location owns this file? The map the repo split is cut from.

WHY THIS EXISTS

The owner's direction is that the estate splits into its Locations by
function and feature: nanoservices, with each AI in its own repository apart
from its application. Nothing can be split until every file has an answer to
"whose is this?", and before this module that answer existed only for
*dependency manifests* (`src/dvms/surface_owner.py`, built so a CVE finding
routes to a Location). Measured on 5 Dec 2026 against main 8ab241e, that
resolver placed 700 of 3,352 tracked files with a Location, 590 as shared and
2,062 nowhere, because it was only ever asked about manifests.

This module does not replace it and does not copy it. It asks
`resolve_surface` first, and only when that answers `unmapped` does it try
three further ladders, each derived from something already in the repo:

  1. NAME -- a `src/<pkg>` or `docs/*/<slug>` path whose name is a Location's
     name (`src/cryptex` -> Cryptex, `docs/solution-packs/the-library.md` ->
     The Library). The match is on the compact name only, both ways, so it
     cannot fire on a partial word.
  2. IMPORTS -- a test module that imports code from exactly one Location
     belongs to it. Two or more makes it shared; none leaves it unmapped.
  3. DECLARED_CODE_OWNERS -- the code paths `CLAUDE.md` already assigns to a
     Location in its "Foundation" and "Named subsystems" columns, written here
     once with that sentence as the reason, so the claim can be checked
     against the source it came from.

WHAT IT REFUSES TO DO

The same as `surface_owner`: it does not guess. A file no ladder reaches
stays `unmapped`, and the count is reported as a queue the Town Hall owes a
routing decision on (`src/townhall/routing.py`), not assigned away by
judgement. Nothing here moves, renames or deletes a file. The map is the input
to a split; carrying it out is a Tier 0 decision per Location.
"""

from __future__ import annotations

import ast
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, Iterable, Optional, Tuple

from src.dvms.surface_owner import REPO_ROOT, SurfaceOwner, resolve_surface
from src.entities.platform import PLATFORM_ENTITIES

# Paths CLAUDE.md assigns to a Location (or names cross-cutting) in prose.
# Each reason quotes or paraphrases the CLAUDE.md row it came from. A prefix
# here is matched longest-first, after the name ladder.
DECLARED_CODE_OWNERS: Dict[str, Tuple[Optional[str], str]] = {
    "src/workflow": ("The Digital Grid", "CLAUDE.md: The Digital Grid | src/workflow/"),
    "src/observability": ("The Observatory", "CLAUDE.md: The Observatory | src/observability/"),
    "monitoring": (
        "The Observatory",
        "CLAUDE.md: Prometheus, Grafana, Loki — The Observatory's metrics and logs",
    ),
    "src/bio_neural": ("Luminous", "CLAUDE.md: Luminous | src/bio_neural/, src/core/"),
    "src/core": ("Luminous", "CLAUDE.md: Luminous | src/bio_neural/, src/core/"),
    "src/ai_gateway": (
        "Luminous",
        "CLAUDE.md: the AI Gateway (src/ai_gateway/) runs as workers/infinity-ai, "
        "Luminous's worker",
    ),
    "src/compliance": (
        "The Town Hall",
        "CLAUDE.md: The Town Hall | src/townhall/, src/compliance/middleware.py",
    ),
    "compliance": (
        "The Town Hall",
        "CLAUDE.md: Magna Carta compliance framework, wired via src/compliance/",
    ),
    "src/research": ("Section 7", "CLAUDE.md: Section 7 | src/research/"),
    "src/deepmind": ("Think Tank", "CLAUDE.md: Think Tank | src/quantum/, src/deepmind/"),
    "src/security/warp_tunnel": (
        "The Warp Tunnel",
        "CLAUDE.md: The Warp Tunnel | src/security/warp_tunnel/tunnel.py",
    ),
    "src/auth": ("Infinity", "CLAUDE.md: Infinity — OAuth, SSO, central user management"),
    "src/monetisation": (
        "Royal Bank of Arcadia",
        "CLAUDE.md: billing tiers; Royal Bank of Arcadia is the billing and payments hub",
    ),
    ".forgejo": ("The Workshop", "CLAUDE.md: The Workshop — Forgejo self-hosted git + pipelines"),
    "docker-compose.production.yml": (
        "The Citadel",
        "CLAUDE.md: The Citadel — Docker Compose + Traefik",
    ),
    # Cross-cutting, named as such in CLAUDE.md's "Core Python Packages" table.
    "src/mesh": (None, "CLAUDE.md: Service Mesh, a core package every worker uses"),
    "src/event_bus": (None, "CLAUDE.md: Event Bus, a core package every worker uses"),
    "src/entities": (None, "the canonical register of all 43 Locations"),
    "src/registry": (None, "CLAUDE.md: BotRegistry maps every BotType, used estate-wide"),
    "src/errors": (None, "CLAUDE.md: the canonical ErrorCode enum, used estate-wide"),
    "src/database": (None, "CLAUDE.md: SQLAlchemy models + Alembic migrations, shared"),
    ".github": (None, "GitHub-native checks; CLAUDE.md keeps these apart from The Workshop"),
}

_SOURCE_PREFIXES = ("src/", "workers/")


@dataclass(frozen=True)
class PathOwner:
    """Who answers for one tracked file, and how that was decided."""

    path: str
    kind: str  # location | shared | unmapped
    location: Optional[str]
    resolved_by: str
    reason: str


def _compact(text: str) -> str:
    """'The Town Hall' -> 'townhall', 'I-Mind' -> 'imind', 'src/warp_radio' -> 'warpradio'."""
    text = text.lower()
    text = re.sub(r"^the[\s_-]+", "", text)
    return re.sub(r"[^a-z0-9]", "", text)


@lru_cache(maxsize=1)
def _names() -> Dict[str, str]:
    """Compact Location name -> Location, for the 43. Collisions are dropped, not guessed."""
    seen: Dict[str, Optional[str]] = {}
    for location in PLATFORM_ENTITIES:
        key = _compact(location)
        seen[key] = None if key in seen else location
    return {k: v for k, v in seen.items() if v}


def _from_surface(owner: SurfaceOwner, path: str) -> PathOwner:
    return PathOwner(path, owner.kind, owner.location, owner.resolved_by, owner.reason)


def _by_name(path: str) -> Optional[PathOwner]:
    parts = path.split("/")
    candidates = []
    if len(parts) >= 2 and parts[0] == "src":
        candidates.append(parts[1].removesuffix(".py"))
    if parts[0] in ("docs", "wiki-content", "tests", "config"):
        stem = os.path.splitext(parts[-1])[0]
        candidates += list(parts[1:-1]) + [stem, stem.removeprefix("test_")]
    names = _names()
    for c in candidates:
        location = names.get(_compact(c))
        if location:
            return PathOwner(path, "location", location, "name", f"{c!r} is {location}'s name")
    # docs/architecture/sbom/<service>.cdx.json and similar: a doc named after
    # a worker directory belongs to whoever owns that worker.
    if parts[0] in ("docs", "wiki-content"):
        stem = parts[-1].split(".")[0]
        if os.path.isdir(os.path.join(REPO_ROOT, "workers", stem)):
            owner = resolve_surface(f"workers/{stem}")
            if owner.kind != "unmapped":
                return PathOwner(
                    path,
                    owner.kind,
                    owner.location,
                    "worker-doc",
                    f"documents workers/{stem}: {owner.reason}",
                )
    return None


def _declared(path: str) -> Optional[PathOwner]:
    best = None
    for prefix, value in DECLARED_CODE_OWNERS.items():
        if path == prefix or path.startswith(prefix + "/"):
            if best is None or len(prefix) > len(best[0]):
                best = (prefix, value)
    if best is None:
        return None
    prefix, (location, reason) = best
    kind = "location" if location else "shared"
    return PathOwner(path, kind, location, f"declared:{prefix}", reason)


def _resolve_source(path: str) -> PathOwner:
    """Resolution for code paths, without the import ladder (no recursion)."""
    owner = resolve_surface(path)
    if owner.kind != "unmapped":
        return _from_surface(owner, path)
    return (
        _by_name(path)
        or _declared(path)
        or PathOwner(path, "unmapped", None, "", "no ladder reaches this path")
    )


def _imported_paths(path: str) -> Iterable[str]:
    """Repo paths a Python test imports from src/ or a worker, best effort."""
    try:
        with open(os.path.join(REPO_ROOT, path), encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
    except (OSError, SyntaxError, ValueError):
        return []
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module:
            names = [node.module]
        elif isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        else:
            continue
        for name in names:
            parts = name.split(".")
            if parts[0] == "src" and len(parts) > 1:
                found.add("src/" + parts[1])
    return sorted(found)


def _by_imports(path: str) -> Optional[PathOwner]:
    """A test belongs to a Location only when everything it imports from src/ does.

    One unmapped import makes the answer unknowable, so it stays unmapped. A
    shared import alongside a Location's code makes the test shared: it
    exercises the seam, not one Location.
    """
    if not (path.startswith("tests/") and path.endswith(".py")):
        return None
    targets = list(_imported_paths(path))
    if not targets:
        return None
    owners = set()
    for target in targets:
        resolved = _resolve_source(target)
        if resolved.kind == "unmapped":
            return None
        owners.add(resolved.location or "(shared)")
    if len(owners) == 1 and "(shared)" not in owners:
        (location,) = owners
        return PathOwner(
            path, "location", location, "imports", "imports only " + ", ".join(targets)
        )
    return PathOwner(
        path, "shared", None, "imports", "imports code from " + ", ".join(sorted(owners))
    )


def resolve_path(path: str) -> PathOwner:
    """Who answers for one repo-relative file. Never guesses; never raises."""
    path = path.replace("\\", "/").strip("/")
    owner = resolve_surface(path)
    if owner.kind != "unmapped":
        return _from_surface(owner, path)
    return (
        _by_name(path)
        or _by_imports(path)
        or _declared(path)
        or PathOwner(path, "unmapped", None, "", "no ladder reaches this path")
    )


def reset_cache() -> None:
    _names.cache_clear()
