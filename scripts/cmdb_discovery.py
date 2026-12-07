#!/usr/bin/env python3
"""Run CMDB discovery, and report what is new since the last run.

Writes ``docs/architecture/cmdb/discovery.json`` — the detections, their
dispositions, and what closed since the previous scan.

Three modes, deliberately separate:

``--check``   read-only. Fails when the committed report is stale, or when an
              ignore entry no longer matches anything (a stale decision in an
              ignore file silently widens itself the next time that id comes
              back around). It does **not** fail on a new detection: discovery
              finding something is discovery working, and a gate that goes red
              every time it works gets turned off.

``--record``  advances ``config/estate/discovery_state.json``, so the next run
              can tell new from standing. Only this mode writes the state. A
              check that advances its own baseline can never fail twice.

default       writes the report, leaves the state alone.

Usage::

    python3 scripts/cmdb_discovery.py            # write the report
    python3 scripts/cmdb_discovery.py --record   # ...and advance the baseline
    python3 scripts/cmdb_discovery.py --check    # fail if stale
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.cmdb import discovery as disc  # noqa: E402

REPORT = REPO / "docs" / "architecture" / "cmdb" / "discovery.json"

#: The fields that describe a finding rather than its age. `--check` compares
#: these; `disposition`, `first_seen` and `last_seen` are excluded because they
#: are supposed to change as time passes.
_STABLE = ("detection_id", "kind", "identity", "found_in", "proposed_ci", "why_it_matters")


def _findings(detections) -> list[dict]:
    return [
        {key: row.get(key) for key in _STABLE}
        for row in sorted(detections or [], key=lambda r: r.get("detection_id", ""))
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the report is stale")
    parser.add_argument(
        "--record",
        action="store_true",
        help="advance the discovery state so the next run can tell new from standing",
    )
    args = parser.parse_args()

    try:
        report = disc.reconcile(write=args.record and not args.check)
    except disc.CannotDiscover as exc:
        print(f"CMDB discovery: UNKNOWN — {exc}")
        return 2

    summary = report["summary"]

    if args.check:
        failures: list[str] = []
        if not REPORT.is_file():
            failures.append(f"{REPORT.relative_to(REPO)} does not exist")
        else:
            committed = json.loads(REPORT.read_text(encoding="utf-8"))
            # Compare the FINDINGS, not their age. last_run moves with the
            # calendar and `disposition`/`last_seen` move with the baseline:
            # --record advances the state, so the very next scan reclassifies
            # yesterday's "new" as "standing" and a whole-document comparison
            # would report a correct report as stale. What must not drift is
            # what was found and where.
            if _findings(committed.get("detections")) != _findings(report["detections"]):
                failures.append(
                    f"{REPORT.relative_to(REPO)} is stale — run `python3 scripts/cmdb_discovery.py`"
                )
        for stale in summary["stale_ignores"]:
            failures.append(
                f"{stale} is ignored in config/estate/discovery_ignore.yaml but matches "
                "no detection — remove the entry, or it will silently suppress that id "
                "when it returns"
            )
        if failures:
            print("CMDB discovery check FAILED:")
            for failure in failures:
                print(f"  - {failure}")
            return 1
        print(
            f"CMDB discovery OK — {summary['total']} detections "
            f"({summary['new']} new, {summary['standing']} standing, "
            f"{summary['ignored']} ignored with a written reason), "
            f"{summary['closed_since_last_run']} closed since the last recorded run."
        )
        return 0

    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"Wrote {REPORT.relative_to(REPO)}")
    print(f"  {summary['total']} detections: {summary['by_kind']}")
    print(
        f"  new {summary['new']}, standing {summary['standing']}, "
        f"ignored {summary['ignored']}, closed {summary['closed_since_last_run']}"
    )
    if args.record:
        print(f"  recorded the baseline in {disc.STATE.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
