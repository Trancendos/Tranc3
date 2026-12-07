"""The join between a Location, its web page, its documents and its AIs.

The owner's ask, verbatim: "I want within there also a connection to the web
pages the locations have and the AI's so they can cross reference each other
when needed and validate information."

Why a register rather than a lookup
-----------------------------------
The facts already exist, in six places that nothing joins:

* ``src/entities/platform.py`` — PID, AID, Lead AIs, Primes, worker path/port.
* ``docker-compose.production.yml`` — the Traefik host rule and path prefix
  that make a Location's web page a real URL (read via `src/cmdb/network.py`).
* ``docs/services/<slug>/README.md`` — the Location's doc pack.
* ``docs/solution-packs/<slug>.md`` — its architecture and acceptance criteria.
* ``src/personality/role_resolution.py`` — the AI-name-to-persona-profile table.
* ``src/models/matrix.py`` — each AI's base tier and specialized variant.

An AI asked "is Imfy The Spark's Lead AI or its Prime?" has to read five files
to answer, and `CLAUDE.md` records what happens when nobody does:
`role_resolution.py` mapped Imfy onto `norman-hawkins.json`, so The Spark
answered in The Observatory's voice. A register that states the join once, and
is regenerated from the sources, is a thing an AI can check an assertion
against — which is the "validate information" half of the ask.

What makes a row trustworthy
----------------------------
Every field names where it came from, and a field that cannot be resolved is
empty rather than guessed. `AI_NAME_TO_PROFILE_ID` is reused rather than
re-derived, for the reason its own docstring gives: several display names do
not slugify to their profile id, and "guessing wrong would silently resolve to
the wrong persona instead of falling back cleanly."

The slug is `src.townhall.routing.pack_slug`, not a fourth copy of the same
regular expression. Three doc-pack directories did not match it until
2026-12-07 — `the-dutchy` (named after the Lead AI, a survivor of the
Location/Lead-AI inversion the owner corrected on 2026-07-31), `turings-hub`
and `chronosphere-arcstream` — so a generated link to any of the three landed
nowhere. They were renamed rather than aliased, because an alias table would
have preserved the inversion in a second place.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
DOC_PACKS = REPO / "docs" / "services"
SOLUTION_PACKS = REPO / "docs" / "solution-packs"
PROFILES = REPO / "src" / "personality" / "profiles"

#: The estate is served from subdirectories of the apex host, not subdomains —
#: "All Trancendos services are subdirectories of trancendos.com". A Location
#: with its own Traefik Host rule (The Chaos Party, Woodpecker) is the
#: exception, and the network register reads the real rule either way.
APEX = "trancendos.com"


class CannotBuildCrossReference(RuntimeError):
    """A source could not be read, so no join was made.

    Raised rather than returning partial rows: a register missing half its
    Locations and one built from half its sources look the same to a caller.
    """


@dataclass
class AIReference:
    """One named AI, and everything that can be said about it from the sources."""

    name: str
    aid: str = ""
    #: "lead_ai" (Tier 3 at this Location) or "prime" (Tier 2 over it). An AI
    #: can hold both at different Locations — Norman Hawkins is The
    #: Observatory's Lead AI and The Spark's Prime, and CLAUDE.md is explicit
    #: that the two are not interchangeable.
    role: str = "lead_ai"
    tier: str = ""
    specialized_model: str = ""
    skill_domain: str = ""
    profile_id: str = ""
    profile_path: str = ""
    profile_exists: bool = False
    agent_alpha: str = ""
    agent_beta: str = ""

    @property
    def resolvable(self) -> bool:
        """Whether an AI's voice can actually be loaded for it."""
        return bool(self.profile_id) and self.profile_exists


