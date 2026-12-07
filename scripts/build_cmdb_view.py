#!/usr/bin/env python3
"""Render the CMDB view: one page over every register, with the colour flags.

What it writes
--------------
``docs/architecture/cmdb/index.html`` — a single self-contained page, no
network requests, with seven views: Locations, AIs, Network & ports, Network
topology, Discovery, Roles & permissions, Relationships & standing.

``docs/architecture/cmdb/readiness.json``, ``relations.json``, ``rbac.json`` —
the measurements behind it, for anything that would rather read JSON.

The colour contract
-------------------
The owner asked for two colours and the two clauses contradict each other:
"flag AI's and Locations that are fully filled in within the CMDB as red, and
if it's all Completed and ready to go live Make it have an gold border with
green inside." The reading used, stated on the page itself so it can be
overruled:

* **red** — the CMDB record is not fully filled in.
* **gold border, green fill** — fully filled in AND ready to go live.
* **amber** — fully filled in, not yet ready.

The third colour exists because it is the commonest state and the two-colour
scheme has nowhere to put it. Green would claim readiness that is not there;
red would claim an incomplete record that is complete. See
`src/cmdb/readiness.py`.

Why a static page
-----------------
Because `CLAUDE.md`'s standing policy is zero-cost and self-hosted-by-default,
and because this has to be readable when nothing is running — which, in the
cloud-only phase, is most of the time. A dashboard that needs a live service to
show the estate cannot show the estate's main problem.

Usage::

    python3 scripts/build_cmdb_view.py           # render
    python3 scripts/build_cmdb_view.py --check   # fail if stale
"""

from __future__ import annotations

import argparse
import html
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.cmdb import crossref as xr  # noqa: E402
from src.cmdb import discovery as disc  # noqa: E402
from src.cmdb import network as net  # noqa: E402
from src.cmdb import rbac  # noqa: E402
from src.cmdb import readiness as rd  # noqa: E402
from src.cmdb import relations as rel  # noqa: E402

OUT_DIR = REPO / "docs" / "architecture" / "cmdb"
PAGE = OUT_DIR / "index.html"
READINESS_JSON = OUT_DIR / "readiness.json"
RELATIONS_JSON = OUT_DIR / "relations.json"
RBAC_JSON = OUT_DIR / "rbac.json"

_COLOUR_LABEL = {
    rd.RED: "Incomplete record",
    rd.AMBER: "Complete record, not ready",
    rd.GOLD_GREEN: "Complete and ready to go live",
}


def _e(value: object) -> str:
    return html.escape(str(value if value is not None else ""))


def _tile(assessment: dict) -> str:
    missing = assessment["missing"]
    blocked = assessment["not_ready_because"]
    detail = ""
    if missing:
        detail = "Missing: " + ", ".join(missing)
    elif blocked:
        detail = "Not ready: " + ", ".join(blocked)
    else:
        detail = "Every property met"
    unknowns = (
        f"<div class='unk'>unevaluated: {_e(', '.join(assessment['unknowns']))}</div>"
        if assessment["unknowns"]
        else ""
    )
    return (
        f"<div class='tile {_e(assessment['colour'])}'>"
        f"<div class='name'>{_e(assessment['subject'])}</div>"
        f"<div class='detail'>{_e(detail)}</div>{unknowns}</div>"
    )


