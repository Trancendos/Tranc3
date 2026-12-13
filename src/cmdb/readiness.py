"""How complete each Location's CMDB record is, and whether it is ready to go live.

Two questions, deliberately not one
-----------------------------------
The owner asked for a colour on each Location and each AI: "flag AI's and
Locations that are fully filled in within the CMDB as red, and if it's all
Completed and ready to go live Make it have an gold border with green inside."

As written those two clauses contradict each other — "fully filled in" cannot
be red *and* "all Completed" be gold-on-green. The reading taken here, and
stated plainly so it can be overruled:

* **red** — the CMDB record is NOT fully filled in. Something is missing.
* **gold border, green fill** — fully filled in AND ready to go live.
* **amber** — fully filled in but not yet ready to go live.

The third state is not an invention for its own sake. It is the commonest
state in this estate and the two-colour scheme has nowhere to put it: a
Location can have every CMDB field populated and still have no health check, no
monitoring target and no route. Colouring that green would say it is ready when
it is not, and colouring it red would say its record is incomplete when it is
not. Both are lies, so it gets its own colour.

Why completeness and readiness are separate predicates
------------------------------------------------------
`scripts/build_solution_packs.py`'s `readiness()` scores presence: status ✅
+3, path exists +2, three Python files +2, a compose service +2, one test +1.
That is the same shape as the defect `scripts/vulnerability_census.py`
documents — `security_score.py` reported 100% while 31 vulnerabilities were
open — because presence is not function. A Location with a directory, three
files and a compose entry scores 10/10 and may answer nothing.

So nothing here scores. Each property is a named yes/no with a source, a
Location is complete only when every completeness property holds, and ready
only when every readiness property holds. A property that could not be
evaluated is `unknown`, counted apart from `yes` — the rule
`docs/architecture/conformance.json` already applies, for the reason
`IMMUNE-SYSTEM.md` gives: an unevaluated property read as a passing one is how
a blind sensor reports a clean estate.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
SERVICE_INVENTORY = REPO / "docs" / "architecture" / "ea-workbook" / "02_service_inventory.csv"
COMPOSE = REPO / "docker-compose.production.yml"
CONFORMANCE = REPO / "docs" / "architecture" / "conformance.json"

#: Colour tokens. Named rather than hex so the view page owns the palette and
#: this module owns the verdict.
RED = "incomplete"
AMBER = "complete-not-ready"
GOLD_GREEN = "complete-and-ready"


class CannotAssessReadiness(RuntimeError):
    """A source could not be read, so no assessment was made."""


@dataclass
class Property:
    """One named yes/no/unknown, and where the answer came from."""

    name: str
    state: str  # "yes" | "no" | "unknown"
    source: str
    detail: str = ""

    @property
    def holds(self) -> bool:
        return self.state == "yes"


@dataclass
class Assessment:
    """One subject's completeness and readiness, property by property."""

    subject: str
    kind: str  # "location" | "ai"
    completeness: List[Property] = field(default_factory=list)
    readiness: List[Property] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        return bool(self.completeness) and all(p.holds for p in self.completeness)

    @property
    def ready(self) -> bool:
        return bool(self.readiness) and all(p.holds for p in self.readiness)

    @property
    def colour(self) -> str:
        if not self.complete:
            return RED
        return GOLD_GREEN if self.ready else AMBER

    @property
    def missing(self) -> List[str]:
        return [p.name for p in self.completeness if not p.holds]

    @property
    def not_ready_because(self) -> List[str]:
        return [p.name for p in self.readiness if not p.holds]

    @property
    def unknowns(self) -> List[str]:
        return [p.name for p in (*self.completeness, *self.readiness) if p.state == "unknown"]

    def to_dict(self) -> Dict[str, object]:
        return {
            "subject": self.subject,
            "kind": self.kind,
            "colour": self.colour,
            "complete": self.complete,
            "ready": self.ready,
            "missing": self.missing,
            "not_ready_because": self.not_ready_because,
            "unknowns": self.unknowns,
            "completeness": [
                {"name": p.name, "state": p.state, "source": p.source, "detail": p.detail}
                for p in self.completeness
            ],
            "readiness": [
                {"name": p.name, "state": p.state, "source": p.source, "detail": p.detail}
                for p in self.readiness
            ],
        }


def _yn(condition: bool, name: str, source: str, detail: str = "") -> Property:
    return Property(name=name, state="yes" if condition else "no", source=source, detail=detail)


def _cmdb_pids() -> Dict[str, List[str]]:
    """Which ServiceIDs each PID owns in the service inventory."""
    if not SERVICE_INVENTORY.is_file():
        raise CannotAssessReadiness(
            f"{SERVICE_INVENTORY} is missing, so no Location can be checked for a CMDB service row."
        )
    out: Dict[str, List[str]] = {}
    with SERVICE_INVENTORY.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            pid = (row.get("PID") or "").strip()
            if pid:
                out.setdefault(pid, []).append((row.get("ServiceID") or "").strip())
    return out


