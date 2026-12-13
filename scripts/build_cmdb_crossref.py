#!/usr/bin/env python3
"""Build the CMDB's Location/AI cross-reference register.

What this writes
----------------
``docs/architecture/ea-workbook/21_cross_references.csv`` — one row per
Location: its PID, pillar, Job Description, the public URL a person reaches it
at, the internal URL another service reaches it at, its compose service, its
doc pack, its solution pack, and every AI that holds a role there with that
AI's AID, tier, specialized model and persona profile.

``docs/architecture/ea-workbook/22_ai_registry.csv`` — the same join from the
AI's side, one row per AI per role. An AI holding two roles at two Locations
gets two rows, because Norman Hawkins being The Observatory's Lead AI and The
Spark's Prime is two facts, and `CLAUDE.md` is explicit that collapsing them is
how a Prime ended up in a Lead AI column for four months.

``docs/architecture/cmdb/crossref.json`` — both directions plus the summary,
for the view page and for `src.cmdb.crossref.validate()` callers.

What ``--check`` fails on
-------------------------
1. A stale register.
2. A Location with no doc pack or no solution pack. Both were 43 of 43 when
   this was written, and the point of the check is to keep it that way: adding
   a Location without documenting it should not be possible quietly.
3. An AI with no loadable persona profile. This is the `Imfy` defect
   generalised — a named AI whose profile cannot be loaded answers in somebody
   else's voice or in none, and nothing used to notice.

It does **not** fail on a Location with no public URL. 17 of 43 have none
because they are in-process routers or infrastructure rather than
Traefik-routed workers; that is a readiness measurement, reported by
`scripts/build_cmdb_readiness.py`, not a documentation defect.

Usage::

    python3 scripts/build_cmdb_crossref.py           # write the registers
    python3 scripts/build_cmdb_crossref.py --check   # fail if stale or broken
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

from src.cmdb import crossref as xr  # noqa: E402

LOCATION_CSV = REPO / "docs" / "architecture" / "ea-workbook" / "21_cross_references.csv"
AI_CSV = REPO / "docs" / "architecture" / "ea-workbook" / "22_ai_registry.csv"
JSON_PATH = REPO / "docs" / "architecture" / "cmdb" / "crossref.json"

LOCATION_HEADER = [
    "RefID",
    "PID",
    "LocationName",
    "Pillar",
    "JobDescription",
    "Slug",
    "PublicURL",
    "InternalURL",
    "ComposeService",
    "WorkerPort",
    "WorkerPath",
    "DocPack",
    "SolutionPack",
    "JobDescriptionPage",
    "JobDescriptionAPI",
    "Seats",
    "SeatsAPI",
    "PowerUpsAPI",
    "PowerRatingAPI",
    "PowerUpsAvailable",
    "LeadAIs",
    "LeadAIDs",
    "Primes",
    "AIProfiles",
    "UnresolvableAIs",
]

AI_HEADER = [
    "AIRefID",
    "AIName",
    "AID",
    "Role",
    "LocationName",
    "PID",
    "Tier",
    "SpecializedModel",
    "SkillDomain",
    "ProfileID",
    "ProfilePath",
    "ProfileExists",
    "AgentAlpha",
    "AgentBeta",
    "LocationPublicURL",
    "LocationDocPack",
]


def _render(header: list[str], rows: list[list[str]]) -> str:
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(header)
    writer.writerows(rows)
    return buffer.getvalue()


def _build() -> tuple[list[list[str]], list[list[str]], dict]:
    locations = xr.build()

    location_rows: list[list[str]] = []
    ai_rows: list[list[str]] = []

    for row in locations:
        location_rows.append(
            [
                f"XREF-{row.pid or row.slug.upper()}",
                row.pid,
                row.location,
                row.pillar,
                row.job_description,
                row.slug,
                row.public_url,
                row.internal_url,
                row.compose_service,
                str(row.worker_port) if row.worker_port else "",
                row.worker_path,
                row.doc_pack,
                row.solution_pack,
                row.job_description_page,
                row.job_description_api,
                ";".join(row.seats),
                row.seats_api,
                row.power_ups_api,
                row.power_rating_api,
                ";".join(row.power_ups_available),
                ";".join(a.name for a in row.lead_ais),
                ";".join(a.aid for a in row.lead_ais if a.aid),
                ";".join(a.name for a in row.primes),
                ";".join(a.profile_path for a in row.ais if a.profile_path),
                ";".join(row.unresolvable_ais),
            ]
        )
        for ai in row.ais:
            ai_rows.append(
                [
                    f"AIREF-{row.pid or row.slug.upper()}-{ai.role.upper()}-"
                    f"{ai.profile_id or ai.name.upper().replace(' ', '-')}",
                    ai.name,
                    ai.aid,
                    ai.role,
                    row.location,
                    row.pid,
                    ai.tier,
                    ai.specialized_model,
                    ai.skill_domain,
                    ai.profile_id,
                    ai.profile_path,
                    "TRUE" if ai.profile_exists else "FALSE",
                    ai.agent_alpha,
                    ai.agent_beta,
                    row.public_url,
                    row.doc_pack,
                ]
            )

    ai_rows.sort(key=lambda r: (r[1], r[4], r[3]))

    report = {
        "power_up_catalogue": xr.power_up_catalogue(),
        "summary": xr.summary(),
        "locations": [dict(zip(LOCATION_HEADER, r, strict=True)) for r in location_rows],
        "ais": [dict(zip(AI_HEADER, r, strict=True)) for r in ai_rows],
    }
    return location_rows, ai_rows, report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="fail when a register is stale, a Location lacks documentation, or an "
        "AI has no loadable persona profile",
    )
    args = parser.parse_args()

    try:
        location_rows, ai_rows, report = _build()
    except xr.CannotBuildCrossReference as exc:
        print(f"Cross-reference register: UNKNOWN — {exc}")
        return 2

    location_csv = _render(LOCATION_HEADER, location_rows)
    ai_csv = _render(AI_HEADER, ai_rows)
    summary = report["summary"]

    if args.check:
        failures: list[str] = []
        for path, rendered in ((LOCATION_CSV, location_csv), (AI_CSV, ai_csv)):
            if not path.is_file():
                failures.append(f"{path.relative_to(REPO)} does not exist")
            elif path.read_text(encoding="utf-8") != rendered:
                failures.append(
                    f"{path.relative_to(REPO)} is stale — run "
                    "`python3 scripts/build_cmdb_crossref.py`"
                )
        if not JSON_PATH.is_file():
            failures.append(f"{JSON_PATH.relative_to(REPO)} does not exist")
        elif json.loads(JSON_PATH.read_text(encoding="utf-8")) != report:
            failures.append(
                f"{JSON_PATH.relative_to(REPO)} is stale — run "
                "`python3 scripts/build_cmdb_crossref.py`"
            )

        for row in report["locations"]:
            if not row["DocPack"]:
                failures.append(
                    f"{row['LocationName']} has no doc pack at "
                    f"docs/services/{row['Slug']}/README.md"
                )
            if not row["SolutionPack"]:
                failures.append(
                    f"{row['LocationName']} has no solution pack at "
                    f"docs/solution-packs/{row['Slug']}.md"
                )
        for name in summary["ais_without_a_loadable_persona"]:
            failures.append(
                f"{name} has no loadable persona profile — it will answer in another "
                "AI's voice or in none, which is the defect that made The Spark "
                "answer as The Observatory"
            )

        if failures:
            print("CMDB cross-reference check FAILED:")
            for failure in failures:
                print(f"  - {failure}")
            return 1

        print(
            f"CMDB cross-reference OK — {summary['locations']} Locations, all with a "
            f"doc pack and a solution pack; {summary['ai_references']} AI role "
            f"references across {summary['distinct_ais']} distinct AIs, all with a "
            f"loadable persona; {summary['with_public_url']} Locations publicly "
            f"routed, {summary['with_internal_url']} internally addressable."
        )
        return 0

    LOCATION_CSV.parent.mkdir(parents=True, exist_ok=True)
    JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    LOCATION_CSV.write_text(location_csv, encoding="utf-8")
    AI_CSV.write_text(ai_csv, encoding="utf-8")
    JSON_PATH.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {LOCATION_CSV.relative_to(REPO)} ({len(location_rows)} Locations)")
    print(f"Wrote {AI_CSV.relative_to(REPO)} ({len(ai_rows)} AI role references)")
    print(f"Wrote {JSON_PATH.relative_to(REPO)}")
    print(
        f"  public URLs: {summary['with_public_url']}/{summary['locations']}; "
        f"doc packs: {summary['with_doc_pack']}/{summary['locations']}; "
        f"solution packs: {summary['with_solution_pack']}/{summary['locations']}; "
        f"AIs without a loadable persona: "
        f"{len(summary['ais_without_a_loadable_persona'])}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