def _topology_svg(interfaces: list[net.NetworkInterface]) -> str:
    """A layered network topology: entrypoint, host rule, service, port.

    Derived, never drawn: every node and edge comes from a Traefik label or a
    published port in compose. A Location with no route has no edge, which is
    the point — `scripts/build_topology_3d.py` makes the same argument about
    its own map, that "the map's value is in what it shows as missing".
    """
    routed = sorted(
        (i for i in interfaces if i.traefik_host or i.traefik_prefix),
        key=lambda i: (i.traefik_host, i.traefik_prefix, i.service),
    )
    hosts: dict[str, list[net.NetworkInterface]] = {}
    for interface in routed:
        hosts.setdefault(interface.traefik_host or net.APEX_HOST, []).append(interface)

    row_height = 22
    pad = 16
    total_rows = sum(len(v) for v in hosts.values()) + len(hosts)
    height = pad * 2 + total_rows * row_height + 40
    width = 1000
    parts = [
        f"<svg viewBox='0 0 {width} {height}' role='img' "
        "aria-label='Network topology derived from Traefik labels and published ports' "
        "xmlns='http://www.w3.org/2000/svg'>",
        "<style>"
        ".n{font:12px ui-monospace,SFMono-Regular,Menlo,monospace}"
        ".h{font:600 13px ui-sans-serif,system-ui}"
        ".e{stroke:var(--line);stroke-width:1}"
        ".box{fill:var(--chip);stroke:var(--line)}"
        "</style>",
        f"<text class='h' x='{pad}' y='{pad + 12}' fill='var(--fg)'>websecure (TLS, letsencrypt)"
        "</text>",
    ]
    y = pad + 34
    entry_y = pad + 8
    for host, members in sorted(hosts.items()):
        parts.append(
            f"<rect class='box' x='{pad}' y='{y - 12}' width='300' height='18' rx='4'/>"
            f"<text class='n' x='{pad + 6}' y='{y + 1}' fill='var(--fg)'>{_e(host)}</text>"
        )
        parts.append(f"<path class='e' d='M {pad + 60} {entry_y + 6} V {y - 12}' fill='none'/>")
        y += row_height
        for interface in members:
            port = interface.authoritative_port or "?"
            label = f"{interface.traefik_prefix or '/'}  →  {interface.service}:{port}"
            location = f"   [{interface.location}]" if interface.location else "   [unowned]"
            parts.append(
                f"<path class='e' d='M {pad + 24} {y - 24} V {y - 4} H {pad + 46}' fill='none'/>"
                f"<text class='n' x='{pad + 52}' y='{y}' fill='var(--fg)'>{_e(label)}"
                f"<tspan fill='var(--muted)'>{_e(location)}</tspan></text>"
            )
            y += row_height
    parts.append("</svg>")
    return "".join(parts)


def _table(header: list[str], rows: list[list[str]], caption: str = "") -> str:
    head = "".join(f"<th>{_e(h)}</th>" for h in header)
    body = "".join(
        "<tr>" + "".join(f"<td>{_e(cell)}</td>" for cell in row) + "</tr>" for row in rows
    )
    cap = f"<caption>{_e(caption)}</caption>" if caption else ""
    return f"<table>{cap}<thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def build() -> tuple[str, dict, dict, dict]:
    interfaces = net.discover()
    network_summary = net.summary()
    assessments = [a.to_dict() for a in rd.assess()]
    readiness_report = {"summary": rd.summary(), "assessments": assessments}
    crossref_rows = xr.build()
    standings = rel.build()
    relations_report = {
        "summary": rel.summary(standings),
        "standings": [s.to_dict() for s in standings],
    }
    seats = rbac.audit()
    rbac_report = {"summary": rbac.summary(seats), "seats": seats}
    discovery_report = disc.reconcile()

    locations = [a for a in assessments if a["kind"] == "location"]
    ais = [a for a in assessments if a["kind"] == "ai"]
    counts = readiness_report["summary"]

    host_clashes = net.host_conflicts(interfaces)
    allocation = net.allocation_conflicts(interfaces)
    vendor = net.shared_vendor_defaults(interfaces)

    port_rows = [
        [
            i.location or "—",
            i.service or "—",
            str(i.authoritative_port or ""),
            i.port_source,
            ";".join(str(p) for p in i.host_published) or "—",
            i.traefik_host or "—",
            i.traefik_prefix or "—",
            (
                "TAKEN (host)"
                if i.authoritative_port in host_clashes
                else "TAKEN (allocation)"
                if i.authoritative_port in allocation
                else "shared vendor default"
                if i.authoritative_port in vendor
                else "free to this CI"
            ),
            ";".join(i.disagreements) or "—",
        ]
        for i in sorted(interfaces, key=lambda x: (x.authoritative_port or 0, x.ci_id))
        if i.authoritative_port
    ]

    xref_rows = [
        [
            r.location,
            r.pid,
            ";".join(r.seats) or "—",
            r.public_url or "—",
            r.internal_url or "—",
            ";".join(a.name for a in r.lead_ais),
            ";".join(a.name for a in r.primes) or "—",
            r.doc_pack.split("/")[-2] if r.doc_pack else "MISSING",
            "yes" if r.solution_pack else "MISSING",
            str(len(r.power_ups_available)),
        ]
        for r in crossref_rows
    ]

    detection_rows = [
        [
            d["disposition"],
            d["kind"],
            d["identity"],
            d["found_in"],
            d["first_seen"],
            d["why_it_matters"],
        ]
        for d in discovery_report["detections"]
        if d["disposition"] != "ignored"
    ]
    ignored_rows = [
        [d["kind"], d["identity"], d["ignore_reason"]]
        for d in discovery_report["detections"]
        if d["disposition"] == "ignored"
    ]

    seat_rows = [
        [
            s["location"],
            s["job_description"],
            s["designed_for"],
            s["live_holder"] or "(vacant)",
            s["mandate"],
            s["verdict"],
            s["broke_at"] or "—",
        ]
        for s in rbac_report["seats"]
    ]

    cohort_rows = [
        [
            cohort,
            str(data["members"]),
            str(data["median_components_met"]),
            str(data["lowest"]),
            str(data["highest"]),
        ]
        for cohort, data in rel.cohorts(standings).items()
    ]
    standing_rows = [
        [
            s.ai,
            s.tier,
            s.cohort,
            f"{s.met}/{s.assessable}",
            ";".join(c.name for c in s.shortfalls) or "—",
            str(len(s.relationships)),
        ]
        for s in sorted(standings, key=lambda x: (x.cohort, -x.met, x.ai))
    ]

    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    page = _render(
        generated=generated,
        counts=counts,
        locations=locations,
        ais=ais,
        port_rows=port_rows,
        network_summary=network_summary,
        topology=_topology_svg(interfaces),
        xref_rows=xref_rows,
        detection_rows=detection_rows,
        ignored_rows=ignored_rows,
        discovery_summary=discovery_report["summary"],
        seat_rows=seat_rows,
        rbac_summary=rbac_report["summary"],
        cohort_rows=cohort_rows,
        standing_rows=standing_rows,
        catalogue=xr.power_up_catalogue(),
    )
    return page, readiness_report, relations_report, rbac_report


