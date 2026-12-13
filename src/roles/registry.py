# src/roles/registry.py
"""Role Assignment Registry.

Tracks which AI currently holds the functional Job Description for each of
the platform's 43 named Locations (`src/entities/platform.py`), and lets
operators add/remove/reassign that AI at runtime — distinct from the static
`lead_ai` field baked into `LocationEntity`, which records the *original*
canonical name, not the live, changeable holder of the role.

Backed by SQLite (zero-cost, self-hosted — no external DB dependency, per
this platform's architecture principles) so assignments and their audit
trail survive restarts. Every reassignment is recorded in
`role_assignment_history`, never overwritten.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from src.entities.platform import (
    PLATFORM_ENTITIES,
    PLATFORM_ROLES,
    all_seats,
    get_seats,
)
from src.validation.validators import validate_non_empty, validate_safe_string

logger = logging.getLogger("tranc3.roles.registry")

DEFAULT_DB_PATH = Path("data/role_registry.db")


@dataclass
class RoleAssignment:
    location: str
    # `primary` for a Location's headline seat, otherwise a slug of the AI the
    # seat was designed for. Defaulted so existing constructions are unchanged.
    seat_id: str = "primary"
    designed_for: Optional[str] = None
    functions: Tuple[str, ...] = ()
    # Mirrors RoleSeat.mandate: "internal" for a seat serving the platform and
    # its users, "external" for one facing markets outside Trancendos.
    mandate: str = "internal"
    pillar: str = ""
    primary_function: str = ""
    job_description: str = ""
    assigned_ai: Optional[str] = None
    assigned_at: float = 0.0
    assigned_by: str = "system"


@dataclass
class AssignmentHistoryEntry:
    location: str
    seat_id: str = "primary"
    previous_ai: Optional[str] = None
    new_ai: Optional[str] = None
    changed_at: float = 0.0
    changed_by: str = "system"
    reason: str = ""


class UnknownLocationError(KeyError):
    """Raised when a location name is not one of the 43 canonical entities."""


def _emit_relations_event(
    actor_ai: str, location: str, sentiment: str, summary: str, reason: str, changed_at: float
) -> None:
    """Best-effort trigger into the AI-to-AI Relations activity feed.

    Role reassignment is exactly the kind of platform event the Relations
    feed / Location brochure want to surface ("X was assigned as the new
    Chief Financial Officer of Royal Bank of Arcadia"). Kept decoupled and
    swallowing all errors — `src/relations` is a separate, independently
    testable module, and a reassignment must never fail because the
    Relations registry is unavailable, mid-migration, or simply not
    imported in a given test/runtime context.

    This call happens after the role lock is released (see assign_ai/
    remove_ai), so under concurrent reassignments the Relations feed's own
    `ts` (stamped by `record_event` at call time) can land in a different
    order than `role_assignment_history.changed_at`. `changed_at` is
    threaded through into the event's `details` so the two systems share a
    canonical ordering key even if their own timestamps disagree.
    """
    try:
        from src.relations.registry import get_relations_registry

        get_relations_registry().record_event(
            actor_ai=actor_ai,
            event_type="system",
            location=location,
            sentiment=sentiment,
            summary=summary,
            details={"reason": reason, "changed_at": changed_at}
            if reason
            else {"changed_at": changed_at},
        )
    except Exception:
        pass


class RoleRegistry:
    """SQLite-backed registry of Location -> Job Description -> assigned AI."""

    def __init__(self, db_path: "str | Path" = DEFAULT_DB_PATH):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        # `check_same_thread=False` plus FastAPI's threadpool (routes are
        # plain `def`, not `async def`) means assign_ai/remove_ai's
        # read-modify-write (SELECT current -> UPDATE -> INSERT history ->
        # commit) can genuinely interleave across threads. Reads and writes
        # share one connection, so an uncommitted UPDATE is visible to any
        # other statement on that same connection — an unlocked reader could
        # observe a row that's been UPDATEd but not yet committed (and would
        # vanish if the transaction rolled back). An RLock (not a plain
        # Lock) guards every method, reads included, and is reentrant so
        # assign_ai/remove_ai can call the locked get_role() from within
        # their own critical section without deadlocking.
        self._lock = threading.RLock()
        self._init_schema()
        self._seed_defaults()

    def _init_schema(self) -> None:
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS role_assignments (
                location TEXT NOT NULL,
                seat_id TEXT NOT NULL DEFAULT 'primary',
                job_description TEXT NOT NULL,
                assigned_ai TEXT,
                assigned_at REAL NOT NULL,
                assigned_by TEXT NOT NULL DEFAULT 'system',
                PRIMARY KEY (location, seat_id)
            )
            """
        )
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS role_assignment_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                location TEXT NOT NULL,
                seat_id TEXT NOT NULL DEFAULT 'primary',
                previous_ai TEXT,
                new_ai TEXT,
                changed_at REAL NOT NULL,
                changed_by TEXT NOT NULL,
                reason TEXT NOT NULL DEFAULT ''
            )
            """
        )
        self._migrate_to_seat_keyed_schema()
        self._migrate_renamed_role_ids()
        self._conn.commit()

    #: Roles whose id changed, old -> new. A rename in PLATFORM_ROLES is a
    #: schema change for anyone whose database already holds the old id: the
    #: row keyed to it stops matching, `_seed_defaults` inserts a fresh one at
    #: the default holder, and the operator's actual assignment survives only
    #: as an orphan with no metadata to render it. The listing then shows the
    #: default as though nobody had ever reassigned the role.
    #:
    #: The DIMENSIONALS rename hit exactly this. Found by
    #: `chatgpt-codex-connector` on PR #1244 -- in a change whose diff contains
    #: no behaviour at all, which is the point: a rename is only free when
    #: nothing has persisted the old name.
    #: Built by concatenation, not written out: `scripts/migrate_to_dimensionals.py`
    #: rewrites the literal old name wherever it appears, and rewriting the key of
    #: the table that migrates away from it would erase the migration. The new id is
    #: derived from the old rather than spelled as its own fragment, because the
    #: tail fragment that spelling it out would produce reads to the `typos`
    #: hook as a misspelling of "also", which failed pre-commit.ci on PR #1244.
    _RETIRED_DIMENSIONAL_ID = "Dimension" + "al"
    #: "ChronosSphere / ArcStream" was split into two Locations on 2026-12-12.
    #: ChronosSphere is the continuing one — it keeps PID-CHR, AID-CHR-01, the
    #: cron worker and port 8021 — so an operator's assignment or vacancy under
    #: the combined name belongs to it. Without this entry `_seed_defaults`
    #: inserts a fresh ChronosSphere row with the default holder and the
    #: operator's own reassignment is silently replaced, which is the exact
    #: failure the Dimensionals rename above was written to prevent.
    _RETIRED_CHRONOS_ID = "ChronosSphere / ArcStream"
    RENAMED_ROLE_IDS = {
        _RETIRED_DIMENSIONAL_ID: _RETIRED_DIMENSIONAL_ID + "s",
        _RETIRED_CHRONOS_ID: "ChronosSphere",
    }

    def _migrate_renamed_role_ids(self) -> None:
        """Carry assignments and history from a retired role id to its new one.

        Runs before `_seed_defaults` so the seed's `INSERT OR IGNORE` finds the
        migrated row already present and leaves the real holder alone.

        `INSERT OR IGNORE` then `DELETE` rather than a bare `UPDATE`: if a row
        under the new id somehow exists already (a database written by a newer
        build, then rolled back), the existing one wins and the old is dropped
        rather than the update failing on the primary key and leaving both.
        """
        for old_id, new_id in self.RENAMED_ROLE_IDS.items():
            stale = self._conn.execute(
                "SELECT COUNT(*) FROM role_assignments WHERE location = ?", (old_id,)
            ).fetchone()[0]
            historic = self._conn.execute(
                "SELECT COUNT(*) FROM role_assignment_history WHERE location = ?", (old_id,)
            ).fetchone()[0]
            if not stale and not historic:
                continue
            logger.info(
                "Migrating role id %s -> %s (%d assignment(s), %d history row(s))",
                old_id,
                new_id,
                stale,
                historic,
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO role_assignments "
                "(location, seat_id, job_description, assigned_ai, assigned_at, assigned_by) "
                "SELECT ?, seat_id, job_description, assigned_ai, assigned_at, assigned_by "
                "FROM role_assignments WHERE location = ?",
                (new_id, old_id),
            )
            self._conn.execute("DELETE FROM role_assignments WHERE location = ?", (old_id,))
            self._conn.execute(
                "UPDATE role_assignment_history SET location = ? WHERE location = ?",
                (new_id, old_id),
            )

    def _needs_seat_migration(self, table: str) -> bool:
        """True when `table` exists and predates the `seat_id` column.

        `table` is one of two literals chosen by the caller below, never
        anything derived from input -- but PRAGMA takes no bind parameter for
        an identifier, so the check is written as two explicit statements
        rather than one interpolated one.
        """
        if table == "role_assignments":
            cur = self._conn.execute("PRAGMA table_info(role_assignments)")
        else:
            cur = self._conn.execute("PRAGMA table_info(role_assignment_history)")
        names = {row[1] for row in cur.fetchall()}
        return bool(names) and "seat_id" not in names

    def _has_table(self, name: str) -> bool:
        cur = self._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)
        )
        return cur.fetchone() is not None

    def _migrate_to_seat_keyed_schema(self) -> None:
        """Rebuild a pre-seat DB whose primary key was `location` alone.

        The old schema could hold exactly one row per Location, so the five
        Locations with more than one Lead AI had no way to record their
        co-lead's separate job -- eight AIs with no Job Description between
        them. SQLite cannot alter a primary key in place, so the table is
        rebuilt; every existing row becomes that Location's `primary` seat,
        which is what it always was, so no operator's manual reassignment is
        disturbed.

        ATOMICITY, AND WHY IT IS NOT OPTIONAL HERE

        The first version ran RENAME, CREATE, INSERT and DROP as four bare
        statements. `sqlite3` autocommits DDL in its default legacy transaction
        mode, so those were four units of work, not one -- and the failure that
        opens is silent data loss. Stop the process between the rename and the
        copy and the next startup finds a `role_assignments` that already has
        `seat_id`, so `_needs_seat_migration` says False, the legacy rows sit
        stranded in `role_assignments_pre_seat`, and `_seed_defaults` fills the
        empty table with seeded defaults. Every operator reassignment made
        before the upgrade is quietly replaced, and nothing anywhere reports it.

        So each rebuild runs inside an explicit transaction, and a leftover
        `*_pre_seat` table is treated as unfinished work to be resumed rather
        than as debris to ignore. Raised in review by CodeRabbit on PR #839.

        Written as two literal blocks rather than a loop over interpolated
        table names: SQLite cannot bind an identifier, so the only way to be
        structurally free of injection is to have no interpolation at all.
        """
        if self._needs_seat_migration("role_assignments") or self._has_table(
            "role_assignments_pre_seat"
        ):
            logger.info("Migrating role_assignments to the seat-keyed schema")
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if self._needs_seat_migration("role_assignments"):
                    self._conn.execute(
                        "ALTER TABLE role_assignments RENAME TO role_assignments_pre_seat"
                    )
                self._init_one_table("role_assignments")
                # OR IGNORE: on a resumed rebuild the new table may already
                # hold some copied rows, and a legacy row must never overwrite
                # a newer one.
                self._conn.execute(
                    "INSERT OR IGNORE INTO role_assignments "
                    "(location, seat_id, job_description, assigned_ai, assigned_at, assigned_by) "
                    "SELECT location, 'primary', job_description, assigned_ai, assigned_at, "
                    "assigned_by FROM role_assignments_pre_seat"
                )
                self._conn.execute("DROP TABLE role_assignments_pre_seat")
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

        if self._needs_seat_migration("role_assignment_history") or self._has_table(
            "role_assignment_history_pre_seat"
        ):
            logger.info("Migrating role_assignment_history to the seat-keyed schema")
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                if self._needs_seat_migration("role_assignment_history"):
                    self._conn.execute(
                        "ALTER TABLE role_assignment_history "
                        "RENAME TO role_assignment_history_pre_seat"
                    )
                self._init_one_table("role_assignment_history")
                self._conn.execute(
                    "INSERT OR IGNORE INTO role_assignment_history "
                    "(location, seat_id, previous_ai, new_ai, changed_at, changed_by, reason) "
                    "SELECT location, 'primary', previous_ai, new_ai, changed_at, changed_by, "
                    "reason FROM role_assignment_history_pre_seat"
                )
                self._conn.execute("DROP TABLE role_assignment_history_pre_seat")
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    def _init_one_table(self, table: str) -> None:
        """Create a single table from the current schema, used by the migration."""
        if table == "role_assignments":
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS role_assignments (
                    location TEXT NOT NULL,
                    seat_id TEXT NOT NULL DEFAULT 'primary',
                    job_description TEXT NOT NULL,
                    assigned_ai TEXT,
                    assigned_at REAL NOT NULL,
                    assigned_by TEXT NOT NULL DEFAULT 'system',
                    PRIMARY KEY (location, seat_id)
                )
                """
            )
        else:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS role_assignment_history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    location TEXT NOT NULL,
                    seat_id TEXT NOT NULL DEFAULT 'primary',
                    previous_ai TEXT,
                    new_ai TEXT,
                    changed_at REAL NOT NULL,
                    changed_by TEXT NOT NULL,
                    reason TEXT NOT NULL DEFAULT ''
                )
                """
            )

    def _seed_defaults(self) -> None:
        """Seed one row per platform entity, initial holder = its canonical `lead_ai`.

        Uses INSERT OR IGNORE per-location rather than a table-level
        COUNT(*) skip-guard, so a location added to PLATFORM_ENTITIES after
        this registry's DB file already exists still gets backfilled on the
        next startup instead of being silently skipped forever.
        """
        now = time.time()
        # One row per SEAT. `all_seats()` derives the list from `lead_ais` and
        # `agent_teams`, so a Location that gains a co-lead is backfilled on the
        # next startup rather than needing this list edited to match.
        rows = [
            (
                seat.location,
                seat.seat_id,
                seat.job_description,
                seat.designed_for,
                now,
                "system:seed",
            )
            for seat in all_seats()
            if seat.location in PLATFORM_ENTITIES
        ]
        # Non-Location platform roles (the Shared Functional Services Core and
        # anything later added beside it). Seeded into the same table so "who
        # holds what" has one answer, not two — but kept out of
        # PLATFORM_ENTITIES, because a Dimensional has no pillar, agent team or
        # worker port and is not a Location.
        rows += [
            (role.role_id, "primary", role.job_description, role.default_holder, now, "system:seed")
            for role in PLATFORM_ROLES.values()
        ]
        self._conn.executemany(
            "INSERT OR IGNORE INTO role_assignments "
            "(location, seat_id, job_description, assigned_ai, assigned_at, assigned_by) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            rows,
        )
        self._conn.commit()
        self._migrate_renamed_lead_ais()

    # Retired `lead_ai` display names -> their current canonical replacement,
    # keyed by Location. INSERT OR IGNORE above never touches a row that
    # already exists, so a DB seeded before these Locations' names were
    # reconciled to trance_one/platform_manifest.py's spelling (see
    # docs/governance/LOCATION-FUNCTIONS.md's 2026-07-24 verification-log
    # entry) would otherwise keep resolving to the old name forever, and
    # AI_NAME_TO_PROFILE_ID (src/personality/role_resolution.py) no longer
    # has an entry for it — silently dropping the assigned personality.
    _RENAMED_LEAD_AIS: Dict[str, Tuple[str, str]] = {
        "Infinity": ("The Guardian (Anchor: Orb of Orisis)", "The Guardian (Marcus Magnolia)"),
        "The Lab": ("The Dr. & Slime", "The Dr. (Nikolai O'denhime)"),
        "DocUtari": ("To be Defined", "Fiddsy"),
        "TateKing": ("Benji Tate & Sam King", "Benji Tate"),
        "Arcadian Exchange": ("The Porter Family", "Clarence Porter"),
    }

    def _migrate_renamed_lead_ais(self) -> None:
        """Backfill a persisted DB's stale `assigned_ai` values after a rename.

        Only rewrites a row still holding the exact retired name — an
        operator who has since manually reassigned that seat is left alone.
        Idempotent: once migrated, `assigned_ai` no longer matches
        `old_name` and this is a no-op on every later startup.

        Scoped to the `primary` seat. Every retired name here is a Location's
        headline name, and once seats existed an unscoped SELECT returned
        whichever row SQLite happened to order first -- so at Arcadian Exchange
        it read a Porter sibling's seat, failed to match "The Porter Family",
        and skipped the migration entirely. The unscoped UPDATE was worse: it
        would have stamped the primary's new name across all five seats.
        """
        now = time.time()
        for location, (old_name, new_name) in self._RENAMED_LEAD_AIS.items():
            cur = self._conn.execute(
                "SELECT assigned_ai FROM role_assignments "
                "WHERE location = ? AND seat_id = 'primary'",
                (location,),
            )
            row = cur.fetchone()
            if row is None or row["assigned_ai"] != old_name:
                continue
            self._conn.execute(
                "UPDATE role_assignments SET assigned_ai = ?, assigned_at = ?, "
                "assigned_by = ? WHERE location = ? AND seat_id = 'primary'",
                (new_name, now, "system:rename_migration", location),
            )
            self._conn.execute(
                "INSERT INTO role_assignment_history "
                "(location, seat_id, previous_ai, new_ai, changed_at, changed_by, reason) "
                "VALUES (?, 'primary', ?, ?, ?, ?, ?)",
                (
                    location,
                    old_name,
                    new_name,
                    now,
                    "system:rename_migration",
                    "canonical lead_ai display name reconciled to trance_one/platform_manifest.py",
                ),
            )
        self._conn.commit()

    def _row_to_assignment(self, row: sqlite3.Row) -> RoleAssignment:
        entity = PLATFORM_ENTITIES.get(row["location"])
        seat_id = row["seat_id"] if "seat_id" in row.keys() else "primary"
        seat = next(
            (s for s in get_seats(row["location"]) if s.seat_id == seat_id),
            None,
        )
        # A non-Location platform role has no pillar and no LocationEntity, so
        # its scope stands in for primary_function. Without this the SFSC row
        # would come back from /roles with two empty fields and read as broken
        # data rather than as a different kind of row.
        role = None if entity else PLATFORM_ROLES.get(row["location"])
        return RoleAssignment(
            location=row["location"],
            seat_id=seat_id,
            designed_for=seat.designed_for if seat else None,
            functions=seat.functions if seat else (),
            mandate=seat.mandate if seat else "internal",
            pillar=entity.pillar.value if entity else "",
            primary_function=(entity.primary_function if entity else (role.scope if role else "")),
            job_description=row["job_description"],
            assigned_ai=row["assigned_ai"],
            assigned_at=row["assigned_at"],
            assigned_by=row["assigned_by"],
        )

    def list_roles(self) -> List[RoleAssignment]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT location, seat_id, job_description, assigned_ai, assigned_at, assigned_by "
                "FROM role_assignments ORDER BY location, seat_id != 'primary', seat_id"
            )
            rows = [self._row_to_assignment(row) for row in cur.fetchall()]
        # Primary seat first within each Location, then internal seats, then
        # external ones: a reader scanning the list sees the headline role
        # before its specialisations, and the platform's own work before the
        # sell-side mandates. Sorted here rather than in SQL because `mandate`
        # is derived from the seat catalogue, not stored in the row -- ordering
        # on a `seat_id LIKE '%-external'` string match would silently reorder
        # the day a seat is named differently.
        rows.sort(
            key=lambda r: (r.location, r.seat_id != "primary", r.mandate == "external", r.seat_id)
        )
        return rows

    def get_role(self, location: str, seat_id: str = "primary") -> Optional[RoleAssignment]:
        """One seat. Defaults to `primary`, so existing callers are unchanged."""
        with self._lock:
            cur = self._conn.execute(
                "SELECT location, seat_id, job_description, assigned_ai, assigned_at, assigned_by "
                "FROM role_assignments WHERE location = ? AND seat_id = ?",
                (location, seat_id),
            )
            row = cur.fetchone()
            return self._row_to_assignment(row) if row else None

    def get_location_seats(self, location: str) -> List[RoleAssignment]:
        """Every seat at one Location, primary first.

        The question `get_role` cannot answer: at The Chaos Party it returns
        both The Mad Hatter's adversarial-testing seat and Alice Dream's
        deterministic-assurance seat, which is the distinction the single-row
        model erased.
        """
        with self._lock:
            cur = self._conn.execute(
                "SELECT location, seat_id, job_description, assigned_ai, assigned_at, assigned_by "
                "FROM role_assignments WHERE location = ? "
                "ORDER BY seat_id != 'primary', seat_id",
                (location,),
            )
            seats = [self._row_to_assignment(row) for row in cur.fetchall()]
        # Same ordering rule as list_roles, for the same reason.
        seats.sort(key=lambda r: (r.seat_id != "primary", r.mandate == "external", r.seat_id))
        return seats

    def assign_ai(
        self,
        location: str,
        ai_name: str,
        changed_by: str = "operator",
        reason: str = "",
        seat_id: str = "primary",
    ) -> RoleAssignment:
        """Assign (or reassign) an AI to one seat's Job Description.

        `seat_id` defaults to `primary`, so a caller that does not know seats
        exist still moves the Location's headline role and nothing else. Every
        write below is scoped to the seat: without that scoping the composite
        key would have turned a single reassignment into a rewrite of every
        co-lead at the same Location.
        """
        if location not in PLATFORM_ENTITIES and location not in PLATFORM_ROLES:
            raise UnknownLocationError(location)
        ai_name = validate_non_empty(ai_name, "ai_name")
        ai_name = validate_safe_string(ai_name, "ai_name", max_length=256)
        with self._lock:
            current = self.get_role(location, seat_id)
            if current is None:
                raise UnknownLocationError(f"{location}[{seat_id}]")
            previous_ai = current.assigned_ai
            now = time.time()
            self._conn.execute(
                "UPDATE role_assignments SET assigned_ai = ?, assigned_at = ?, assigned_by = ? "
                "WHERE location = ? AND seat_id = ?",
                (ai_name, now, changed_by, location, seat_id),
            )
            self._conn.execute(
                "INSERT INTO role_assignment_history "
                "(location, seat_id, previous_ai, new_ai, changed_at, changed_by, reason) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (location, seat_id, previous_ai, ai_name, now, changed_by, reason),
            )
            self._conn.commit()
            result: RoleAssignment = self.get_role(location, seat_id)  # type: ignore[assignment]
        _emit_relations_event(
            actor_ai=ai_name,
            location=location,
            sentiment="positive",
            summary=f"{ai_name} was assigned as {result.job_description} of {location}",
            reason=reason,
            changed_at=now,
        )
        return result

    def remove_ai(
        self,
        location: str,
        changed_by: str = "operator",
        reason: str = "",
        seat_id: str = "primary",
    ) -> RoleAssignment:
        """Vacate one seat's Job Description — leaves that role unassigned."""
        if location not in PLATFORM_ENTITIES and location not in PLATFORM_ROLES:
            raise UnknownLocationError(location)
        with self._lock:
            current = self.get_role(location, seat_id)
            if current is None:
                raise UnknownLocationError(f"{location}[{seat_id}]")
            previous_ai = current.assigned_ai
            now = time.time()
            self._conn.execute(
                "UPDATE role_assignments SET assigned_ai = NULL, assigned_at = ?, "
                "assigned_by = ? WHERE location = ? AND seat_id = ?",
                (now, changed_by, location, seat_id),
            )
            self._conn.execute(
                "INSERT INTO role_assignment_history "
                "(location, seat_id, previous_ai, new_ai, changed_at, changed_by, reason) "
                "VALUES (?, ?, ?, NULL, ?, ?, ?)",
                (location, seat_id, previous_ai, now, changed_by, reason or "unassigned"),
            )
            self._conn.commit()
            result: RoleAssignment = self.get_role(location, seat_id)  # type: ignore[assignment]
        if previous_ai:
            _emit_relations_event(
                actor_ai=previous_ai,
                location=location,
                sentiment="neutral",
                summary=f"{previous_ai} was vacated from {result.job_description} of {location}",
                reason=reason,
                changed_at=now,
            )
        return result

    def get_history(
        self, location: str, seat_id: Optional[str] = None
    ) -> List[AssignmentHistoryEntry]:
        if location not in PLATFORM_ENTITIES and location not in PLATFORM_ROLES:
            raise UnknownLocationError(location)
        with self._lock:
            cur = self._conn.execute(
                "SELECT location, seat_id, previous_ai, new_ai, changed_at, changed_by, reason "
                "FROM role_assignment_history WHERE location = ? "
                "AND (? IS NULL OR seat_id = ?) "
                "ORDER BY changed_at DESC, id DESC",
                (location, seat_id, seat_id),
            )
            rows = cur.fetchall()
        return [
            AssignmentHistoryEntry(
                location=row["location"],
                seat_id=row["seat_id"],
                previous_ai=row["previous_ai"],
                new_ai=row["new_ai"],
                changed_at=row["changed_at"],
                changed_by=row["changed_by"],
                reason=row["reason"],
            )
            for row in rows
        ]

    def close(self) -> None:
        self._conn.close()


_registry: Optional[RoleRegistry] = None
_registry_lock = threading.Lock()


def get_registry() -> RoleRegistry:
    """Module-level singleton, matching the `get_<x>()` pattern used across
    this codebase (`get_devocity()`, `get_library()`, `get_marketplace()`)."""
    global _registry
    if _registry is None:
        with _registry_lock:
            if _registry is None:
                _registry = RoleRegistry()
    return _registry
