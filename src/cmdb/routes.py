"""The CMDB's runtime surface — the "connection in" for diagnosis and validation.

Why the registers need an endpoint at all
-----------------------------------------
Everything under `src/cmdb/` is derived from files and committed as CSV and
JSON, which is right: a register that needs a running service to be *generated*
cannot be generated in CI, and the estate's main problem is often that nothing
is running.

But generation and consultation are different jobs. The owner's ask about role
validation was explicit about the second — "This will be help diagnose
permissions issues faster if we have a connection in" — and the cross-reference
register's whole purpose is that an AI "can cross reference each other when
needed and validate information". Neither works if the only way to ask is to
read a CSV off disk.

So: generation stays offline and file-based; consultation gets this router,
mounted at ``/cmdb``. Nothing here writes. Nothing here is an enforcement
point — `src/auth/` and the generated row-level security policies decide what
may happen, and this answers questions *about* those decisions. A register that
can take the platform down stops being consulted.

Modular, and why it is a router rather than its own worker
-----------------------------------------------------------
The estate's pattern is a standalone worker per Location, and this is
deliberately not one. It reads the repository's own files — compose, the entity
register, the workbook — so it has to run where those are. A separate container
would need them mounted in, and `CLAUDE.md` records four rounds of exactly that
mistake: a `src/<thing>/` router and a `workers/<thing>/` worker both claiming
one Location, with the dead one left mounted. One surface, in the process that
already holds the files.

Caching
-------
Every answer is computed from the same handful of files, so the whole set is
built once and reused until the files change. `mtime` of the inputs is the
cache key rather than a TTL: a TTL either serves stale answers or recomputes
work nothing changed, and the inputs here are files whose modification time is
free to read.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query

from src.cmdb import crossref as xr
from src.cmdb import discovery as disc
from src.cmdb import network as net
from src.cmdb import rbac
from src.cmdb import readiness as rd
from src.cmdb import relations as rel

router = APIRouter(prefix="/cmdb", tags=["cmdb"])

REPO = Path(__file__).resolve().parents[2]

#: The files every answer derives from. Their newest mtime is the cache key.
_INPUTS = (
    REPO / "docker-compose.production.yml",
    REPO / "src" / "entities" / "platform.py",
    REPO / "docs" / "architecture" / "ea-workbook" / "02_service_inventory.csv",
    REPO / "monitoring" / "prometheus.yml",
    REPO / "config" / "estate" / "port_allocations.yaml",
)

_CACHE: Dict[str, Any] = {"key": None, "built_at": 0.0, "data": {}}


def _cache_key() -> float:
    newest = 0.0
    for path in _INPUTS:
        try:
            newest = max(newest, path.stat().st_mtime)
        except OSError:
            # A missing input is itself a state worth invalidating on, so it
            # contributes a distinct value rather than being skipped silently.
            newest = max(newest, -1.0)
    return newest


def _registers() -> Dict[str, Any]:
    """Build every register once, or return the cached build.

    Errors are cached too, as an ``unavailable`` entry. Retrying a failing
    import on every request turns one broken file into a request-rate problem,
    and the answer would be the same each time.
    """
    key = _cache_key()
    if _CACHE["key"] == key and _CACHE["data"]:
        return _CACHE["data"]

    data: Dict[str, Any] = {}
    for name, builder in (
        ("interfaces", net.discover),
        ("crossref", xr.build),
        ("readiness", rd.assess),
        ("standings", rel.build),
        ("seats", rbac.audit),
    ):
        try:
            data[name] = builder()
        except Exception as exc:
            data[name] = None
            data.setdefault("unavailable", {})[name] = f"{exc.__class__.__name__}: {exc}"
    _CACHE.update({"key": key, "built_at": time.time(), "data": data})
    return data


def _require(name: str) -> Any:
    data = _registers()
    value = data.get(name)
    if value is None:
        reason = (data.get("unavailable") or {}).get(name, "the register could not be built")
        # 503, not 500 and not an empty list: the register is unavailable, which
        # is a different answer from "the estate has none of these".
        raise HTTPException(status_code=503, detail=f"{name} register unavailable — {reason}")
    return value


@router.get("/health")
async def health() -> Dict[str, Any]:
    data = _registers()
    unavailable = data.get("unavailable") or {}
    return {
        "status": "degraded" if unavailable else "ok",
        "cached_at": _CACHE["built_at"],
        "registers": {
            name: ("unavailable" if data.get(name) is None else "ok")
            for name in ("interfaces", "crossref", "readiness", "standings", "seats")
        },
        "unavailable": unavailable,
    }


@router.get("/summary")
async def summary() -> Dict[str, Any]:
    assessments = _require("readiness")
    return {
        "network": net.summary(),
        "crossref": xr.summary(),
        "readiness": rd.summary(assessments),
        "roles": rbac.summary(_require("seats")),
        "standing": rel.summary(_require("standings")),
    }


@router.get("/locations")
async def locations() -> Dict[str, Any]:
    rows = _require("crossref")
    colours = {a.subject: a.colour for a in _require("readiness") if a.kind == "location"}
    return {
        "count": len(rows),
        "locations": [
            {
                "location": r.location,
                "pid": r.pid,
                "pillar": r.pillar,
                "job_description": r.job_description,
                "seats": r.seats,
                "public_url": r.public_url,
                "internal_url": r.internal_url,
                "doc_pack": r.doc_pack,
                "solution_pack": r.solution_pack,
                "power_ups_available": r.power_ups_available,
                "lead_ais": [a.name for a in r.lead_ais],
                "primes": [a.name for a in r.primes],
                "colour": colours.get(r.location, "unknown"),
            }
            for r in rows
        ],
    }


@router.get("/locations/{location:path}")
async def location(location: str) -> Dict[str, Any]:
    """One Location. ``{location:path}`` because "ChronosSphere / ArcStream"
    contains a slash — the same reason `src/roles/routes.py` declares it."""
    rows = {r.location: r for r in _require("crossref")}
    row = rows.get(location)
    if row is None:
        raise HTTPException(
            status_code=404,
            detail=f"{location!r} is not one of the {len(rows)} Locations",
        )
    assessment = next(
        (a for a in _require("readiness") if a.kind == "location" and a.subject == location),
        None,
    )
    interface = next(
        (i for i in _require("interfaces") if i.location == location),
        None,
    )
    return {
        "location": row.location,
        "pid": row.pid,
        "pillar": row.pillar,
        "job_description": row.job_description,
        "job_description_page": row.job_description_page,
        "job_description_api": row.job_description_api,
        "seats": row.seats,
        "seats_api": row.seats_api,
        "public_url": row.public_url,
        "internal_url": row.internal_url,
        "worker_path": row.worker_path,
        "doc_pack": row.doc_pack,
        "solution_pack": row.solution_pack,
        "power_ups_api": row.power_ups_api,
        "power_rating_api": row.power_rating_api,
        "power_ups_available": row.power_ups_available,
        "ais": [
            {
                "name": a.name,
                "aid": a.aid,
                "role": a.role,
                "tier": a.tier,
                "specialized_model": a.specialized_model,
                "profile": a.profile_path,
                "agent_alpha": a.agent_alpha,
                "agent_beta": a.agent_beta,
            }
            for a in row.ais
        ],
        "network": (
            {
                "service": interface.service,
                "port": interface.authoritative_port,
                "port_source": interface.port_source,
                "host_published": interface.host_published,
                "traefik_host": interface.traefik_host,
                "traefik_prefix": interface.traefik_prefix,
                "claimants_that_disagree": interface.disagreements,
            }
            if interface
            else None
        ),
        "readiness": assessment.to_dict() if assessment else None,
    }


@router.get("/ais")
async def ais() -> Dict[str, Any]:
    standings = _require("standings")
    return {
        "count": len(standings),
        "ais": [
            {
                "ai": s.ai,
                "tier": s.tier,
                "cohort": s.cohort,
                "locations": s.locations,
                "roles": s.roles,
                "components_met": s.met,
                "components_assessable": s.assessable,
                "shortfalls": [c.name for c in s.shortfalls],
            }
            for s in standings
        ],
    }


@router.get("/ais/{name}")
async def ai(name: str) -> Dict[str, Any]:
    standings = {s.ai: s for s in _require("standings")}
    standing = standings.get(name)
    if standing is None:
        raise HTTPException(
            status_code=404, detail=f"{name!r} is not one of the {len(standings)} named AIs"
        )
    cohort = rel.cohorts(_require("standings")).get(standing.cohort, {})
    return {
        **standing.to_dict(),
        # Always returned beside the AI's own count, never without it. A
        # component count on its own invites "lower than the others" with no
        # referent, and the cohort is what makes the comparison a fact.
        "cohort_context": cohort,
    }


@router.get("/validate")
async def validate(
    location: str = Query(..., description="One of the 43 Locations"),
    ai: str = Query(..., description="The AI the claim is about"),
    role: str = Query("lead_ai", description="lead_ai or prime"),
) -> Dict[str, Any]:
    """Check a claim about who holds what, rather than repeating it.

    `CLAUDE.md` records "Norman Hawkins is The Spark's Lead AI" having been
    believed in two places for months. This endpoint answers that question in
    one call, with what the register says instead and where it came from.
    """
    return xr.validate(location, ai, role)


@router.get("/permissions")
async def permissions(
    ai: str = Query(..., description="The AI whose grant is in question"),
    location: str = Query(..., description="The Location it would act at"),
    seat: str = Query("primary", description="Which seat at that Location"),
    action: str = Query("read"),
) -> Dict[str, Any]:
    """Walk every link between an AI and a seat and report where it breaks.

    The useful field is ``broke_at``. "Denied" is not an actionable sentence;
    "the seat exists, the AI holds it, and the domain model has no entities in
    that module yet" is.
    """
    try:
        return rbac.diagnose(ai, location, action=action, seat_id=seat).to_dict()
    except rbac.CannotValidateRoles as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/permissions/audit")
async def permissions_audit() -> Dict[str, Any]:
    seats = _require("seats")
    return {"summary": rbac.summary(seats), "seats": seats}


@router.get("/network/ports")
async def ports() -> Dict[str, Any]:
    interfaces = _require("interfaces")
    return {
        "summary": net.summary(),
        "host_conflicts": net.host_conflicts(interfaces),
        "allocation_conflicts": net.allocation_conflicts(interfaces),
        "shared_vendor_defaults": net.shared_vendor_defaults(interfaces),
    }


@router.get("/network/ports/{port}")
async def port(port: int) -> Dict[str, Any]:
    """Is this port already taken, and by what?

    The owner's question in one call: "if the same number is applied twice in
    the CMDB can we get it to flag that is already taken?"
    """
    interfaces = _require("interfaces")
    claims = net.port_claims(interfaces).get(port, [])
    reserved = net.reserved_ports().get(port, [])
    claimants = sorted({c.claimant for c in claims})
    return {
        "port": port,
        "taken": bool(claims or reserved),
        "claimants": claimants,
        "claims": [
            {"claimant": c.claimant, "source": c.source, "detail": c.detail} for c in claims
        ],
        "reserved_in": reserved,
        "host_conflict": port in net.host_conflicts(interfaces),
        "allocation_conflict": port in net.allocation_conflicts(interfaces),
        "suggestion": None if not (claims or reserved) else net.next_free_port(),
    }


@router.get("/network/next-free-port")
async def next_free_port(
    start: int = Query(8000, ge=1, le=65535),
    end: int = Query(8999, ge=1, le=65535),
) -> Dict[str, Any]:
    if end < start:
        raise HTTPException(status_code=400, detail="end must not be below start")
    return {
        "range": [start, end],
        "next_free_port": net.next_free_port(start, end),
        "sources_consulted": ["docker-compose.production.yml", "src/entities/platform.py"]
        + list(net._PORT_REGISTERS),
        "caveat": (
            "a suggestion to verify, not a guarantee — a port hard-coded in a file "
            "that is not one of the sources consulted stays invisible"
        ),
    }


@router.get("/readiness")
async def readiness(
    colour: Optional[str] = Query(
        None, description="incomplete, complete-not-ready or complete-and-ready"
    ),
) -> Dict[str, Any]:
    assessments: List[rd.Assessment] = _require("readiness")
    rows = [a for a in assessments if colour is None or a.colour == colour]
    return {
        "summary": rd.summary(assessments),
        "count": len(rows),
        "assessments": [a.to_dict() for a in rows],
    }


@router.get("/discovery")
async def discovery() -> Dict[str, Any]:
    """New detections. Read-only: the baseline is advanced by
    `scripts/cmdb_discovery.py --record`, never by somebody loading a page."""
    try:
        return disc.reconcile(write=False)
    except disc.CannotDiscover as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