def _render(**ctx) -> str:
    counts = ctx["counts"]
    loc = counts["locations"]
    ai = counts["ais"]
    ns = ctx["network_summary"]
    ds = ctx["discovery_summary"]
    rs = ctx["rbac_summary"]

    legend = "".join(
        f"<span class='key {k}'><i></i>{_e(v)}</span>" for k, v in _COLOUR_LABEL.items()
    )

    blockers = _table(
        ["Blocker", "Locations affected"],
        [[k, str(v)] for k, v in counts["blockers"].items()],
        "What stands between the estate and a gold border",
    )

    catalogue = _table(
        ["Power-up", "Tier", "Power rating", "Capabilities"],
        [
            [s["id"], s["tier"], str(s["power_rating"]), ", ".join(s["capabilities"])]
            for s in ctx["catalogue"]
        ],
        "Infinity Shards catalogue — what any entity may be granted",
    )

    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Trancendos CMDB</title>
<style>
:root {{
  --bg:#fbfbfa; --fg:#1b1b19; --muted:#6b6b64; --line:#d8d8d2; --chip:#f1f1ed;
  --red:#b3261e; --red-bg:#fdecea; --amber:#8a6100; --amber-bg:#fff6e0;
  --green:#0f6b3f; --green-bg:#e7f6ed; --gold:#b8860b;
}}
@media (prefers-color-scheme: dark) {{
  :root:not([data-theme="light"]) {{
    --bg:#121311; --fg:#ececea; --muted:#9a9a92; --line:#2e302c; --chip:#1c1e1b;
    --red:#ff8a80; --red-bg:#2a1512; --amber:#ffcc66; --amber-bg:#2a2112;
    --green:#7ee0a6; --green-bg:#11261a; --gold:#e3b341;
  }}
}}
:root[data-theme="dark"] {{
  --bg:#121311; --fg:#ececea; --muted:#9a9a92; --line:#2e302c; --chip:#1c1e1b;
  --red:#ff8a80; --red-bg:#2a1512; --amber:#ffcc66; --amber-bg:#2a2112;
  --green:#7ee0a6; --green-bg:#11261a; --gold:#e3b341;
}}
* {{ box-sizing:border-box }}
body {{ margin:0; background:var(--bg); color:var(--fg);
  font:15px/1.55 ui-sans-serif,system-ui,-apple-system,Segoe UI,Roboto,sans-serif; }}