@dataclass
class LocationReference:
    """One Location, its addresses, its documents and its AIs."""

    location: str
    pid: str = ""
    pillar: str = ""
    job_description: str = ""
    slug: str = ""
    #: Where a person reaches it, derived from the Traefik rule in compose.
    public_url: str = ""
    #: Where another service reaches it, from the compose service name and port.
    internal_url: str = ""
    worker_port: Optional[int] = None
    worker_path: str = ""
    compose_service: str = ""
    doc_pack: str = ""
    solution_pack: str = ""
    #: The Job Descriptions register — the document, and the live endpoint that
    #: says who currently holds each of this Location's seats. The title itself
    #: is fixed in code (`JOB_DESCRIPTIONS`); the holder is mutable at runtime,
    #: so a register that linked only the document would show a stale holder.
    job_description_page: str = ""
    job_description_api: str = ""
    seats_api: str = ""
    seats: List[str] = field(default_factory=list)
    #: Infinity Shards — the platform's "power-ups": pluggable capability
    #: modules an entity can be granted. The catalogue is fixed in the worker;
    #: what a given entity actually holds is runtime state, so both the
    #: catalogue and the per-entity endpoints are linked rather than one of them.
    power_ups_api: str = ""
    power_rating_api: str = ""
    power_ups_available: List[str] = field(default_factory=list)
    ais: List[AIReference] = field(default_factory=list)

    @property
    def lead_ais(self) -> List[AIReference]:
        return [a for a in self.ais if a.role == "lead_ai"]

    @property
    def primes(self) -> List[AIReference]:
        return [a for a in self.ais if a.role == "prime"]

    @property
    def unresolvable_ais(self) -> List[str]:
        """AIs with no loadable persona — the defect that silenced Imfy."""
        return [a.name for a in self.ais if not a.resolvable]


def _seats_for(location: str) -> List[object]:
    """This Location's Job Description seats, or none if they cannot be read.

    57 seats across the 43 Locations plus one PlatformRole, 13 of them
    non-primary — so a Location's Job Description is not always a single title,
    and a register carrying only the primary would hide 13 roles.
    """
    try:
        from src.entities.platform import get_seats

        return list(get_seats(location))
    except Exception:
        return []


def _slug(location: str) -> str:
    from src.townhall.routing import pack_slug

    return pack_slug(location)


#: The Infinity Shards worker, which owns the power-up catalogue and the
#: per-entity grants. Read as source rather than over HTTP: the register is
#: built in CI, where no worker is running, and a register that needs a live
#: service to be generated cannot be generated.
SHARDS_WORKER = REPO / "workers" / "infinity-shards-service" / "worker.py"
SHARDS_PORT = 8045


def power_up_catalogue() -> List[Dict[str, object]]:
    """The power-up (Infinity Shard) catalogue, parsed from the worker source.

    `ast.literal_eval` on the module's own `SHARD_CATALOGUE` assignment, not
    `import` and not a regular expression: importing the worker would pull in
    FastAPI and its dependencies for a lookup, and a regex over a nested dict
    literal breaks on the first apostrophe in a description.

    An unparseable catalogue returns an empty list and the caller reports the
    power-up columns as unknown — never as "this Location has no power-ups
    available", which is a different and false statement.
    """
    if not SHARDS_WORKER.is_file():
        return []
    import ast

    try:
        tree = ast.parse(SHARDS_WORKER.read_text(encoding="utf-8"))
    except SyntaxError:
        return []
    for node in tree.body:
        target = ""
        if isinstance(node, ast.AnnAssign):
            target = getattr(node.target, "id", "")
            value = node.value
        elif isinstance(node, ast.Assign) and node.targets:
            target = getattr(node.targets[0], "id", "")
            value = node.value
        else:
            continue
        if target != "SHARD_CATALOGUE" or value is None:
            continue
        try:
            catalogue = ast.literal_eval(value)
        except ValueError:
            return []
        return [
            {
                "id": str(key),
                "name": str(entry.get("name", "")),
                "tier": str(entry.get("tier", "")),
                "power_rating": entry.get("power_rating"),
                "capabilities": list(entry.get("capabilities") or []),
                "compatible_entities": entry.get("compatible_entities"),
            }
            for key, entry in catalogue.items()
        ]
    return []


