"""Role-based validation inside the CMDB, so a permissions failure names its link.

The owner's ask: "Role based validation within the CMDB.... This will be help
diagnose permissions issues faster if we have a connection in."

What makes a permissions question slow to answer today
-----------------------------------------------------
"Can The Mad Hatter act at The Chaos Party on the chaos-party service?" has
five independent answers in five places, and no one of them is the answer:

1. ``src/entities/platform.py`` — is this AI one of the 47, and is this one of
   the 43 Locations?
2. ``all_seats()`` — does the Location have a seat with that Job Description,
   and who was it designed for? 57 seats across the 43, 5 of them with an
   **external** mandate.
3. ``src/roles/registry.py`` — who *currently* holds that seat. Seeded from
   ``lead_ai`` and mutable at runtime, so the seed and the live state diverge
   the moment an operator reassigns.
4. ``get_orchestration_tier()`` — Trance-One, T2ance or Tranc3. A Prime
   overseeing a Location is not the same grant as a Lead AI staffing it.
5. ``src/domain/model.py`` — the row-level security rules that decide which
   attributes a role may read or write, and whether the rule has a constraint
   at all. `AccessRule`'s own docstring is explicit that "a rule with no
   constraint grants access to every row".

A diagnosis has to walk all five in order, because the useful output is not
"denied" — it is **which link broke**. "The seat exists, the AI holds it, the
tier is right, and the domain model has no rule for that role" is an actionable
sentence. "Denied" is not.

So `diagnose()` returns the whole chain, each step with its verdict and its
source, and stops at the first `deny` while still reporting the steps it had
already passed. A step that could not be evaluated is `unknown`, never
`allow` — the asymmetry matters: an unevaluated deny delays work, an
unevaluated allow grants it.

What this is not
----------------
It is not an enforcement point. Nothing here gates a request; `src/auth/`
and the generated row-level security policies do that. This answers questions
*about* the grants, which is what a CMDB is for. Wiring it into the request
path would make a register into a dependency, and a register that can take the
platform down stops being consulted.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional

#: The three orchestration tiers, in order of capability: Trance-One
#: (Sovereign) over T2ance (Primes) over Tranc3 (Lead AI / base), per
#: get_orchestration_tier() and docs/governance/TRANCENDOS-MODELS-MATRIX.md.
#:
#: Used by step 4 as a *membership* test — does this AI's tier resolve to one
#: of the three — and not yet as a comparison. The docstring said it answered
#: "is this AI senior enough for this seat?", and step 4's comment cited the
#: Prime-in-a-Lead-AI-column defect as the thing it catches; neither was true,
#: because nothing compares the holder's rank against the seat's. Deciding what
#: the right answer even is needs the owner: CLAUDE.md records Norman Hawkins
#: holding The Observatory's Lead AI seat *and* The Spark's Prime seat as
#: correct, so "a Prime in a Lead AI seat" is sometimes the design and
#: sometimes the bug, and a guard cannot tell them apart without a rule the
#: estate has not written down. The claim is withdrawn rather than the check
#: being guessed at; see the open items in
#: docs/governance/CMDB-NETWORK-DISCOVERY-AND-READINESS.md.
_TIER_RANK = {"Trance-One": 1, "T2ance": 2, "Tranc3": 3}


class CannotValidateRoles(RuntimeError):
    """A source could not be read, so no validation was performed."""


@dataclass
class Step:
    """One link in the chain, and what it decided."""

    name: str
    verdict: str  # "allow" | "deny" | "unknown"
    source: str
    detail: str = ""


@dataclass
class Diagnosis:
    """The whole chain for one question, in the order it was walked."""

    ai: str
    location: str
    seat_id: str
    action: str
    steps: List[Step] = field(default_factory=list)

    @property
    def verdict(self) -> str:
        if any(s.verdict == "deny" for s in self.steps):
            return "deny"
        if any(s.verdict == "unknown" for s in self.steps):
            return "indeterminate"
        return "allow" if self.steps else "indeterminate"

    @property
    def broke_at(self) -> Optional[str]:
        """The first link that denied — the sentence worth reading."""
        for step in self.steps:
            if step.verdict == "deny":
                return step.name
        for step in self.steps:
            if step.verdict == "unknown":
                return step.name
        return None

    def to_dict(self) -> Dict[str, object]:
        return {
            "ai": self.ai,
            "location": self.location,
            "seat_id": self.seat_id,
            "action": self.action,
            "verdict": self.verdict,
            "broke_at": self.broke_at,
            "steps": [
                {"name": s.name, "verdict": s.verdict, "source": s.source, "detail": s.detail}
                for s in self.steps
            ],
        }


def _known_ais() -> Dict[str, List[str]]:
    """Every named AI, mapped to the Locations where it holds any role."""
    from src.entities.platform import PLATFORM_ENTITIES

    out: Dict[str, List[str]] = {}
    for name, entity in PLATFORM_ENTITIES.items():
        for ai in dict.fromkeys([entity.lead_ai, *(entity.lead_ais or [])]):
            out.setdefault(ai, []).append(name)
        for prime in entity.primes or []:
            out.setdefault(prime, []).append(name)
    return {k: sorted(set(v)) for k, v in out.items()}


def _live_holder(location: str, seat_id: str) -> tuple[Optional[str], str]:
    """Who currently holds the seat, and where that answer came from.

    The registry is SQLite-backed and may be unavailable — its own
    `resolve_personality_for_location` returns None rather than raising for
    exactly that reason. Here the distinction is kept: an unreachable registry
    yields ``("", "registry unavailable")`` so the caller reports `unknown`
    rather than reading a missing row as a vacancy.
    """
    try:
        from src.roles.registry import get_registry

        role = get_registry().get_role(location, seat_id)
    except Exception as exc:  # registry unavailable, not a vacancy
        return None, f"src/roles/registry.py unavailable: {exc.__class__.__name__}"
    if role is None:
        return "", "no such seat in the live registry"
    return (role.assigned_ai or ""), "src/roles/registry.py (live)"


#: Memoised, because `audit()` diagnoses all 57 seats and each diagnosis needs
#: the model. Rebuilding it per seat made a single audit take minutes — the
#: register became too slow to put in CI, which is the only place it runs.
_MODEL_CACHE: List[object] = []


def _domain_model():
    """The built domain model, or None when it cannot be built.

    None means unevaluated, not empty. The two are opposite conclusions and
    this module never reports the second when it means the first.
    """
    if _MODEL_CACHE:
        return _MODEL_CACHE[0] or None
    try:
        from src.domain.build import build_model

        model = build_model()
    except Exception:
        model = None
    _MODEL_CACHE.append(model)
    return model


def _access_rules_for(model, location: str) -> tuple[Dict[str, List[str]], bool]:
    """``(role -> members, this_module_is_modelled)`` for one Location.

    Two return values because the distinction decides the verdict. The domain
    model holds **5 entities across 3 of the 43 modules** (The Citadel, The Ice
    Box, The Town Hall) — `docs/architecture/conformance.json` is blunt about
    that coverage. A Location the model has not reached yet has no rules
    because nobody has written its entities, which is a roadmap fact; a
    modelled Location whose seat no rule names is a permissions defect. Reading
    both as "no rules" would file 40 roadmap items as 40 defects.

    Role names in the rules are generic slots — ``*``, ``Location seat``,
    ``The Citadel seat`` — rather than Job Description titles, so all three
    conventions are matched. Guessing only the title would have reported every
    existing rule as absent.
    """
    if model is None:
        return {}, False
    out: Dict[str, List[str]] = {}
    modelled = False
    for entity in getattr(model, "entities", []) or []:
        if getattr(entity, "module", None) != location:
            continue
        modelled = True
        for rule in getattr(entity, "access_rules", []) or []:
            out.setdefault(rule.role, []).extend(rule.members)
    return {k: sorted(set(v)) for k, v in out.items()}, modelled


def diagnose(
    ai: str,
    location: str,
    action: str = "read",
    seat_id: str = "primary",
) -> Diagnosis:
    """Walk every link between an AI and a seat, and report where it breaks."""
    try:
        from src.entities.platform import get_orchestration_tier, get_seats
    except Exception as exc:
        raise CannotValidateRoles(
            "src/entities/platform.py could not be imported, so no role can be "
            "validated and nothing may be reported as allowed."
        ) from exc

    result = Diagnosis(ai=ai, location=location, seat_id=seat_id, action=action)
    known = _known_ais()
    model = _domain_model()

    # 1. Is the AI one the platform names at all?
    result.steps.append(
        Step(
            name="ai_is_registered",
            verdict="allow" if ai in known else "deny",
            source="src/entities/platform.py",
            detail=(
                f"holds a role at {', '.join(known[ai])}"
                if ai in known
                else f"{ai!r} is not one of the {len(known)} named AIs"
            ),
        )
    )
    if result.verdict == "deny":
        return result

    # 2. Does the Location have the seat, and who was it designed for?
    try:
        seats = get_seats(location)
    except Exception as exc:
        result.steps.append(
            Step(
                name="location_has_seats",
                verdict="unknown",
                source="src/entities/platform.py get_seats()",
                detail=f"{exc.__class__.__name__}: {exc}",
            )
        )
        return result
    seat = next((s for s in seats if s.seat_id == seat_id), None)
    result.steps.append(
        Step(
            name="seat_exists",
            verdict="allow" if seat is not None else "deny",
            source="src/entities/platform.py get_seats()",
            detail=(
                f"{seat.job_description} (designed for {seat.designed_for}, {seat.mandate} mandate)"
                if seat
                else f"{location} has seats {[s.seat_id for s in seats]}, not {seat_id!r}"
            ),
        )
    )
    if seat is None:
        return result

    # 3. Who holds it now? Seed and live state diverge by design.
    holder, holder_source = _live_holder(location, seat_id)
    if holder is None:
        result.steps.append(
            Step(
                name="seat_is_held_by_this_ai",
                verdict="unknown",
                source=holder_source,
                detail=(
                    f"the seat was designed for {seat.designed_for}; the live holder "
                    "could not be read, so this is not reported as held or vacant"
                ),
            )
        )
        return result
    result.steps.append(
        Step(
            name="seat_is_held_by_this_ai",
            verdict="allow" if holder == ai else "deny",
            source=holder_source,
            detail=(
                f"held by {holder or '(vacant)'}"
                + (f"; designed for {seat.designed_for}" if holder != seat.designed_for else "")
            ),
        )
    )
    if holder != ai:
        return result

    # 4. Does the AI's tier resolve at all? This is a membership test, not a
    #    seniority comparison — see _TIER_RANK. An AI whose tier is not one of
    #    the three cannot be placed in the hierarchy, which is a real and
    #    actionable finding; whether a given tier *suits* a given seat is a
    #    question this step does not answer and no longer claims to.
    tier = str(getattr(get_orchestration_tier(ai), "value", get_orchestration_tier(ai)))
    rank = _TIER_RANK.get(tier)
    result.steps.append(
        Step(
            name="tier_resolves",
            verdict="allow" if rank else "unknown",
            source="src/entities/platform.py get_orchestration_tier()",
            detail=f"{tier}"
            + (
                ""
                if rank
                else " — not one of Trance-One/T2ance/Tranc3, so seniority cannot be compared"
            ),
        )
    )

    # 5. An external-mandate seat reaches outside the platform. Named as its own
    #    link because it is the one a reviewer most wants to see, and 5 of the
    #    57 seats carry it.
    result.steps.append(
        Step(
            name="mandate_scope",
            verdict="allow",
            source="src/entities/platform.py RoleSeat.mandate",
            detail=(
                "external — this seat acts outside the platform boundary"
                if seat.mandate == "external"
                else "internal"
            ),
        )
    )

    # 6. Is the seat a declared role of its module? This is the cheap check and
    #    it is the one that catches a Job Description nothing generates a policy
    #    name from.
    module_roles = (getattr(model, "module_roles", {}) or {}).get(location, []) if model else []
    # A PlatformRole is a named responsibility that is deliberately NOT a
    # Location — "Dimensionals" (Head of Data Transport & Swarm Operations, The
    # Queen) is the only one, and src/entities/platform.py is explicit that
    # forcing it into the 43-entity registry "would corrupt the entity model to
    # solve an ownership problem". It therefore has no domain-model module, by
    # design, and this check reported it as the estate's single denied seat
    # until that was accounted for. A guard whose one finding is a design
    # decision teaches people to ignore it.
    try:
        from src.entities.platform import PLATFORM_ROLES

        is_platform_role = location in PLATFORM_ROLES
    except Exception:
        is_platform_role = False
    result.steps.append(
        Step(
            name="seat_is_a_declared_module_role",
            verdict=(
                "allow"
                if is_platform_role
                else (
                    "unknown"
                    if model is None
                    else ("allow" if seat.job_description in module_roles else "deny")
                )
            ),
            source="src/domain/model.py module_roles",
            detail=(
                f"{location!r} is a PlatformRole, not a Location — it has no "
                "domain-model module by design"
                if is_platform_role
                else "the domain model could not be built, so this is not reported as held "
                "or missing"
                if model is None
                else (
                    f"{seat.job_description!r} is one of {len(module_roles)} roles declared "
                    f"for {location!r}"
                    if seat.job_description in module_roles
                    else f"{location!r} declares {module_roles or 'no roles'}"
                )
            ),
        )
    )
    if result.verdict == "deny":
        return result

    # 7. Does the generated row-level security actually grant this role
    #    anything? A seat with no rule is the commonest cause of "the
    #    permission exists but nothing works" — but only where the module is
    #    modelled at all. 40 of the 43 are not yet, and that is a roadmap fact
    #    rather than 40 permission defects.
    if is_platform_role:
        result.steps.append(
            Step(
                name="row_level_security_grant",
                verdict="unknown",
                source="src/domain/model.py AccessRule",
                detail=(
                    "a PlatformRole owns shared code rather than a data module, so no "
                    "row-level policy applies to it"
                ),
            )
        )
        return result

    rules, modelled = _access_rules_for(model, location)
    granted = (
        rules.get(seat.job_description)
        or rules.get(f"{location} seat")
        or rules.get("Location seat")
        or rules.get(ai)
        or rules.get("*")
        or []
    )
    if not modelled:
        result.steps.append(
            Step(
                name="row_level_security_grant",
                verdict="unknown",
                source="src/domain/model.py AccessRule",
                detail=(
                    f"the domain model has no entities in module {location!r} yet — it "
                    "models 5 entities across 3 of the 43, so there is no policy to "
                    "check rather than a policy that denies"
                ),
            )
        )
    else:
        result.steps.append(
            Step(
                name="row_level_security_grant",
                verdict="allow" if granted else "deny",
                source="src/domain/model.py AccessRule",
                detail=(
                    f"grants {', '.join(granted)}"
                    if granted
                    else (
                        f"module {location!r} IS modelled and no rule names "
                        f"{seat.job_description!r}, a generic '{location} seat' or '*' — the "
                        "seat exists and is held, and the generated row-level security "
                        "grants it nothing. This is what a permission that 'should work' "
                        "looks like."
                    )
                ),
            )
        )
    return result


def audit() -> List[Dict[str, object]]:
    """Diagnose every seat against its live holder, in one pass.

    The proactive half: rather than waiting for somebody to report a
    permissions problem, walk all 57 seats and report the ones whose chain does
    not complete. A seat designed for one AI and held by another is not
    necessarily wrong — the registry is mutable on purpose — but it is always
    worth seeing.
    """
    from src.entities.platform import all_seats

    out: List[Dict[str, object]] = []
    for seat in all_seats():
        holder, source = _live_holder(seat.location, seat.seat_id)
        subject = holder if holder else seat.designed_for
        result = diagnose(subject, seat.location, seat_id=seat.seat_id)
        row = result.to_dict()
        row["designed_for"] = seat.designed_for
        row["live_holder"] = holder
        row["holder_source"] = source
        row["job_description"] = seat.job_description
        row["mandate"] = seat.mandate
        row["reassigned"] = bool(holder) and holder != seat.designed_for
        out.append(row)
    return out


def summary(rows: Optional[List[Dict[str, object]]] = None) -> Dict[str, object]:
    """Counts over an audit. Takes a pre-computed one so a caller that needs
    both the rows and the counts pays for the 57 diagnoses once."""
    rows = audit() if rows is None else rows
    breaks: Dict[str, int] = {}
    for row in rows:
        if row["broke_at"]:
            key = str(row["broke_at"])
            breaks[key] = breaks.get(key, 0) + 1
    return {
        "seats": len(rows),
        "allow": sum(1 for r in rows if r["verdict"] == "allow"),
        "deny": sum(1 for r in rows if r["verdict"] == "deny"),
        "indeterminate": sum(1 for r in rows if r["verdict"] == "indeterminate"),
        "reassigned_from_design": sum(1 for r in rows if r["reassigned"]),
        "external_mandate": sum(1 for r in rows if r["mandate"] == "external"),
        "breaks_at": dict(sorted(breaks.items(), key=lambda kv: (-kv[1], kv[0]))),
    }