.wrap {{ max-width:1180px; margin:0 auto; padding:24px 16px 64px }}
h1 {{ font-size:1.5rem; margin:0 0 4px }}
h2 {{ font-size:1.1rem; margin:32px 0 8px }}
p.sub {{ color:var(--muted); margin:0 0 20px }}
.cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(150px,1fr)); gap:10px; margin:16px 0 }}
.card {{ background:var(--chip); border:1px solid var(--line); border-radius:8px; padding:10px 12px }}
.card b {{ display:block; font-size:1.5rem; line-height:1.1 }}
.card span {{ color:var(--muted); font-size:.82rem }}
.legend {{ display:flex; flex-wrap:wrap; gap:14px; margin:12px 0 18px; font-size:.85rem }}
.key {{ display:inline-flex; align-items:center; gap:6px; color:var(--muted) }}
.key i {{ width:14px; height:14px; border-radius:3px; display:inline-block }}
.key.incomplete i {{ background:var(--red-bg); border:1px solid var(--red) }}
.key.complete-not-ready i {{ background:var(--amber-bg); border:1px solid var(--amber) }}
.key.complete-and-ready i {{ background:var(--green-bg); border:2px solid var(--gold) }}
.grid {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(230px,1fr)); gap:10px }}
.tile {{ border-radius:8px; padding:10px 12px; border:1px solid var(--line); min-height:74px }}
.tile .name {{ font-weight:600; font-size:.92rem }}
.tile .detail {{ color:var(--muted); font-size:.78rem; margin-top:4px }}
.tile .unk {{ font-size:.72rem; margin-top:4px; opacity:.8 }}
.tile.incomplete {{ background:var(--red-bg); border-color:var(--red) }}
.tile.complete-not-ready {{ background:var(--amber-bg); border-color:var(--amber) }}
.tile.complete-and-ready {{ background:var(--green-bg); border:2px solid var(--gold) }}
table {{ border-collapse:collapse; width:100%; font-size:.82rem; margin:10px 0 }}
caption {{ text-align:left; color:var(--muted); font-size:.82rem; padding:6px 0 }}
th,td {{ border:1px solid var(--line); padding:5px 7px; text-align:left; vertical-align:top }}
th {{ background:var(--chip); position:sticky; top:0 }}
td {{ word-break:break-word }}
.scroll {{ max-height:560px; overflow:auto; border:1px solid var(--line); border-radius:8px }}
nav {{ display:flex; flex-wrap:wrap; gap:6px; margin:18px 0 }}
nav a {{ background:var(--chip); border:1px solid var(--line); border-radius:999px;
  padding:4px 11px; font-size:.82rem; color:var(--fg); text-decoration:none }}
svg {{ width:100%; height:auto; background:var(--chip); border:1px solid var(--line); border-radius:8px }}
.note {{ background:var(--chip); border-left:3px solid var(--gold); padding:10px 14px;
  border-radius:0 6px 6px 0; font-size:.86rem; margin:14px 0 }}
code {{ font-size:.86em; background:var(--chip); padding:1px 4px; border-radius:3px }}
</style></head><body><div class="wrap">

<h1>Trancendos CMDB</h1>
<p class="sub">Generated {_e(ctx["generated"])} by <code>scripts/build_cmdb_view.py</code> from
compose, <code>api.py</code>, the entity register, the EA workbook and the persona profiles.
Nothing on this page is typed in; every value is read, and a value that could not be read says so.</p>

<nav>
<a href="#locations">Locations</a><a href="#ais">AIs</a><a href="#network">Network &amp; ports</a>
<a href="#topology">Topology</a><a href="#crossref">Cross-reference</a><a href="#discovery">Discovery</a>
<a href="#roles">Roles &amp; permissions</a><a href="#standing">Relationships &amp; standing</a>
</nav>

