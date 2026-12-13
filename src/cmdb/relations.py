"""Each AI's relationships, and its standing — measured, cohort-relative, sourced.

The owner's ask: "within the CMDB show the AI relationship Services so I'll
give ... say on Dorris's profile that the mad hatter might be lower reputation
then some of the others as such. It at least gives us a good view of it and
helps with there personally development."

Why this is "standing" and not "reputation"
-------------------------------------------
A single reputation number would be wrong here in a specific, predictable way,
and The Mad Hatter is the clearest case of it. `CLAUDE.md` is explicit that The
Chaos Party's split exists because "a chaos agent seeks variance and an
acceptance agent requires none". The Mad Hatter runs adversarial testing —
fault injection, chaos, boundary abuse. Any score built from stability,
predictability or green-build signals would rank it last for doing exactly the
job it was created for, and the estate would then "develop" it towards being
worse at that job.

So three rules, each of which the code enforces rather than merely states:

1. **No single number.** Standing is a list of named components, each with its
   own state and its own source. A reader can see which component is low and
   decide whether that matters for this AI.
2. **Cohort-relative.** A component is compared only within a cohort — same
   orchestration tier, same function class — because comparing a Tier-2 Prime
   overseeing five Locations with a Tier-3 Lead AI staffing one measures the
   org chart, not the AI.
3. **Evidence only.** Every component is read from a register. There is no
   place to type an opinion in, deliberately: "lower reputation" has to be
   something the estate can show, or it does not belong in a CMDB.

What it is for
--------------
Development, which is the owner's own framing. A component that is `no` with a
named source is a next action: "no benchmark record" points at
`src/models/benchmark.py`; "its Location has no monitoring target" points at
`monitoring/prometheus.yml`. A number would point at nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
BACKLOG = REPO / "docs" / "governance" / "ACTION-BACKLOG.md"

#: Function classes, used as the second half of a cohort. Derived from what the
#: AI's Location does rather than from the AI's name, so a persona cannot be
#: mis-cohorted by a rename. "adversarial" is its own class for the reason the
#: module docstring gives.
_FUNCTION_CLASS = {
    "The Chaos Party": "adversarial",
    "The Ice Box": "adversarial",
    "Cryptex": "adversarial",
    "The Warp Tunnel": "adversarial",
}


class CannotAssessStanding(RuntimeError):
    """A register could not be read, so no standing was assessed."""


@dataclass
class Relationship:
    """One edge from an AI to something else, and why it exists."""

    kind: str
    target: str
    source: str
    detail: str = ""


@dataclass
class Component:
    """One named, sourced component of standing."""

    name: str
    state: str  # "yes" | "no" | "unknown"
    source: str
    detail: str = ""
    #: What a reader should do about a `no`. Empty where a `no` is acceptable.
    next_action: str = ""


@dataclass
class Standing:
    """One AI's relationships and standing components, with its cohort."""

    ai: str
    tier: str
    cohort: str
    locations: List[str] = field(default_factory=list)
    roles: List[str] = field(default_factory=list)
    relationships: List[Relationship] = field(default_factory=list)
    components: List[Component] = field(default_factory=list)

    @property
    def met(self) -> int:
        return sum(1 for c in self.components if c.state == "yes")

    @property
    def assessable(self) -> int:
        """Components that could be evaluated at all.

        The denominator excludes `unknown`, because dividing by a component
        nobody measured reports a blind register as a low score.
        """
        return sum(1 for c in self.components if c.state in {"yes", "no"})

    @property
    def shortfalls(self) -> List[Component]:
        return [c for c in self.components if c.state == "no"]

    @property
    def next_actions(self) -> List[str]:
        return [c.next_action for c in self.shortfalls if c.next_action]

    def to_dict(self) -> Dict[str, object]:
        return {
            "ai": self.ai,
            "tier": self.tier,
            "cohort": self.cohort,
            "locations": self.locations,
            "roles": self.roles,
            "met": self.met,
            "assessable": self.assessable,
            "relationships": [
                {"kind": r.kind, "target": r.target, "source": r.source, "detail": r.detail}
                for r in self.relationships
            ],
            "components": [
                {
                    "name": c.name,
                    "state": c.state,
                    "source": c.source,
                    "detail": c.detail,
                    "next_action": c.next_action,
                }
                for c in self.components
            ],
            "next_actions": self.next_actions,
        }