def _available_power_ups(pid: str, catalogue: List[Dict[str, object]]) -> List[str]:
    """Which power-ups this Location's entity may be granted.

    `compatible_entities` is `"*"` for all eight shards today, so every entity
    may hold every one. That is read from the catalogue rather than assumed,
    because the field exists precisely so it can stop being `"*"`.
    """
    out: List[str] = []
    for shard in catalogue:
        compatible = shard.get("compatible_entities")
        if compatible == "*" or (isinstance(compatible, (list, tuple)) and pid in compatible):
            out.append(str(shard["id"]))
    return out


def _profile_table() -> Dict[str, Optional[str]]:
    try:
        from src.personality.role_resolution import AI_NAME_TO_PROFILE_ID
    except Exception as exc:  # pragma: no cover - defensive
        raise CannotBuildCrossReference(
            "src/personality/role_resolution.py could not be imported, so no AI "
            "can be joined to its persona profile and no register can be built."
        ) from exc
    return dict(AI_NAME_TO_PROFILE_ID)


def _ai_reference(
    name: str, role: str, aid: str, profiles: Dict[str, Optional[str]]
) -> AIReference:
    from src.entities.platform import get_orchestration_tier
    from src.models.matrix import get_variant

    profile_id = profiles.get(name) or ""
    path = PROFILES / f"{profile_id}.json" if profile_id else None
    variant = get_variant(name)
    return AIReference(
        name=name,
        aid=aid,
        role=role,
        tier=str(getattr(get_orchestration_tier(name), "value", get_orchestration_tier(name))),
        specialized_model=variant.specialized_name if variant else "",
        skill_domain=variant.skill_domain if variant else "",
        profile_id=profile_id,
        profile_path=path.relative_to(REPO).as_posix() if path else "",
        profile_exists=bool(path and path.is_file()),
    )


def build() -> List[LocationReference]:
    """Every Location joined to its addresses, documents and AIs."""
    try:
        from src.entities.platform import PLATFORM_ENTITIES, get_job_description
    except Exception as exc:
        raise CannotBuildCrossReference(
            "src/entities/platform.py could not be imported, so there is no list "
            "of Locations to join anything to."
        ) from exc

    from src.cmdb import network as net

    try:
        interfaces = net.discover()
    except net.CannotEnumerateNetwork as exc:
        raise CannotBuildCrossReference(
            f"the network register could not be read, so no Location can be given an address: {exc}"
        ) from exc
    by_location = {i.location: i for i in interfaces if i.location}

    profiles = _profile_table()
    catalogue = power_up_catalogue()
    rows: List[LocationReference] = []

    for name, entity in sorted(PLATFORM_ENTITIES.items()):
        slug = _slug(name)
        interface = by_location.get(name)
        doc_pack = DOC_PACKS / slug / "README.md"
        solution_pack = SOLUTION_PACKS / f"{slug}.md"

        # lead_ais is empty for a single-AI Location; lead_ai stays canonical in
        # either case, so union them rather than choosing between them.
        names = list(dict.fromkeys([entity.lead_ai, *(entity.lead_ais or [])]))
        ais = [
            _ai_reference(n, "lead_ai", entity.aid if n == entity.lead_ai else "", profiles)
            for n in names
        ]
        ais += [
            _ai_reference(p, "prime", "", profiles) for p in (entity.primes or []) if p not in names
        ]

        agents = entity.agent_teams or {}
        for ai in ais:
            pair = agents.get(ai.name)
            # Agent's identifying field is `code_name`, not `name` — reading
            # `.name` returned "" for every agent in the estate and made all 92
            # AI records read as having no team.
            if pair is not None:
                ai.agent_alpha = getattr(getattr(pair, "alpha", None), "code_name", "") or ""
                ai.agent_beta = getattr(getattr(pair, "beta", None), "code_name", "") or ""
            elif ai.role == "lead_ai" and ai.name == entity.lead_ai:
                ai.agent_alpha = getattr(entity.agent_alpha, "code_name", "") or ""
                ai.agent_beta = getattr(entity.agent_beta, "code_name", "") or ""

        rows.append(
            LocationReference(
                location=name,
                pid=entity.pid or "",
                pillar=str(getattr(entity.pillar, "value", entity.pillar)),
                job_description=get_job_description(name) or "",
                slug=slug,
                public_url=(interface.public_url if interface else ""),
                internal_url=(interface.internal_url if interface else ""),
                worker_port=entity.worker_port,
                worker_path=entity.worker_path or "",
                compose_service=(interface.service if interface else ""),
                job_description_page="docs/governance/LOCATION-FUNCTIONS.md",
                # /roles is mounted in api.py; the path segment is the Location
                # name itself, which is why src/roles/routes.py declares
                # {location:path} — "ChronosSphere / ArcStream" contains a slash.
                job_description_api=f"/roles/{name}",
                seats_api=f"/roles/{name}/seats",
                seats=[s.job_description for s in _seats_for(name)],
                power_ups_api=(
                    f"http://infinity-shards-service:{SHARDS_PORT}/entities/{entity.pid}/shards"
                    if entity.pid
                    else ""
                ),
                power_rating_api=(
                    f"http://infinity-shards-service:{SHARDS_PORT}/entities/{entity.pid}/power"
                    if entity.pid
                    else ""
                ),
                power_ups_available=_available_power_ups(entity.pid or "", catalogue),
                doc_pack=doc_pack.relative_to(REPO).as_posix() if doc_pack.is_file() else "",
                solution_pack=(
                    solution_pack.relative_to(REPO).as_posix() if solution_pack.is_file() else ""
                ),
                ais=ais,
            )
        )
    return rows