def _compose_healthchecks() -> Dict[str, bool]:
    """Which compose services declare a health check."""
    try:
        import yaml
    except ImportError as exc:
        raise CannotAssessReadiness(
            "PyYAML is not installed, so no health check can be read from compose."
        ) from exc
    if not COMPOSE.is_file():
        raise CannotAssessReadiness(f"{COMPOSE} is missing, so no health check can be read.")
    document = yaml.safe_load(COMPOSE.read_text(encoding="utf-8")) or {}
    out: Dict[str, bool] = {}
    for name, spec in (document.get("services") or {}).items():
        if isinstance(spec, dict):
            out[name] = bool(spec.get("healthcheck"))
    return out


def _conformance() -> Dict[str, Dict[str, object]]:
    """The domain-model conformance row per Location, if the report exists.

    Absent, the two properties it feeds are `unknown` rather than `no`. The
    report is generated by `scripts/build_domain_model.py`, and a missing
    report means nobody asked — not that the estate failed.
    """
    if not CONFORMANCE.is_file():
        return {}
    import json

    document = json.loads(CONFORMANCE.read_text(encoding="utf-8"))
    rows = document.get("locations") or document.get("rows") or []
    return {r.get("location", ""): r for r in rows if isinstance(r, dict)}


def assess() -> List[Assessment]:
    """Every Location and every AI, assessed property by property."""
    from src.cmdb import crossref as xr
    from src.cmdb import network as net

    try:
        interfaces = net.discover()
    except net.CannotEnumerateNetwork as exc:
        raise CannotAssessReadiness(str(exc)) from exc
    try:
        rows = xr.build()
    except xr.CannotBuildCrossReference as exc:
        raise CannotAssessReadiness(str(exc)) from exc

    by_location = {i.location: i for i in interfaces if i.location}
    pids = _cmdb_pids()
    healthchecks = _compose_healthchecks()
    conformance = _conformance()
    try:
        monitored = set(net.monitoring_targets())
    except net.CannotReadMonitoring:
        # Deliberately leave `monitored` unbound. It was assigned `set()` here
        # and CodeQL flagged the assignment as unused, correctly: the only
        # reader is guarded by `monitoring_known`, so the empty set could never
        # be read. Leaving it unbound is the stronger statement — a future
        # reader that forgets the guard raises NameError instead of quietly
        # treating "could not read prometheus.yml" as "nothing is monitored",
        # which is the failure IMMUNE-SYSTEM.md exists to forbid.
        monitoring_known = False
    else:
        monitoring_known = True

    host_clashes = net.host_conflicts(interfaces)
    allocation = net.allocation_conflicts(interfaces)
    accepted = _accepted_ports()

    out: List[Assessment] = []

    for row in rows:
        interface = by_location.get(row.location)
        conf = conformance.get(row.location, {})
        service_ids = pids.get(row.pid, [])

        completeness = [
            _yn(bool(row.pid), "pid", "src/entities/platform.py"),
            _yn(bool(row.pillar), "pillar", "src/entities/platform.py"),
            _yn(
                bool(row.job_description),
                "job_description",
                "docs/governance/LOCATION-FUNCTIONS.md",
            ),
            _yn(bool(row.ais), "named_ais", "src/entities/platform.py"),
            _yn(
                not row.unresolvable_ais,
                "every_ai_has_a_persona",
                "src/personality/role_resolution.py",
                ";".join(row.unresolvable_ais),
            ),
            _yn(
                bool(service_ids),
                "cmdb_service_row",
                "docs/architecture/ea-workbook/02_service_inventory.csv",
                ";".join(service_ids),
            ),
            _yn(
                interface is not None,
                "network_record",
                "docs/architecture/ea-workbook/20_network.csv",
            ),
            _yn(bool(row.doc_pack), "doc_pack", "docs/services/"),
            _yn(bool(row.solution_pack), "solution_pack", "docs/solution-packs/"),
            _yn(bool(row.worker_path), "code_path", "src/entities/platform.py"),
        ]
        if conf:
            env_status = str(conf.get("env_status") or "")
            completeness.append(
                Property(
                    name="environment_declared",
                    state={"ok": "yes", "undeclared": "no"}.get(env_status, "unknown"),
                    source="docs/architecture/conformance.json",
                    detail=env_status or "not evaluated",
                )
            )
        else:
            completeness.append(
                Property(
                    name="environment_declared",
                    state="unknown",
                    source="docs/architecture/conformance.json",
                    detail="report absent — run scripts/build_domain_model.py",
                )
            )

        port = interface.authoritative_port if interface else None
        clash = ""
        if port is not None:
            if port in host_clashes:
                clash = f"host:{port}"
            elif port in allocation and port not in accepted:
                clash = f"allocation:{port}"

        readiness = [
            _yn(
                bool(row.public_url or row.internal_url),
                "addressable",
                "docker-compose.production.yml (Traefik labels, ports)",
                row.public_url or row.internal_url,
            ),
            _yn(
                bool(interface and interface.deployed and interface.owned),
                "deployed_from_this_repo",
                "docker-compose.production.yml",
            ),
            _yn(
                bool(interface and healthchecks.get(interface.service)),
                "healthcheck_declared",
                "docker-compose.production.yml",
            ),
            _yn(bool(row.doc_pack and row.solution_pack), "documented", "docs/"),
            _yn(bool(service_ids), "cmdb_registered", "02_service_inventory.csv"),
            _yn(
                not row.unresolvable_ais,
                "ai_voice_loadable",
                "src/personality/profiles/",
            ),
            _yn(not clash, "no_unresolved_port_conflict", "src/cmdb/network.py", clash),
        ]
        if monitoring_known:
            readiness.append(
                _yn(
                    bool(interface and interface.service in monitored),
                    "monitoring_target",
                    "monitoring/prometheus.yml",
                )
            )
        else:
            readiness.append(
                Property(
                    name="monitoring_target",
                    state="unknown",
                    source="monitoring/prometheus.yml",
                    detail="configuration unreadable",
                )
            )

        out.append(
            Assessment(
                subject=row.location,
                kind="location",
                completeness=completeness,
                readiness=readiness,
            )
        )

    location_by_name = {a.subject: a for a in out}

    # AIs are assessed against their own record and their Location's readiness:
    # a persona with nowhere to answer from is not live, however complete.
    seen: set[tuple[str, str, str]] = set()
    for row in rows:
        for ai in row.ais:
            key = (ai.name, ai.role, row.location)
            if key in seen:
                continue
            seen.add(key)
            host = location_by_name.get(row.location)
            out.append(
                Assessment(
                    subject=f"{ai.name} @ {row.location} ({ai.role})",
                    kind="ai",
                    completeness=[
                        _yn(bool(ai.name), "name", "src/entities/platform.py"),
                        _yn(bool(ai.role), "role", "src/entities/platform.py"),
                        _yn(bool(ai.tier), "orchestration_tier", "src/entities/platform.py"),
                        _yn(
                            bool(ai.profile_id),
                            "persona_mapped",
                            "src/personality/role_resolution.py",
                        ),
                        _yn(
                            ai.profile_exists,
                            "persona_file_exists",
                            ai.profile_path or "src/personality/profiles/",
                        ),
                        _yn(bool(row.location), "located", "src/entities/platform.py"),
                        # Deliberately NOT requiring an AID. The ID taxonomy
                        # issues one AID per Location (AID-XXX-01), so a co-lead
                        # — Slime, Sam King, Alice Dream, The Orb of Orisis —
                        # has none by design. Requiring it would paint five
                        # correctly-registered AIs red for following the rule.
                        # Required of a Lead AI, which staffs the Location, and
                        # NOT of a Prime, which oversees one it does not staff.
                        # Norman Hawkins has The Observatory's Agent Alpha/Beta
                        # as its Lead AI and no team at The Spark, where he is
                        # Prime; requiring one of him there would paint a
                        # correctly-registered AI red.
                        Property(
                            name="agent_pair",
                            state=(
                                "yes"
                                if (ai.agent_alpha and ai.agent_beta)
                                else ("yes" if ai.role == "prime" else "no")
                            ),
                            source="src/entities/platform.py agent_teams",
                            detail=(
                                f"{ai.agent_alpha}/{ai.agent_beta}"
                                if ai.agent_alpha
                                else "not required of a Prime"
                            ),
                        ),
                    ],
                    readiness=[
                        _yn(ai.profile_exists, "voice_loadable", ai.profile_path or ""),
                        _yn(bool(ai.tier), "model_tier_resolved", "src/models/matrix.py"),
                        _yn(
                            bool(host and host.ready),
                            "location_ready",
                            "this module",
                            row.location,
                        ),
                    ],
                )
            )

    return out


