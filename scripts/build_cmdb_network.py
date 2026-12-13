#!/usr/bin/env python3
"""Build the CMDB's network register, and refuse a port that is already taken.

What this writes
----------------
``docs/architecture/ea-workbook/20_network.csv`` — one row per network
interface in the estate: the Location and PID it serves, every claim on its
port and which claim wins, the Traefik host rule and path prefix, and the
internal and public URL that follow from them. It is the twentieth workbook CSV
and the first with a network dimension; before it, the CMDB could not answer
"which port does this Location answer on?" at all.

``docs/architecture/cmdb/network.json`` — the same facts for the view page and
for anything that wants to ask the register a question at runtime.

Why it is generated and not maintained
--------------------------------------
Because `docs/governance/CONTAINER-JURISDICTION.md` already records what
happens otherwise: "a register nobody regenerates describes the estate it was
written for". Every value here is read from compose, the entity register, the
worker Dockerfiles and the worker sources. Nothing is asserted.

What ``--check`` fails on
-------------------------
1. **A stale register.** The committed CSV differs from what this script would
   write now.
2. **A host-side port conflict.** Two compose services publishing one host
   port. Ceiling zero — they cannot both bind it, so the stack does not start.
3. **An undeclared allocation conflict.** Two Configuration Items claiming one
   number as their service port, with no written reason in
   ``config/estate/port_allocations.yaml``.
4. **A monitoring target that names a port belonging to something else.**
   Prometheus scrapes by ``service:port``, and a wrong port there leaves the
   target simply down — indistinguishable from the service being down.

It does **not** fail on a Location with no port. 8 of the 43 have no worker
port because they are not deployed as workers at all (The Citadel is Docker
Compose and Traefik; The Spark is an in-process router). Reporting those as
defects would make the gate red for a reason nobody can fix, which
`scripts/check_docs_estate.py` already records as the way a gate gets waved
through.

Usage::

    python3 scripts/build_cmdb_network.py           # write the register
    python3 scripts/build_cmdb_network.py --check   # fail if stale or conflicted
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.cmdb import network as net  # noqa: E402

CSV_PATH = REPO / "docs" / "architecture" / "ea-workbook" / "20_network.csv"
JSON_PATH = REPO / "docs" / "architecture" / "cmdb" / "network.json"
ALLOCATIONS = REPO / "config" / "estate" / "port_allocations.yaml"

HEADER = [
    "NetworkID",
    "PID",
    "LocationName",
    "ServiceName",
    "Deployed",
    "Owned",
    "ServicePort",
    "PortSource",
    "HostPorts",
    "ContainerPorts",
    "TraefikTarget",
    "PortEnvVars",
    "DockerfileCmdPort",
    "CodeDefaultPort",
    "Protocol",
    "TraefikHostRule",
    "TraefikPathPrefix",
    "InternalURL",
    "PublicURL",
    "PortConflict",
    "ConflictWith",
    "ClaimDisagreements",
]


def _accepted() -> dict[int, dict]:
    """Allocation conflicts with a written reason, keyed by port."""
    if not ALLOCATIONS.is_file():
        return {}
    import yaml

    document = yaml.safe_load(ALLOCATIONS.read_text(encoding="utf-8")) or {}
    out: dict[int, dict] = {}
    for entry in document.get("accepted") or []:
        port = entry.get("port")
        if not isinstance(port, int):
            continue
        # `decided: 2026-12-07` parses as a datetime.date, which json.dumps
        # refuses. Stringified here rather than quoted in the YAML, so the file
        # stays an ordinary date a human can read and sort on.
        out[port] = {
            k: (v if isinstance(v, (str, int, list)) else str(v)) for k, v in entry.items()
        }
    return out


def _rows() -> tuple[list[list[str]], dict]:
    interfaces = net.discover()
    host = net.host_conflicts(interfaces)
    allocation = net.allocation_conflicts(interfaces)
    vendor = net.shared_vendor_defaults(interfaces)
    accepted = _accepted()

    rows: list[list[str]] = []
    for interface in sorted(interfaces, key=lambda i: i.ci_id):
        port = interface.authoritative_port
        conflict, conflict_with = "", ""
        # Host conflicts are keyed by HOST-side published ports, so they are
        # matched against this interface's own host publishes — not against
        # `authoritative_port`, which is the container-side number (Dockerfile
        # CMD / Traefik target / PORT env / container half of `ports:`).
        # Comparing the two could only coincide, which meant the one real host
        # conflict in the estate — woodpecker-server `8100:8000` against
        # nexus-ws-rs `8100:8004`, the pair that stopped the stack coming up —
        # read as blank in this column. CI still failed via `--check`'s own
        # loop, but the committed register, which is the artefact a person
        # reads, said nothing was wrong.
        clashing_host_ports = sorted(set(interface.host_published) & set(host))
        if clashing_host_ports:
            conflict = "TAKEN-HOST"
            others: list[str] = []
            for host_port in clashing_host_ports:
                others.extend(p for p in host[host_port] if p != interface.ci_id)
            conflict_with = ";".join(dict.fromkeys(others))
        elif port is not None:
            if port in allocation:
                conflict = "TAKEN-ACCEPTED" if port in accepted else "TAKEN-ALLOCATION"
                conflict_with = ";".join(p for p in allocation[port] if p != interface.ci_id)
            elif port in vendor:
                conflict = "SHARED-VENDOR-DEFAULT"
                conflict_with = ";".join(p for p in vendor[port] if p != interface.ci_id)
        rows.append(
            [
                interface.ci_id,
                interface.pid,
                interface.location,
                interface.service,
                "TRUE" if interface.deployed else "FALSE",
                "TRUE" if interface.owned else "FALSE",
                str(port) if port else "",
                interface.port_source,
                ";".join(str(p) for p in interface.host_published),
                ";".join(str(p) for p in interface.compose_published),
                str(interface.compose_target) if interface.compose_target else "",
                ";".join(f"{k}={v}" for k, v in sorted(interface.compose_env.items())),
                str(interface.dockerfile_cmd_port) if interface.dockerfile_cmd_port else "",
                str(interface.code_default_port) if interface.code_default_port else "",
                interface.protocol,
                interface.traefik_host,
                interface.traefik_prefix,
                interface.internal_url,
                interface.public_url,
                conflict,
                conflict_with,
                ";".join(interface.disagreements),
            ]
        )

    summary = net.summary()
    summary["accepted_allocation_conflicts"] = sorted(accepted)
    summary["undeclared_allocation_conflicts"] = sorted(p for p in allocation if p not in accepted)
    summary["monitoring_mismatches"] = net.monitoring_mismatches(interfaces)
    report = {
        "summary": summary,
        "interfaces": [dict(zip(HEADER, row, strict=True)) for row in rows],
        "accepted": {str(p): e for p, e in sorted(accepted.items())},
    }
    return rows, report


def _render(rows: list[list[str]]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(HEADER)
    writer.writerows(rows)
    return buffer.getvalue()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail when the register is stale, a host port is double-bound, an "
        "allocation conflict has no written reason, or a monitoring target "
        "names another service's port",
    )
    args = parser.parse_args()

    try:
        rows, report = _rows()
    except (net.CannotEnumerateNetwork, net.CannotReadMonitoring) as exc:
        # No measurement was taken. Reported as UNKNOWN rather than clean, per
        # docs/governance/IMMUNE-SYSTEM.md's rule for a sensor that cannot see.
        print(f"Network register: UNKNOWN — {exc}")
        return 2

    rendered = _render(rows)
    summary = report["summary"]

    if args.check:
        failures: list[str] = []
        if not CSV_PATH.is_file():
            failures.append(f"{CSV_PATH.relative_to(REPO)} does not exist")
        elif CSV_PATH.read_text(encoding="utf-8") != rendered:
            failures.append(
                f"{CSV_PATH.relative_to(REPO)} is stale — run "
                "`python3 scripts/build_cmdb_network.py`"
            )
        if not JSON_PATH.is_file():
            failures.append(f"{JSON_PATH.relative_to(REPO)} does not exist")
        elif json.loads(JSON_PATH.read_text(encoding="utf-8")) != report:
            failures.append(
                f"{JSON_PATH.relative_to(REPO)} is stale — run "
                "`python3 scripts/build_cmdb_network.py`"
            )

        for port, claimants in net.host_conflicts().items():
            failures.append(
                f"host port {port} is published by {', '.join(claimants)} — the host "
                "network namespace is shared, so the second to bind fails and the "
                "stack does not come up"
            )
        for port in summary["undeclared_allocation_conflicts"]:
            claimants = net.allocation_conflicts()[port]
            failures.append(
                f"port {port} is claimed as the service port by {', '.join(claimants)} "
                "with no written reason — decide it, then record it in "
                "config/estate/port_allocations.yaml"
            )
        for service, detail in summary["monitoring_mismatches"].items():
            failures.append(
                f"monitoring scrapes {service} on {detail['scraped']} but the register "
                f"says it answers on {detail['register']} — a wrong port here leaves "
                "the target simply down, which looks like the service being down"
            )

        if failures:
            print("CMDB network register check FAILED:")
            for failure in failures:
                print(f"  - {failure}")
            return 1

        print(
            f"CMDB network register OK — {summary['interfaces']} interfaces, "
            f"{summary['ports_claimed']} ports claimed, 0 host conflicts, "
            f"{len(summary['accepted_allocation_conflicts'])} accepted allocation "
            f"conflicts, {summary['shared_vendor_defaults']} shared vendor defaults, "
            "0 monitoring mismatches."
        )
        return 0

    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    CSV_PATH.write_text(rendered, encoding="utf-8")
    JSON_PATH.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {CSV_PATH.relative_to(REPO)} ({len(rows)} interfaces)")
    print(f"Wrote {JSON_PATH.relative_to(REPO)}")
    print(
        f"  ports claimed: {summary['ports_claimed']}; host conflicts: "
        f"{summary['host_conflicts']}; allocation conflicts: "
        f"{summary['allocation_conflicts']} "
        f"({len(summary['undeclared_allocation_conflicts'])} undeclared); "
        f"shared vendor defaults: {summary['shared_vendor_defaults']}; "
        f"next free port: {summary['next_free_port']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