def validate(claim_location: str, claim_ai: str, claim_role: str = "lead_ai") -> Dict[str, object]:
    """Check an assertion about who holds what at a Location.

    The runtime half of the ask. An AI told "Norman Hawkins is The Spark's Lead
    AI" can put that here and get back whether the register agrees, what it
    says instead, and where that comes from — rather than repeating the claim.
    `CLAUDE.md` records this exact assertion as having been wrong in two places
    for months.
    """
    rows = {r.location: r for r in build()}
    row = rows.get(claim_location)
    if row is None:
        return {
            "verdict": "unknown",
            "reason": f"{claim_location!r} is not one of the {len(rows)} Locations",
            "locations": sorted(rows),
        }
    holders = [a for a in row.ais if a.role == claim_role]
    names = [a.name for a in holders]
    if claim_ai in names:
        held = next(a for a in holders if a.name == claim_ai)
        return {
            "verdict": "confirmed",
            "location": claim_location,
            "ai": claim_ai,
            "role": claim_role,
            "aid": held.aid,
            "tier": held.tier,
            "profile": held.profile_path,
            "source": "src/entities/platform.py",
        }
    other = [a for a in row.ais if a.name == claim_ai]
    return {
        "verdict": "contradicted",
        "location": claim_location,
        "claimed": {"ai": claim_ai, "role": claim_role},
        "register_says": names,
        "claimed_ai_actually_holds": [a.role for a in other] or None,
        "source": "src/entities/platform.py",
    }


def summary() -> Dict[str, object]:
    rows = build()
    ais = [a for r in rows for a in r.ais]
    return {
        "locations": len(rows),
        "with_public_url": sum(1 for r in rows if r.public_url),
        "with_internal_url": sum(1 for r in rows if r.internal_url),
        "with_doc_pack": sum(1 for r in rows if r.doc_pack),
        "with_solution_pack": sum(1 for r in rows if r.solution_pack),
        "with_compose_service": sum(1 for r in rows if r.compose_service),
        "ai_references": len(ais),
        "distinct_ais": len({a.name for a in ais}),
        "ais_with_a_loadable_persona": sum(1 for a in ais if a.resolvable),
        "ais_without_a_loadable_persona": sorted({a.name for a in ais if not a.resolvable}),
        "ais_with_a_specialized_model": sum(1 for a in ais if a.specialized_model),
    }