<div class="note"><b>The colour contract.</b> Red means the CMDB record is not fully filled in.
A gold border with green inside means fully filled in <em>and</em> ready to go live. Amber is the
third state the two-colour brief has nowhere to put: fully filled in, not yet ready. It exists
because it is the commonest state here — green would claim a readiness that is not there, and red
would claim an incomplete record that is complete. Both predicates are property-by-property in
<code>src/cmdb/readiness.py</code>; neither is a score.</div>

<div class="legend">{legend}</div>

<div class="cards">
<div class="card"><b>{loc["total"]}</b><span>Locations</span></div>
<div class="card"><b>{loc[rd.GOLD_GREEN]}</b><span>complete and ready</span></div>
<div class="card"><b>{loc[rd.AMBER]}</b><span>complete, not ready</span></div>
<div class="card"><b>{loc[rd.RED]}</b><span>incomplete record</span></div>
<div class="card"><b>{ai["total"]}</b><span>AI role records</span></div>
<div class="card"><b>{ai[rd.GOLD_GREEN]}</b><span>AIs complete and ready</span></div>
<div class="card"><b>{ns["ports_claimed"]}</b><span>ports claimed</span></div>
<div class="card"><b>{ns["host_conflicts"]}</b><span>host port conflicts</span></div>
<div class="card"><b>{ns["next_free_port"]}</b><span>next free port</span></div>
<div class="card"><b>{ds["total"]}</b><span>open detections</span></div>
</div>

<h2 id="locations">Locations</h2>
<div class="grid">{"".join(_tile(a) for a in ctx["locations"])}</div>
{blockers}

<h2 id="ais">AIs</h2>
<p class="sub">One tile per AI per role per Location: Norman Hawkins is The Observatory's Lead AI and
The Spark's Prime, and those are two records because the platform's own naming rules say they are
not interchangeable.</p>
<div class="grid">{"".join(_tile(a) for a in ctx["ais"])}</div>

<h2 id="network">Network &amp; ports</h2>
<p class="sub">Every claim on every port, which claim wins and why, and whether the number is
already taken. Host conflicts have a ceiling of zero: the host namespace is shared, so two
services publishing one port means the stack does not start. Allocation conflicts need a written
reason in <code>config/estate/port_allocations.yaml</code>. Shared vendor defaults are recorded and
never flagged — there is nothing to fix in "Grafana listens on 3000".</p>
<div class="scroll">{
        _table(
            [
                "Location",
                "Service",
                "Port",
                "Won by",
                "Host ports",
                "Host rule",
                "Prefix",
                "Taken?",
                "Claimants that disagree",
            ],
            ctx["port_rows"],
        )
    }</div>

<h2 id="topology">Network topology</h2>
<p class="sub">Derived from the Traefik labels and published ports in compose. A Location with no
route has no edge here, which is the useful part.</p>
{ctx["topology"]}

<h2 id="crossref">Cross-reference</h2>
<p class="sub">The join an AI can check a claim against: Location to Job Description seat, to web
page, to document, to the AIs that hold a role there, to the power-ups it may be granted.</p>
<div class="scroll">{
        _table(
            [
                "Location",
                "PID",
                "Job Description seats",
                "Public URL",
                "Internal URL",
                "Lead AIs",
                "Primes",
                "Doc pack",
                "Solution pack",
                "Power-ups",
            ],
            ctx["xref_rows"],
        )
    }</div>
{catalogue}

<h2 id="discovery">Discovery — new detections</h2>
<p class="sub">{ds["new"]} new, {ds["standing"]} standing, {ds["ignored"]} ignored with a written
reason, {ds["closed_since_last_run"]} closed since the last recorded run. This reads the estate's
declarations rather than probing a network, because in the cloud-only phase there is nothing to
probe — and a probe that finds nothing reports an empty estate, which looks like a clean result.</p>
<div class="scroll">{
        _table(
            ["Disposition", "Kind", "Identity", "Found in", "First seen", "Why it matters"],
            ctx["detection_rows"],
        )
    }</div>
{
        _table(
            ["Kind", "Identity", "Reason it is ignored"],
            ctx["ignored_rows"],
            "Ignored, with the written reason — an ignore with no reason is dropped by the loader",
        )
    }