def _backlog_counts() -> Dict[str, int]:
    """Open backlog items routed to each Location, read from the generated table.

    Returns an empty mapping when the backlog is absent, and callers report the
    component `unknown` rather than zero — "no items" and "nobody counted" are
    opposite findings.
    """
    if not BACKLOG.is_file():
        return {}
    counts: Dict[str, int] = {}
    for line in BACKLOG.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 2:
            continue
        location = cells[1]
        if location and location not in {"Location", "---", "_unrouted_"}:
            counts[location] = counts.get(location, 0) + 1
    return counts


def _benchmarked() -> set[str]:
    """AIs whose own specialized model has at least one benchmark record.

    Benchmarks are recorded against a **model**, not an AI:
    `BenchmarkRegistry.history(model_name, ...)` keys on `model_name` and
    `BenchmarkResult` has no AI field at all. So this answers the only question
    the data can answer — whether this AI's model has been benchmarked — and
    only for an AI that has earned a named variant of its own (The Dr. →
    `T2ance-CODE`, George Porter → `Tranc3-Crypto`). An AI still on a bare base
    tier shares that tier with dozens of others, so a `Tranc3` benchmark says
    nothing about any one of them and reporting it as theirs would be the kind
    of borrowed evidence this register exists to avoid; those stay `unknown`
    via `_benchmarkable()` below.

    The first version probed four method names — `list_results`,
    `all_results`, `list_all`, `results` — none of which `BenchmarkRegistry`
    has, and read `r.ai_name`, which `BenchmarkResult` does not have either. It
    therefore returned the empty set unconditionally, so recording a benchmark
    could never move any AI's standing and every `benchmark_record` component
    read `unknown` for ever. An empty result that cannot be distinguished from
    "nothing recorded" is exactly the failure this module warns about.
    """
    try:
        from src.models.benchmark import get_benchmark_registry
        from src.models.matrix import MODEL_VARIANTS
    except Exception as exc:  # pragma: no cover - import-time failure
        raise CannotAssessStanding(f"cannot read the benchmark registry: {exc}") from exc

    try:
        registry = get_benchmark_registry()
        return {
            ai_name
            for ai_name, variant in MODEL_VARIANTS.items()
            if registry.history(variant.specialized_name, limit=1)
        }
    except Exception as exc:
        raise CannotAssessStanding(f"cannot read the benchmark registry: {exc}") from exc


def _benchmarkable() -> set[str]:
    """AIs for which a benchmark record could exist at all.

    An AI on a bare base tier has no model of its own to benchmark, so
    "no record" is not a finding about that AI. Separating the two keeps
    `unknown` apart from `no`, which every register here does.
    """
    try:
        from src.models.matrix import MODEL_VARIANTS
    except Exception as exc:  # pragma: no cover - import-time failure
        raise CannotAssessStanding(f"cannot read the models matrix: {exc}") from exc
    return set(MODEL_VARIANTS)


