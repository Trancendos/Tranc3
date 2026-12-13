#!/usr/bin/env python3
"""Fail when the CI register and the entity register disagree about a Location.

Two registers, one truth
------------------------
`src/entities/platform.py` is the canonical entity register — CLAUDE.md says
so, and it is what the solution-pack generator, the flow contract and the
surface-ownership check all read. `src/config/id_registry.json` is the CMDB's
own record of the same 43 Locations, and nothing compared them.

They had parted on **22 of 43** — half the estate. Six Creativity Locations
(The Studio, Sashas Photo Studio, TranceFlow, TateKing, Fabulousa,
Imaginarium) all claimed `src/studio/`, a router CLAUDE.md records as
unmounted and removed. Worse were the pairs that named a *different live
service*: The Void pointed at `workers/config-service/`, Cryptex at
`workers/rate-limit-service/`, Section 7 at `workers/geo-service/`, DevOcity
at `workers/health-aggregator/`.

A CMDB whose configuration item points at another service's code is not a
stale record; it is a wrong one, and every dependency question asked of it
answers about the wrong thing.

What this checks
----------------
For every Location present in both registers, `worker_path` must match, and
the path must exist. `src/entities/platform.py` wins on disagreement — it is
the canonical register, and it is what the tooling reads.

Usage:
    python3 scripts/check_id_registry_alignment.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path, PurePosixPath

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

REGISTRY = REPO / "src" / "config" / "id_registry.json"


def _registry_paths() -> tuple[dict[str, str], dict[str, list[str]]]:
    """PID -> worker_path from the CMDB, and any PID recorded twice differently."""
    data = json.loads(REGISTRY.read_text(encoding="utf-8"))
    found: dict[str, str] = {}
    duplicates: dict[str, list[str]] = {}

    def walk(node: object) -> None:
        """Collect every record carrying both a `pid` and a `worker_path`.

        The registry nests records at varying depths, so this recurses rather
        than assuming a shape — a record moved one level down would otherwise
        drop silently out of the comparison, which is the opposite of what an
        alignment check is for.
        """
        if isinstance(node, dict):
            pid = node.get("pid")
            if isinstance(pid, str) and "worker_path" in node:
                if pid in found and found[pid] != node["worker_path"]:
                    # Last-write-wins would hide the conflict: a second record
                    # for the same PID carrying a different path is exactly
                    # the kind of drift this check exists to surface, and
                    # silently overwriting it makes the register look aligned.
                    duplicates.setdefault(pid, [found[pid]]).append(node["worker_path"])
                found[pid] = node["worker_path"]
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    return found, duplicates


def _entity_paths() -> dict[str, str]:
    """PID -> worker_path, from the canonical entity register."""
    from src.entities.platform import PLATFORM_ENTITIES  # noqa: PLC0415

    return {
        entity.pid: entity.worker_path
        for entity in PLATFORM_ENTITIES.values()
        if getattr(entity, "pid", None)
    }


def _pid_collisions() -> dict[str, list[str]]:
    """PIDs held by more than one Location.

    A dict keyed by PID — which is what `_entity_paths()` returns and what every
    other join in the estate uses — silently keeps the last Location to claim a
    PID and drops the rest. So a collision looks exactly like a correct
    register, and the count stays right because one Location simply vanishes
    from the mapping.

    Found on 2026-12-12 splitting "ChronosSphere / ArcStream" in two: the new
    ArcStream was given the three-letter code "ARC", which Arcadia already held.
    Both resolved to PID-ARC, every check here passed, and `len()` of the
    registry still read 43. The identity register had two Locations wearing one
    identity and no control could see it. This is the control.
    """
    from src.entities.platform import PLATFORM_ENTITIES  # noqa: PLC0415

    by_pid: dict[str, list[str]] = {}
    for name, entity in PLATFORM_ENTITIES.items():
        pid = getattr(entity, "pid", None)
        if pid:
            by_pid.setdefault(pid, []).append(name)
    return {pid: sorted(names) for pid, names in sorted(by_pid.items()) if len(names) > 1}


def _agent_and_bot_collisions() -> dict[str, list[str]]:
    """SIDs and NIDs held by more than one Location, and AIDs likewise.

    The PID guard above was written on 2026-12-12 and it was not enough. The
    same split that collided the PIDs also ran an over-broad find/replace
    across `PLATFORM_ENTITIES.md`, which rewrote **Arcadia's** `SID-ARC-01/02`
    and `NID-ARC-01..04` to `SID-ARS-*` / `NID-ARS-*` — the codes ArcStream
    legitimately owns. Two Locations' agents and bots then answered to one set
    of identities in the canonical document, the PID guard saw nothing because
    the PIDs were by then correct, and the count still read 44.

    A collision here is not cosmetic: `docs/architecture/ea-workbook/` and the
    cross-reference register join agents and bots by SID and NID, so a shared
    code does not read as an error either — it reads as one Location's agents
    belonging to the other.
    """
    from src.entities.platform import PLATFORM_ENTITIES  # noqa: PLC0415

    holders: dict[str, list[str]] = {}
    for name, entity in PLATFORM_ENTITIES.items():
        codes = [getattr(entity, "aid", None)]
        for attr in ("agent_alpha", "agent_beta"):
            agent = getattr(entity, attr, None)
            codes.append(getattr(agent, "sid", None) if agent else None)
        for attr in ("bot_01", "bot_02", "bot_03", "bot_04"):
            bot = getattr(entity, attr, None)
            codes.append(getattr(bot, "nid", None) if bot else None)
        for code in codes:
            if code:
                holders.setdefault(code, []).append(name)
    return {
        code: sorted(set(names))
        for code, names in sorted(holders.items())
        if len(set(names)) > 1
    }


def _markdown_identity_drift() -> list[str]:
    """Identities in `PLATFORM_ENTITIES.md` that disagree with the code.

    This is the control the collision guards above could not be. On
    2026-12-12 an over-broad find/replace gave **Arcadia's** row ArcStream's
    `SID-ARS-*` / `NID-ARS-*` codes in the canonical *document*, while
    `src/entities/platform.py` kept the correct `SID-ARC-*` / `NID-ARC-*`.
    Both collision guards read the code, so both reported clean: the register
    was right and the document that every human reads was wrong, which is the
    harder of the two failures to notice and the one nothing was watching.

    Each table row is matched to its Location by name and every `(XID-...)`
    code in the row is compared, as a set, against the identities the code
    gives that Location. Comparing sets rather than columns keeps this working
    if the table's column order ever changes.

    Every matching row is checked, not the first one per Location. The first
    draft stopped at one row each and reported clean against the planted
    Arcadia defect: the worker-map table earlier in the document also names
    Arcadia, carries only its PID, and so passed — consuming the Location and
    leaving the entity row with the wrong codes unexamined. A sensor that
    cannot see its own probe is worth nothing, which is why the probe is run.
    """
    import re  # noqa: PLC0415

    from src.entities.platform import PLATFORM_ENTITIES  # noqa: PLC0415

    doc = REPO / "PLATFORM_ENTITIES.md"
    if not doc.exists():
        return [f"{doc.name} is missing — it is the canonical document this compares against."]

    code_pattern = re.compile(r"\b((?:PID|AID|SID|NID)-[A-Z0-9]+(?:-\d+)?)\b")
    failures: list[str] = []

    for line in doc.read_text().splitlines():
        if not line.startswith("|"):
            continue
        cells = [cell.strip().strip("*").strip() for cell in line.strip("|").split("|")]
        match = next((c for c in cells if c in PLATFORM_ENTITIES), None)
        if match is None:
            continue
        entity = PLATFORM_ENTITIES[match]
        expected = {entity.pid, entity.aid}
        for attr in ("agent_alpha", "agent_beta"):
            agent = getattr(entity, attr, None)
            if agent is not None:
                expected.add(agent.sid)
        for attr in ("bot_01", "bot_02", "bot_03", "bot_04"):
            bot = getattr(entity, attr, None)
            if bot is not None:
                expected.add(bot.nid)
        expected.discard(None)
        found = set(code_pattern.findall(line))
        if not found:
            continue
        wrong = found - expected
        if wrong:
            failures.append(
                f"{match}: PLATFORM_ENTITIES.md carries {', '.join(sorted(wrong))}, which "
                f"src/entities/platform.py does not give this Location "
                f"(it gives {', '.join(sorted(expected))}). The document every human reads "
                "disagrees with the register every join uses."
            )
    return failures


#: Named AIs the estate documents but has issued no AID to.
#:
#: Each is the *second* (or later) Lead AI at one of the five multi-AI
#: Locations. `PLATFORM_ENTITIES.md` gives each such pair a single shared AID —
#: "Benji Tate & Sam King (AID-TKG-01)" — so the estate names 47 AIs and has
#: issued 44 identifiers, and a join keyed on AID cannot tell the two apart.
#: Their dedicated agent pairs DO have their own SIDs and are registered; only
#: the AIs themselves are unidentified.
#:
#: Listed rather than minted. Allocating a canonical identifier to a named
#: entity is the owner's decision: `docs/governance/REFERENCE-NUMBERING.md`
#: makes allocation append-only and deliberate, and this session already
#: produced one identity collision (PID-ARC held by both Arcadia and ArcStream)
#: by choosing a code without checking. An entry here is a question waiting for
#: an answer; it is not an exemption that makes the gap acceptable.
AIS_AWAITING_AN_AID = {
    "Sam King": "TateKing, alongside Benji Tate (AID-TKG-01)",
    "Slime": "The Lab, alongside The Dr. (AID-LAB-01)",
    "Alice Dream": "The Chaos Party, alongside The Mad Hatter (AID-TCP-01)",
    "The Orb of Orisis": "Infinity, alongside The Guardian (AID-INF-01)",
    "Ann Porter": "Arcadian Exchange, alongside Clarence Porter (AID-AEX-01)",
    "George Porter": "Arcadian Exchange, alongside Clarence Porter (AID-AEX-01)",
    "Edward Porter": "Arcadian Exchange, alongside Clarence Porter (AID-AEX-01)",
    "James Porter": "Arcadian Exchange, alongside Clarence Porter (AID-AEX-01)",
}


def _unregistered_identities() -> list[str]:
    """Agents and bots the entity register names that the ID registry does not.

    The ID registry was built one Lead AI per Location and did not keep up with
    the five Locations that run more than one. It held exactly two agents per
    Location — 88 rows — while the entity register's `agent_teams` give each
    additional Lead AI its own dedicated pair, so sixteen agents that CLAUDE.md
    describes in detail (The Director-S, The White Rabbit, the four extra
    Porters' Speculator/Trader pairs, and the rest) had no record at all. All
    176 bots were present; only the agents were missing, because bots are
    per-Location and agents are per-Lead-AI.

    Found on 2026-12-13 by someone asking whether the agents and bots had all
    been covered. Nothing had checked, which is why this exists.
    """
    import csv as _csv  # noqa: PLC0415

    from src.entities.platform import PLATFORM_ENTITIES  # noqa: PLC0415

    registry_csv = REPO / "src" / "config" / "id_registry.csv"
    if not registry_csv.exists():
        return [f"{registry_csv.name} is missing — it is the identity register."]
    with registry_csv.open(newline="", encoding="utf-8") as handle:
        known = {row[0] for row in _csv.reader(handle) if row}

    failures: list[str] = []
    for name, entity in sorted(PLATFORM_ENTITIES.items()):
        wanted: list[tuple[str, str]] = []
        for attr in ("agent_alpha", "agent_beta"):
            agent = getattr(entity, attr, None)
            if agent is not None:
                wanted.append((agent.sid, agent.code_name))
        for attr in ("bot_01", "bot_02", "bot_03", "bot_04"):
            bot = getattr(entity, attr, None)
            if bot is not None:
                wanted.append((bot.nid, bot.code_name))
        for ai, pair in (getattr(entity, "agent_teams", {}) or {}).items():
            for slot in ("alpha", "beta"):
                agent = getattr(pair, slot, None)
                if agent is not None:
                    wanted.append((agent.sid, f"{agent.code_name} ({ai}'s pair)"))
        for code, label in wanted:
            if code and code not in known:
                failures.append(
                    f"{code} ({label}) at {name}: named in src/entities/platform.py with no "
                    "row in src/config/id_registry.csv. An agent or bot the estate runs and "
                    "the identity register has never heard of."
                )

    ais: set[str] = set()
    for entity in PLATFORM_ENTITIES.values():
        ais.add(entity.lead_ai)
        ais.update(getattr(entity, "lead_ais", []) or [])
    with registry_csv.open(newline="", encoding="utf-8") as handle:
        named = {row[3] for row in _csv.reader(handle) if len(row) > 3}
    for ai in sorted(ais - named):
        if ai not in AIS_AWAITING_AN_AID:
            failures.append(
                f"{ai}: a named AI with no row in src/config/id_registry.csv and no entry in "
                "AIS_AWAITING_AN_AID. Either allocate an AID or record why it has none."
            )
    return failures


def drift() -> list[str]:
    """Disagreements between the CMDB and the canonical entity register.

    Reports two kinds: a PID whose `worker_path` differs between the two, and
    a path both agree on that is not on disk — the second is how six records
    kept pointing at `src/studio/` after that router was removed.
    """
    registry, duplicates = _registry_paths()
    entities = _entity_paths()
    failures: list[str] = []

    for pid, names in _pid_collisions().items():
        failures.append(
            f"{pid}: held by {len(names)} Locations — {', '.join(names)}. One PID, one "
            "Location. Every join in the estate keys on the PID, so a shared one does "
            "not read as an error; it reads as one of the two Locations not existing."
        )

    failures.extend(_markdown_identity_drift())
    failures.extend(_unregistered_identities())

    for code, names in _agent_and_bot_collisions().items():
        failures.append(
            f"{code}: held by {len(names)} Locations — {', '.join(names)}. One code, one "
            "holder. The workbook and the cross-reference register join agents and bots "
            "by SID and NID, so a shared code reads as one Location's agents belonging "
            "to the other rather than as an error."
        )

    for pid, paths in sorted(duplicates.items()):
        failures.append(
            f"{pid}: id_registry.json records this PID more than once with "
            f"different paths ({', '.join(repr(p) for p in paths)}). One PID, one record."
        )

    for pid, declared in sorted(registry.items()):
        canonical = entities.get(pid)
        if canonical is None:
            continue  # the registry carries records the entity table does not
        if declared != canonical:
            failures.append(
                f"{pid}: id_registry.json says {declared!r}, "
                f"src/entities/platform.py says {canonical!r}"
            )
        elif declared:
            failures.extend(_path_failures(pid, declared))

    # A PID the canonical register holds and the CMDB does not is drift in the
    # direction the loop above cannot see: it iterates the CMDB, so a record
    # deleted or renamed there simply stops being visited and the check passes.
    for pid in sorted(set(entities) - set(registry)):
        failures.append(
            f"{pid}: src/entities/platform.py holds this Location and "
            "id_registry.json has no record for it"
        )

    return failures


def _path_failures(pid: str, declared: str) -> list[str]:
    """Reasons an agreed-upon path is still not a usable repository path.

    Agreement between the two registers is necessary and not sufficient. Both
    can agree on an absolute path, or one containing `..`, and
    `(REPO / declared).exists()` would then test something outside the
    repository entirely — reporting a pass because a directory happens to
    exist on the machine running the check.
    """
    path = PurePosixPath(declared)
    if path.is_absolute():
        return [f"{pid}: {declared!r} is absolute; worker paths are repository-relative"]
    if ".." in path.parts:
        return [f"{pid}: {declared!r} escapes the repository with '..'"]
    # Textual checks are not enough: a repository-relative path can still
    # leave the checkout through a symlink, and `exists()` on the far side
    # of one reports a pass for a directory that is not in this repository
    # at all. Resolve first, then require the result to stay inside.
    candidate = (REPO / declared).resolve()
    try:
        candidate.relative_to(REPO.resolve())
    except ValueError:
        return [f"{pid}: {declared!r} leaves the repository through a symlink"]
    if not candidate.exists():
        return [f"{pid}: both registers say {declared!r}, which is not on disk"]
    return []


def main() -> int:
    """Report every registry disagreement. Returns a process exit code."""
    failures = drift()
    if failures:
        print("ID registry alignment: FAILED")
        for failure in failures:
            print(f"  - {failure}")
        print()
        print("  src/entities/platform.py is canonical (CLAUDE.md), and is what the")
        print("  pack generator, flow contract and ownership check read. A CMDB record")
        print("  pointing at another service's code answers every dependency question")
        print("  about the wrong thing.")
        return 1
    print(f"ID registry alignment: PASSED — {len(_registry_paths()[0])} Location record(s) agree")
    return 0


if __name__ == "__main__":
    sys.exit(main())
