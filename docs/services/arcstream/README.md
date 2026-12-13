# Service Doc-Pack — ArcStream

| Field | Value |
|---|---|
| **ServiceID (CMDB)** | `SRV-ARCSTREAM-001` |
| **Entity** | ArcStream (`PID-ARC`) |
| **Lead AI** | Chronos (`AID-ARC-01`) |
| **Prime** | Trancendos |
| **Pillar** | DevOps |
| **Job Description** | Head of Temporal Debugging & Timeline Analysis |
| **Status** | 📋 Planned — **no implementation exists** |
| **Foundation** | none yet; no worker, no router, no compose service, no port |

> **Truthfulness header.** This pack is **Planned tier** and says so in the only
> way that matters: there is no code. `src/entities/platform.py` records ArcStream
> with no `worker_port` and no `worker_path`, deliberately, so
> `docs/architecture/ea-workbook/20_network.csv` records it as not deployed and
> `src/cmdb/readiness.py` colours it red. A port here would be a claim the estate
> cannot answer. Every statement below is either a fact about the register or is
> labelled as a design intention.

---

## 1. Why ArcStream exists separately

ArcStream and ChronosSphere were one entity, `ChronosSphere / ArcStream`, from
the entity registry's first version until **2026-12-12**, when the owner split
them: *"ArcStream and ChronosSphere are 2 separate locations so they'll need
splitting they are both managed by chronos though."* The platform therefore has
**44 Locations**, not 43, and Chronos is Lead AI of two of them — which is not
new in kind. Rocking Ricki leads three (The Lighthouse, The Warp Tunnel, Warp
Radio), Voxx two, Trancendos two.

The split follows a line the combined entity had already drawn in its own
fields. It listed two abilities, and they are different jobs:

| Ability as written | Goes to | Why |
|---|---|---|
| "Temporal Task Prioritization: Shifts task queues by deadlines." | **ChronosSphere** | Work that has not happened yet — queues, cron, calendars, deadlines |
| "Temporal Debugging: 'Rewinds' states to pinpoint failure." | **ArcStream** | Work that has already happened — timelines, replay, rollback |

One schedules the future, the other reads the past. `workers/cron-service/`
implements the first and nothing in it rewinds anything, so the worker, the
port and the existing IDs stayed with ChronosSphere.

## 2. What ArcStream is for — DESIGN INTENTION

Temporal debugging: reconstruct the sequence of states that produced a failure,
render it as a timeline, and replay from a chosen point. Where The Observatory
answers *what happened* as an audit record, ArcStream answers *in what order,
and what would have happened otherwise*.

Its agents and bots in the register divide along the same line:

| Entity | Role | Origin |
|---|---|---|
| The Time-Weaver (Agent Alpha) | Turns timeline parameters into interactive Gantt views | from the combined entity |
| The Cartographer of Currents (Agent Beta) | Traces one failure back through the states that produced it | **new at the split** |
| Tock-Bot | Evaluates run times, flags processes over temporal parameters | from the combined entity |
| Pendulum-Bot | Manages state changes, supports rollbacks | from the combined entity |
| Eddy-Bot | Spots where a sequence doubles back — what a retry loop looks like | **new at the split** |
| Delta-Bot | Reports what changed between two timeline points, and nothing that did not | **new at the split** |

The three marked **new** exist because `LocationEntity` requires two agents and
four bots and ArcStream inherited one agent and two bots. They follow the
established naming (river and current, against ChronosSphere's horology) and
are the owner's to rename.

## 3. What would have to be true for this to be built — DESIGN INTENTION

Nothing here is a commitment; it is the shape of the problem.

1. **A state record to replay from.** Replay needs ordered state, and the estate
   has three candidates and no decision between them: The Observatory's audit
   log, `src/event_bus/`'s SQLite persistence, and
   `Dimensionals/nexus/nexus_core`'s causal ordering with vector clocks. The
   third is the only one that already carries ordering strong enough to
   reconstruct a sequence, and it sits in a worker that is **not deployed**
   (`dimensional-nexus-service` — see
   `docs/governance/UNDEPLOYED-WORKER-ANALYSIS.md`).
2. **A boundary against The Observatory.** An audit log that also replays is an
   audit log that can be asked to lie about itself. The split between recording
   and reconstructing should be a service boundary, not a flag.
3. **No new port until there is code.** The estate's recurring defect is a
   Location recorded as reachable that answers nothing;
   `scripts/build_cmdb_network.py` exists to catch it. ArcStream gets a port
   when something binds one.

## 4. Where it is recorded

| Register | Entry |
|---|---|
| `src/entities/platform.py` | `ArcStream`, `PID-ARC`, `AID-ARC-01`, no port, no path |
| `docs/architecture/ea-workbook/02_service_inventory.csv` | `SRV-ARCSTREAM-001` |
| `docs/architecture/ea-workbook/20_network.csv` | not deployed, no service port |
| `docs/architecture/ea-workbook/21_cross_references.csv` | its Job Description seat and power-ups |
| `docs/solution-packs/arcstream.md` | generated architecture and acceptance criteria |
| `docs/architecture/cmdb/index.html` | **red** — incomplete record, which is correct |

## 5. Standards (STD)

- The Location is **ArcStream**, one word, no space, matching how the owner
  wrote it. The Lead AI is **Chronos**, shared with ChronosSphere.
- Do not reintroduce the combined name `ChronosSphere / ArcStream`. It survives
  only in the split note in `src/entities/platform.py` and in this pack's
  history, as a record of what was corrected.
- ArcStream is **Planned** until something binds a port. Any document that
  describes it as live is wrong, and `scripts/build_cmdb_network.py --check`
  will disagree with it.