def build() -> List[Standing]:
    """Every distinct AI, with its relationships and its standing components."""
    from src.cmdb import crossref as xr
    from src.cmdb import network as net
    from src.cmdb import readiness as rd

    try:
        rows = xr.build()
    except xr.CannotBuildCrossReference as exc:
        raise CannotAssessStanding(str(exc)) from exc
    try:
        assessments = {a.subject: a for a in rd.assess() if a.kind == "location"}
    except rd.CannotAssessReadiness as exc:
        raise CannotAssessStanding(str(exc)) from exc

    try:
        monitored = set(net.monitoring_targets())
        monitoring_known = True
    except net.CannotReadMonitoring:
        monitored, monitoring_known = set(), False

    backlog = _backlog_counts()
    benchmarked = _benchmarked()
    benchmarkable = _benchmarkable()

    # Index the join from the AI's side.
    by_ai: Dict[str, List[tuple[xr.LocationReference, xr.AIReference]]] = {}
    profile_users: Dict[str, List[str]] = {}
    for row in rows:
        for ai in row.ais:
            by_ai.setdefault(ai.name, []).append((row, ai))
            if ai.profile_id:
                profile_users.setdefault(ai.profile_id, []).append(ai.name)

    out: List[Standing] = []
    for name, held in sorted(by_ai.items()):
        tiers = {ai.tier for _, ai in held if ai.tier}
        tier = sorted(tiers)[0] if tiers else ""
        locations = sorted({row.location for row, _ in held})
        roles = sorted({f"{ai.role}@{row.location}" for row, ai in held})

        function_classes = {_FUNCTION_CLASS.get(loc, "general") for loc in locations}
        function = "adversarial" if "adversarial" in function_classes else "general"
        cohort = f"{tier or 'untiered'}/{function}"

        relationships: List[Relationship] = []
        for row, ai in held:
            relationships.append(
                Relationship(
                    kind="serves" if ai.role == "lead_ai" else "oversees",
                    target=row.location,
                    source="src/entities/platform.py",
                    detail=row.job_description,
                )
            )
            for other in row.ais:
                if other.name == name:
                    continue
                if ai.role == "lead_ai" and other.role == "lead_ai":
                    relationships.append(
                        Relationship(
                            kind="co_leads_with",
                            target=other.name,
                            source="src/entities/platform.py lead_ais",
                            detail=row.location,
                        )
                    )
                elif ai.role == "lead_ai" and other.role == "prime":
                    relationships.append(
                        Relationship(
                            kind="reports_to",
                            target=other.name,
                            source="src/entities/platform.py primes",
                            detail=row.location,
                        )
                    )
            if ai.agent_alpha:
                relationships.append(
                    Relationship(
                        kind="staffs",
                        target=f"{ai.agent_alpha} / {ai.agent_beta}",
                        source="src/entities/platform.py agent_teams",
                        detail=row.location,
                    )
                )
            if ai.profile_id:
                for sharer in sorted(set(profile_users.get(ai.profile_id, []))):
                    if sharer != name:
                        relationships.append(
                            Relationship(
                                kind="shares_persona_file_with",
                                target=sharer,
                                source=ai.profile_path,
                                detail=(
                                    "a shared profile means both answer in one voice — "
                                    "deliberate for the Porter family, a defect anywhere "
                                    "it was not chosen"
                                ),
                            )
                        )

        # Deduplicate: a Prime over five Locations reports five 'oversees'
        # edges and that is correct, but 'co_leads_with' can repeat.
        seen: set[tuple[str, str, str]] = set()
        deduped: List[Relationship] = []
        for rel in relationships:
            key = (rel.kind, rel.target, rel.detail)
            if key not in seen:
                seen.add(key)
                deduped.append(rel)

        any_ai = held[0][1]
        host_colours = [assessments[loc].colour for loc in locations if loc in assessments]
        ready_locations = sum(1 for c in host_colours if c == rd.GOLD_GREEN)

        components = [
            Component(
                name="persona_file_exists",
                state="yes" if all(ai.profile_exists for _, ai in held) else "no",
                source="src/personality/profiles/",
                detail=any_ai.profile_path,
                next_action=(
                    "create the profile JSON — without it this AI answers in another's "
                    "voice or in none"
                ),
            ),
            Component(
                name="orchestration_tier_resolved",
                state="yes" if tier else "no",
                source="src/entities/platform.py get_orchestration_tier()",
                detail=tier,
                next_action="add the AI to the Models Matrix tier table",
            ),
            Component(
                name="specialized_model_variant",
                state="yes" if any(ai.specialized_model for _, ai in held) else "no",
                source="src/models/matrix.py",
                detail=next((ai.specialized_model for _, ai in held if ai.specialized_model), ""),
                # Deliberately no next_action: most AIs run the base tier and
                # should. A variant is earned through the governed advancement
                # pipeline, not awarded to raise a count.
            ),
            Component(
                name="benchmark_record",
                # Three states, and the third is load-bearing. `unknown` is for
                # an AI running a bare base tier: benchmarks key on a model
                # name, dozens of AIs share `Tranc3`, and a record against the
                # shared tier is not evidence about any one of them. `no` is
                # reserved for an AI that has its own named variant and no
                # record for it — the only case where "not benchmarked" is a
                # statement about that AI. The earlier version keyed the whole
                # distinction on whether the registry read non-empty, which it
                # never did, so every AI read `unknown` whatever was recorded.
                state=(
                    "yes"
                    if name in benchmarked
                    else ("no" if name in benchmarkable else "unknown")
                ),
                source="src/models/benchmark.py",
                detail=(
                    "has at least one recorded benchmark"
                    if name in benchmarked
                    else (
                        "no recorded benchmark for its specialized model"
                        if name in benchmarkable
                        else "runs a shared base tier, so no benchmark is its own"
                    )
                ),
                next_action=(
                    "run a benchmark so advancement has a prior score to measure against"
                    if name in benchmarkable and name not in benchmarked
                    else ""
                ),
            ),
            Component(
                name="staffs_an_agent_pair",
                state=(
                    "yes"
                    if any(ai.agent_alpha and ai.agent_beta for _, ai in held)
                    else ("yes" if all(ai.role == "prime" for _, ai in held) else "no")
                ),
                source="src/entities/platform.py agent_teams",
                detail=next(
                    (f"{ai.agent_alpha}/{ai.agent_beta}" for _, ai in held if ai.agent_alpha),
                    "not required of a Prime",
                ),
                next_action="give the Lead AI its Agent Alpha/Beta pair",
            ),
            Component(
                name="at_least_one_ready_location",
                state="yes" if ready_locations else "no",
                source="src/cmdb/readiness.py",
                detail=f"{ready_locations} of {len(locations)} ready: {', '.join(host_colours)}",
                next_action=(
                    "the shortfall is the Location's, not the AI's — see its readiness row"
                ),
            ),
            Component(
                name="location_is_monitored",
                state=(
                    "unknown"
                    if not monitoring_known
                    else (
                        "yes"
                        if any((row.compose_service or "") in monitored for row, _ in held)
                        else "no"
                    )
                ),
                source="monitoring/prometheus.yml",
                detail=", ".join(
                    sorted({row.compose_service for row, _ in held if row.compose_service})
                ),
                next_action="add a Prometheus target so the AI's service can be seen at all",
            ),
            Component(
                name="location_documented",
                state="yes" if all(row.doc_pack and row.solution_pack for row, _ in held) else "no",
                source="docs/services/, docs/solution-packs/",
                next_action="write the Location's doc pack and solution pack",
            ),
            Component(
                # Named for what "yes" means. Called `open_items_routed_here`
                # at first, where yes meant none — a component whose name is
                # the opposite of its passing state is read backwards by
                # everyone including its author.
                name="no_open_items_routed_here",
                state=(
                    "unknown"
                    if not backlog
                    else ("no" if any(backlog.get(loc, 0) for loc in locations) else "yes")
                ),
                source="docs/governance/ACTION-BACKLOG.md",
                detail=(
                    ", ".join(f"{loc}: {backlog.get(loc, 0)}" for loc in locations)
                    if backlog
                    else "the backlog could not be read"
                ),
                next_action="work the Location's routed backlog items down",
            ),
        ]

        out.append(
            Standing(
                ai=name,
                tier=tier,
                cohort=cohort,
                locations=locations,
                roles=roles,
                relationships=deduped,
                components=components,
            )
        )
    return out