<h2 id="roles">Roles &amp; permissions</h2>
<p class="sub">{rs["seats"]} seats: {rs["allow"]} complete chains, {rs["deny"]} denied,
{rs["indeterminate"]} indeterminate, {rs["reassigned_from_design"]} held by someone other than the
AI the seat was designed for, {rs["external_mandate"]} with an external mandate. The useful column
is the last one — <em>which link broke</em>. "Denied" is not an actionable sentence; "the seat
exists, the AI holds it, and the domain model has no entities in that module yet" is.</p>
<div class="scroll">{
        _table(
            [
                "Location",
                "Job Description",
                "Designed for",
                "Live holder",
                "Mandate",
                "Verdict",
                "Broke at",
            ],
            ctx["seat_rows"],
        )
    }</div>

<h2 id="standing">Relationships &amp; standing</h2>
<div class="note"><b>Standing, not reputation, and cohort-relative on purpose.</b> A single
reputation number would rank The Mad Hatter last for doing its job: it runs adversarial testing,
and any score built from stability or green-build signals punishes variance that is the point.
So standing is a list of named components, each with its own source, compared only within a cohort
of the same orchestration tier and the same function class. "Lower than some of the others" is only
a fact when the others are comparable.</div>
{_table(["Cohort", "Members", "Median components met", "Lowest", "Highest"], ctx["cohort_rows"])}
<div class="scroll">{
        _table(
            ["AI", "Tier", "Cohort", "Components met", "Shortfalls", "Relationships"],
            ctx["standing_rows"],
        )
    }</div>

</div></body></html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the page is stale")
    args = parser.parse_args()

    try:
        page, readiness_report, relations_report, rbac_report = build()
    except (
        net.CannotEnumerateNetwork,
        xr.CannotBuildCrossReference,
        rd.CannotAssessReadiness,
        rel.CannotAssessStanding,
        disc.CannotDiscover,
    ) as exc:
        print(f"CMDB view: UNKNOWN — {exc}")
        return 2

    sidecars = {
        READINESS_JSON: readiness_report,
        RELATIONS_JSON: relations_report,
        RBAC_JSON: rbac_report,
    }

    if args.check:
        failures: list[str] = []
        # The page carries a generation date, which moves with the calendar and
        # not with the estate. Comparing it would fail every midnight, so the
        # date line is excluded and everything else compared.
        if not PAGE.is_file():
            failures.append(f"{PAGE.relative_to(REPO)} does not exist")
        elif _without_date(PAGE.read_text(encoding="utf-8")) != _without_date(page):
            failures.append(
                f"{PAGE.relative_to(REPO)} is stale — run `python3 scripts/build_cmdb_view.py`"
            )
        for path, payload in sidecars.items():
            if not path.is_file():
                failures.append(f"{path.relative_to(REPO)} does not exist")
            elif json.loads(path.read_text(encoding="utf-8")) != payload:
                failures.append(
                    f"{path.relative_to(REPO)} is stale — run `python3 scripts/build_cmdb_view.py`"
                )
        if failures:
            print("CMDB view check FAILED:")
            for failure in failures:
                print(f"  - {failure}")
            return 1
        summary = readiness_report["summary"]["locations"]
        print(
            f"CMDB view OK — {summary['total']} Locations: "
            f"{summary[rd.GOLD_GREEN]} complete and ready, {summary[rd.AMBER]} complete but not "
            f"ready, {summary[rd.RED]} with an incomplete record."
        )
        return 0

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    PAGE.write_text(page, encoding="utf-8")
    for path, payload in sidecars.items():
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary = readiness_report["summary"]
    print(f"Wrote {PAGE.relative_to(REPO)}")
    for path in sidecars:
        print(f"Wrote {path.relative_to(REPO)}")
    print(f"  Locations: {summary['locations']}")
    print(f"  AIs:       {summary['ais']}")
    return 0


def _without_date(text: str) -> str:
    return "\n".join(
        line for line in text.splitlines() if not line.startswith('<p class="sub">Generated ')
    )


if __name__ == "__main__":
    sys.exit(main())
