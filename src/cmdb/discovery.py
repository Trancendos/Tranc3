"""Discovery: things in the estate that the CMDB does not hold.

The owner's ask: "Also a page for new detections (something similar to service
now's discovery module)."

What ServiceNow Discovery does, and what it cannot do here
----------------------------------------------------------
ServiceNow Discovery probes a network — it sweeps IP ranges, connects to hosts,
runs credentialed patterns, and reconciles what it finds against the CMDB by
identification rules. It needs a running estate to probe.

This estate is in its cloud-only phase: the Citadel host is awaiting repair
funding and the self-hosted stack is not up, so there is nothing to sweep. A
probe-based discovery here would return nothing and report an empty estate,
which is the worst possible answer — it looks like a clean result.

So discovery here reads the **declarations** instead: compose, `api.py`, the
worker directories, the Prometheus targets, the persona profiles, the port
registers. That is a real and different kind of discovery, and it catches the
class of drift this repository actually accumulates — something added to the
estate and never added to the register. It is honest about the substitution
rather than claiming to be a network scan.

Why state is persisted
----------------------
"New detections" is a claim about time, and a scan with no memory cannot make
it: every run would report everything it found as new. `config/estate/
discovery_state.json` records each detection's first-seen and last-seen run,
so **new** means "not present in the previous scan", **standing** means seen
before and still unreconciled, and **closed** means it stopped appearing.

Three dispositions, and only one of them is a judgement
-------------------------------------------------------
* ``new`` / ``standing`` — the queue. Nobody has decided yet.
* ``reconciled`` — the thing was added to a register, so the detection stops
  firing on its own. Not a disposition anyone types; it is the absence of a
  finding.
* ``ignored`` — a written reason in ``config/estate/discovery_ignore.yaml``.
  The Backlog Routing Register's rule, applied here: an undecided item stays in
  the queue rather than being assigned away by judgement, and a decision has to
  be written down to count.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
STATE = REPO / "config" / "estate" / "discovery_state.json"
IGNORE = REPO / "config" / "estate" / "discovery_ignore.yaml"
SERVICE_INVENTORY = REPO / "docs" / "architecture" / "ea-workbook" / "02_service_inventory.csv"
WORKERS = REPO / "workers"
API = REPO / "api.py"
PROFILES = REPO / "src" / "personality" / "profiles"

_INCLUDE_ROUTER = re.compile(r"app\.include_router\(\s*([A-Za-z_][A-Za-z0-9_]*)")


class CannotDiscover(RuntimeError):
    """A source could not be read, so no scan was performed."""


@dataclass
class Detection:
    """One thing found in the estate that no register holds."""

    detection_id: str
    kind: str
    identity: str
    found_in: str
    why_it_matters: str
    proposed_ci: str = ""
    first_seen: str = ""
    last_seen: str = ""
    #: "new" | "standing" | "ignored"
    disposition: str = "new"
    ignore_reason: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "detection_id": self.detection_id,
            "kind": self.kind,
            "identity": self.identity,
            "found_in": self.found_in,
            "why_it_matters": self.why_it_matters,
            "proposed_ci": self.proposed_ci,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "disposition": self.disposition,
            "ignore_reason": self.ignore_reason,
        }


def _ignored() -> Dict[str, str]:
    """Detection ids with a written reason, mapped to that reason."""
    if not IGNORE.is_file():
        return {}
    import yaml

    document = yaml.safe_load(IGNORE.read_text(encoding="utf-8")) or {}
    out: Dict[str, str] = {}
    for entry in document.get("ignored") or []:
        detection_id = entry.get("detection_id")
        reason = (entry.get("reason") or "").strip()
        # An ignore with no reason is not an ignore. It is a silent deletion
        # from the queue, which is what this file exists to prevent.
        if detection_id and reason:
            out[str(detection_id)] = reason
    return out


def _known_service_names() -> set[str]:
    import csv

    if not SERVICE_INVENTORY.is_file():
        raise CannotDiscover(
            f"{SERVICE_INVENTORY} is missing, so nothing can be compared against the "
            "CMDB and no scan was performed."
        )
    names: set[str] = set()
    with SERVICE_INVENTORY.open(newline="", encoding="utf-8") as handle:
        for row in csv.DictReader(handle):
            for field_name in ("ServiceName", "ServiceID"):
                value = (row.get(field_name) or "").strip()
                if value:
                    names.add(value.lower())
    return names


def _normalise(value: str) -> str:
    """Lowercase, with every run of non-alphanumerics collapsed to one hyphen.

    So the compose service `blender-worker`, the ServiceName "Blender Worker"
    and "blender_worker" all compare equal, while remaining distinct from any
    other identity.
    """
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def _mentions(haystack: set[str], needle: str) -> bool:
    """Whether the CMDB holds a row whose ServiceName or ServiceID IS this
    identity.

    Exact, normalised identity — not substring membership, and not the Notes
    field. Until 2026-12-13 `_known_service_names()` added each row's entire
    free-text Notes as if it were a name and this function asked whether the
    identity appeared anywhere inside one. A service merely *described* in some
    unrelated row's note was therefore suppressed as already-known.

    The live case that exposed it: compose defines `blender-worker`, built from
    this repository, with no service row of its own — the exact finding
    discovery exists to raise. SRV-DIMNEXUS-001's note happens to read "a
    separate, undocumented 'blender-worker' service (not in CLAUDE.md or
    PLATFORM_ENTITIES.md at all)", and that sentence naming it was enough to
    suppress a detection for any service a note happened to describe. (The
    reported live case, `blender-worker`, was not actually one: it holds
    SRV-BLENDER-001 and is correctly known. The mechanism was real even though
    that example was not.)

    Matching is equality against two declared spellings of each row, not a
    similarity score: `service_docpack_map.py` records that fuzzy name-matching
    against this CMDB was tried and rejected after producing confirmed wrong
    matches. The two spellings exist because the inventory names services by
    role and compose names them by container — "The Basement" against
    `basement`, "The Chaos Party" against `chaos-party`, "API Gateway
    (self-hosted worker)" against `api-gateway`. Dropping a leading article and
    a trailing parenthetical is a rule a reader can check; treating "close
    enough" as a match is not.
    """
    target = _normalise(needle)
    for name in haystack:
        spelling = _normalise(name)
        if target == spelling:
            return True
        if spelling.startswith("the-") and target == spelling[len("the-") :]:
            return True
        bare = _normalise(name.split("(")[0])
        if bare and (target == bare or (bare.startswith("the-") and target == bare[4:])):
            return True
    return False


def scan() -> List[Detection]:
    """Everything the estate declares that no register holds."""
    from src.cmdb import network as net

    known = _known_service_names()
    found: List[Detection] = []

    def add(kind: str, identity: str, found_in: str, why: str, proposed: str = "") -> None:
        found.append(
            Detection(
                detection_id=f"DET-{kind.upper()}-{re.sub(r'[^A-Za-z0-9]+', '-', identity).strip('-').upper()}",
                kind=kind,
                identity=identity,
                found_in=found_in,
                why_it_matters=why,
                proposed_ci=proposed,
            )
        )

    # 1. A compose service the CMDB does not name. The estate runs 174
    #    containers against 95 service rows, so most of these are real.
    try:
        interfaces = net.discover()
    except net.CannotEnumerateNetwork as exc:
        raise CannotDiscover(str(exc)) from exc
    for interface in interfaces:
        if not interface.service or not interface.owned:
            continue
        if _mentions(known, interface.service):
            continue
        add(
            "compose-service",
            interface.service,
            "docker-compose.production.yml",
            "built from this repository and deployed, with no row in the service "
            "inventory — so nothing joins it to a Location, an owner or a change record",
            f"SRV-{interface.service.upper().replace('-', '')[:20]}-001",
        )

    # 2. A worker directory with a Dockerfile and no compose service. Something
    #    somebody built and nobody deployed, which is the shape of the three
    #    unreviewed rate-limit rewrites the inventory already records.
    deployed_paths = {(i.service or "") for i in interfaces}
    if WORKERS.is_dir():
        for directory in sorted(WORKERS.iterdir()):
            if not directory.is_dir() or not (directory / "Dockerfile").is_file():
                continue
            if directory.name in deployed_paths:
                continue
            add(
                "undeployed-worker",
                directory.name,
                f"workers/{directory.name}/Dockerfile",
                "a buildable worker with no compose service — it cannot receive traffic, "
                "and nothing says whether that is deliberate",
            )

    # 3. A router mounted in api.py whose name no register mentions. These are
    #    in-process Locations, the class whose duplication CLAUDE.md records
    #    being swept four times.
    if API.is_file():
        text = API.read_text(encoding="utf-8")
        for name in sorted(set(_INCLUDE_ROUTER.findall(text))):
            identity = name.strip("_").replace("_router", "").replace("_", "-")
            if not identity or _mentions(known, identity):
                continue
            add(
                "mounted-router",
                identity,
                "api.py app.include_router()",
                "mounted in the running application with no service row — an in-process "
                "Location the CMDB cannot see",
            )

    # 4. A Prometheus target naming a service the register does not hold. The
    #    inverse of monitoring_mismatches(), which compares ports for services
    #    the register DOES hold.
    try:
        targets = net.monitoring_targets()
    except net.CannotReadMonitoring as exc:
        # Not `targets = {}`. With an unreadable or missing prometheus.yml the
        # monitored-unknown sensor would report zero detections, which is what a
        # clean estate reports — the "a probe that finds nothing reports an
        # empty estate" failure this module's own docstring exists to prevent,
        # and which every other unreadable source here already raises on.
        raise CannotDiscover(
            f"cannot read the monitoring configuration, so the monitored-unknown "
            f"sensor cannot see: {exc}"
        ) from exc
    service_names = {i.service for i in interfaces if i.service}
    for host in sorted(targets):
        if host in service_names or host in {"localhost"} or _mentions(known, host):
            continue
        add(
            "monitored-unknown",
            host,
            "monitoring/prometheus.yml",
            "scraped by Prometheus and present in no compose service and no service "
            "row — either a target for something that no longer exists, or a service "
            "nobody registered",
        )

    # 5. A persona profile belonging to no named AI. CLAUDE.md already names
    #    two (vesper-nightingale, atlas-meridian) as "unmapped pending future
    #    assignment"; this finds a third if one appears.
    if PROFILES.is_dir():
        try:
            from src.personality.role_resolution import AI_NAME_TO_PROFILE_ID

            mapped = {v for v in AI_NAME_TO_PROFILE_ID.values() if v}
        except Exception as exc:
            # Not `mapped = set()`. The mirror image of the monitoring case
            # above and worse: with nothing mapped, EVERY profile under
            # src/personality/profiles/ is reported as an unmapped persona —
            # dozens of confident fabricated findings, where the truth is that
            # the mapping could not be read at all.
            raise CannotDiscover(
                f"cannot read the persona role mapping, so every profile would be "
                f"reported as unmapped: {exc}"
            ) from exc
        for profile in sorted(PROFILES.glob("*.json")):
            if profile.stem in mapped or profile.stem.startswith("tranc3-"):
                continue
            add(
                "unmapped-persona",
                profile.stem,
                profile.relative_to(REPO).as_posix(),
                "a persona profile no named AI resolves to — it can be loaded by nothing, "
                "and an AI could be pointed at it by mistake",
            )

    # 6. A port allocated somewhere in the estate that the register does not
    #    claim. next_free_port() consults these; a reader should see them.
    claimed = set(net.port_claims(interfaces))
    for port, sources in net.reserved_ports().items():
        if port in claimed:
            continue
        add(
            "unregistered-port",
            str(port),
            ", ".join(sources),
            "allocated in an estate config file and claimed by no compose service or "
            "entity — it is neither free to reuse nor reachable",
        )

    return found


def reconcile(now: Optional[str] = None, write: bool = False) -> Dict[str, object]:
    """Scan, compare with the previous scan, and classify by age.

    `write=False` by default so that a read is a read. The page and CI check
    both read; only `scripts/cmdb_discovery.py --record` advances the state,
    because a check that mutates its own baseline can never fail twice.
    """
    stamp = now or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    previous: Dict[str, Dict[str, str]] = {}
    previous_run = ""
    if STATE.is_file():
        document = json.loads(STATE.read_text(encoding="utf-8"))
        previous = document.get("detections") or {}
        previous_run = document.get("last_run") or ""

    ignored = _ignored()
    detections = scan()
    current_ids = set()

    for detection in detections:
        current_ids.add(detection.detection_id)
        prior = previous.get(detection.detection_id)
        detection.first_seen = (prior or {}).get("first_seen") or stamp
        detection.last_seen = stamp
        if detection.detection_id in ignored:
            detection.disposition = "ignored"
            detection.ignore_reason = ignored[detection.detection_id]
        elif prior is None:
            detection.disposition = "new"
        else:
            detection.disposition = "standing"

    closed = [
        {"detection_id": key, **value}
        for key, value in sorted(previous.items())
        if key not in current_ids
    ]

    report = {
        "last_run": stamp,
        "previous_run": previous_run,
        "summary": {
            "total": len(detections),
            "new": sum(1 for d in detections if d.disposition == "new"),
            "standing": sum(1 for d in detections if d.disposition == "standing"),
            "ignored": sum(1 for d in detections if d.disposition == "ignored"),
            "closed_since_last_run": len(closed),
            "by_kind": _by_kind(detections),
            # An ignore id that matches nothing is a stale decision, and a
            # stale decision in an ignore file silently widens it next time the
            # id comes back around.
            "stale_ignores": sorted(set(ignored) - current_ids),
        },
        "detections": [d.to_dict() for d in detections],
        "closed": closed,
    }

    if write:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(
            json.dumps(
                {
                    "last_run": stamp,
                    "detections": {
                        d.detection_id: {
                            "first_seen": d.first_seen,
                            "last_seen": d.last_seen,
                            "kind": d.kind,
                            "identity": d.identity,
                        }
                        for d in detections
                    },
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )
    return report


def _by_kind(detections: List[Detection]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for detection in detections:
        out[detection.kind] = out.get(detection.kind, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))