def cohorts(standings: Optional[List[Standing]] = None) -> Dict[str, Dict[str, object]]:
    """Per-cohort medians, so "lower than some of the others" has a referent.

    A component count is only meaningful against the cohort's own. Reporting
    "The Mad Hatter: 5 of 8" says nothing; reporting it beside "adversarial
    Tranc3 cohort median: 5 of 8" says it is typical, and beside a median of 7
    says it is not.
    """
    rows = build() if standings is None else standings
    grouped: Dict[str, List[Standing]] = {}
    for row in rows:
        grouped.setdefault(row.cohort, []).append(row)
    out: Dict[str, Dict[str, object]] = {}
    for cohort, group in sorted(grouped.items()):
        met = sorted(s.met for s in group)
        middle = met[len(met) // 2] if met else 0
        out[cohort] = {
            "members": len(group),
            "median_components_met": middle,
            "lowest": min(met) if met else 0,
            "highest": max(met) if met else 0,
            "names": sorted(s.ai for s in group),
        }
    return out


def summary(standings: Optional[List[Standing]] = None) -> Dict[str, object]:
    """Counts over the standings. Takes pre-computed ones so a caller that
    needs both pays for the join once."""
    rows = build() if standings is None else standings
    by_cohort = cohorts(rows)
    shortfall_counts: Dict[str, int] = {}
    for row in rows:
        for component in row.shortfalls:
            shortfall_counts[component.name] = shortfall_counts.get(component.name, 0) + 1
    return {
        "ais": len(rows),
        "relationships": sum(len(r.relationships) for r in rows),
        "cohorts": by_cohort,
        "commonest_shortfalls": dict(
            sorted(shortfall_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ),
        "ais_with_every_component_met": sorted(
            r.ai for r in rows if r.met == r.assessable and r.assessable
        ),
    }