def _accepted_ports() -> set[int]:
    path = REPO / "config" / "estate" / "port_allocations.yaml"
    if not path.is_file():
        return set()
    import yaml

    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {
        entry["port"]
        for entry in (document.get("accepted") or [])
        if isinstance(entry.get("port"), int)
    }


def summary(assessments: Optional[List[Assessment]] = None) -> Dict[str, object]:
    rows = assess() if assessments is None else assessments
    locations = [a for a in rows if a.kind == "location"]
    ais = [a for a in rows if a.kind == "ai"]

    def counts(group: List[Assessment]) -> Dict[str, int]:
        return {
            "total": len(group),
            RED: sum(1 for a in group if a.colour == RED),
            AMBER: sum(1 for a in group if a.colour == AMBER),
            GOLD_GREEN: sum(1 for a in group if a.colour == GOLD_GREEN),
            "with_unknowns": sum(1 for a in group if a.unknowns),
        }

    blockers: Dict[str, int] = {}
    for assessment in locations:
        for name in assessment.missing:
            blockers[f"missing:{name}"] = blockers.get(f"missing:{name}", 0) + 1
        for name in assessment.not_ready_because:
            blockers[f"not_ready:{name}"] = blockers.get(f"not_ready:{name}", 0) + 1

    return {
        "locations": counts(locations),
        "ais": counts(ais),
        "blockers": dict(sorted(blockers.items(), key=lambda kv: (-kv[1], kv[0]))),
    }
