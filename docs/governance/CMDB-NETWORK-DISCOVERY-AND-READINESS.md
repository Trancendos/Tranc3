# The CMDB's network, discovery and readiness layers

> **What this is.** The design behind `src/cmdb/{network,crossref,readiness,rbac,relations,discovery,routes}.py`,
> the four registers they generate, the view page at `docs/architecture/cmdb/index.html`,
> and the eight estate defects building them exposed. Everything here is derived
> and CI-checked; nothing is asserted.
>
> **Owner:** Platform Owner Trancendos · **Built:** 2026-12-07

---

## 1. What was missing, and what it cost

The CMDB held 19 workbook CSVs, 174 container CIs and 125 datastore CIs. It held
**no network dimension at all**. `02_service_inventory.csv` carried a health-check
path, `09_servers.csv` three rows, `13_load_balancers.csv` one. Nothing recorded
which port a Location answers on, which host rule reaches it, or whether two
things claimed the same number — and "which port is free?" is the question an
estate of ninety services is asked most often.

Six defects followed directly from that gap, each found by the register on its
first run rather than by anyone reading code:

| Defect | What it was | Consequence |
|---|---|---|
| Host port 8100 double-bound | `woodpecker-server` published `8100:8000`, `nexus-ws-rs` `8100:8004` | The host namespace is shared: the second to bind fails and the stack does not come up |
| `observatory:8040` in Prometheus | The Observatory answers on 8065; 8040 is `gateway-service`'s | The platform's **audit log** had its metrics and health scraped on a port nothing listens on |
| `cryptex:8039` | Cryptex is 8053; 8039 is `mlflow-service` | Blackbox probe permanently down |
| `triposr-worker:8051` | triposr is 8111; 8051 is `hive-service` | As above |
| `turings-hub-service:8035` | It is 8058; 8035 is `skills-benchmark-service` | As above |
| `vrar3d:8063`, `woodpecker-server:9000` | 8060 and 8000 respectively; 9000 is Woodpecker's gRPC port | As above |

All seven target lines are corrected and the cross-check now fails CI. The
important property of this class: **a wrong port in Prometheus does not fail
loudly.** The target is simply down, which is indistinguishable from the service
being down. Nobody was going to notice.

---

## 2. Three kinds of "already taken", because one test cries wolf

The owner's question was "if the same number is applied twice in the CMDB can we
get it to flag that is already taken?". Answering it with a single equality test
produces a register nobody trusts, and the first run proved it: naive grouping
reported **13 conflicting ports and 11 were not conflicts.** Grafana, Forgejo,
Outline, Cal.com, Langfuse and Gotenberg all listen on 3000; cAdvisor, Kestra,
KrakenD, Weaviate, Dozzle and both Dependency-Track containers all listen on
8080. Each sits in its own container network namespace, so none can collide.
Flagging them would have buried the two that were real.

So `src/cmdb/network.py` measures three classes separately:

* **Host conflicts** — two services publishing the same *host-side* port. One
  namespace, so the stack genuinely cannot start. **Ceiling zero, no exceptions
  file**, because no reason could make it acceptable.
* **Allocation conflicts** — two CIs claiming one number as their service port
  where at least one is built from this repository, i.e. the estate chose it.
  Needs a written reason in `config/estate/port_allocations.yaml` or CI fails.
  Two today, both accepted: 8004 (`nexus-ws-rs` is the Rust rewrite of
  `infinity-ws` and shares its container port deliberately) and 8065 (The
  Observatory's allocated port is also Mattermost's vendor default).
* **Shared vendor defaults** — the same number inside two pulled images whose
  port we did not choose. Recorded, never flagged.

A port has up to **five independent claimants** here — the entity register, the
compose publish, the Traefik target, the `PORT` env, and the Dockerfile `CMD`
— and they disagree for **32 of the 182 interfaces**. Each is recorded
separately and `authoritative_port` states which one wins and why. Dockerfile
`CMD --port` wins: `CLAUDE.md`'s routing-defects note records four services
misreported as unreachable because only the Python default was read.

`next_free_port()` is the other half — knowing 8065 is taken is only useful
beside knowing which number to use instead. It offered **8040** on its first run,
which `gateway-service` holds in two files compose does not see, so it now also
consults `monitoring/prometheus.yml`, the Ansible playbook and the Dimensionals
registry, and says plainly that it is a suggestion to verify.

---

## 3. Discovery: what ServiceNow does, and what can honestly be done here

ServiceNow Discovery probes a network — it sweeps IP ranges, connects to hosts,
runs credentialed patterns, and reconciles findings against the CMDB by
identification rules. **It needs a running estate.**

This estate is in its cloud-only phase: the Citadel host awaits repair funding
and the self-hosted stack is not up. A probe-based discovery here would return
nothing and report an empty estate — the worst possible answer, because it looks
like a clean result. `IMMUNE-SYSTEM.md`'s rule about sensors that cannot see
applies exactly.

So discovery reads **declarations**: compose, `api.py`, the worker directories,
the Prometheus targets, the persona profiles and the port registers. That is a
real and different kind of discovery, and it catches the drift this repository
actually accumulates — something added and never registered. The substitution is
stated rather than hidden.

**Measured 2026-12-13: 66 detections** — 35 `mounted-router`, 20 `compose-service`,
8 `undeployed-worker`, 2 `unmapped-persona`, 1 `unregistered-port`.

The first scan reported 32, with **zero** `compose-service` detections against a
comment in the code saying "most of these are real". Both numbers came from the
same estate: `_known_service_names()` added each inventory row's entire free-text
`Notes` field as though it were a service name, and `_mentions()` asked whether an
identity appeared anywhere *inside* one. A compose service merely described in some
unrelated row's note was therefore suppressed as already-known. Narrowed on
2026-12-13 to equality against two declared spellings of each row's ServiceName or
ServiceID — the row as written, and the row with a leading article and a trailing
parenthetical dropped, because the inventory names services by role ("The
Basement", "API Gateway (self-hosted worker)") where compose names them by
container (`basement`, `api-gateway`). Two auditable rules, not a similarity score:
`service_docpack_map.py` records that fuzzy matching against this CMDB was tried
and rejected after producing confirmed wrong matches.

| Kind | Count | What it means |
|---|---|---|
| `mounted-router` | 21 | Mounted in `api.py`, no service row — in-process Locations the CMDB cannot see |
| `undeployed-worker` | 8 | A buildable worker with **no compose service**: it cannot receive traffic |
| `unmapped-persona` | 2 | `vesper-nightingale`, `atlas-meridian` — already named in `CLAUDE.md`, ignored with that reason |
| `unregistered-port` | 1 | Allocated in an estate config file and claimed by nothing |

### 3.1 The finding worth acting on first: the Infinity segments are not deployed

Seven of the eight undeployed workers have Dockerfiles, are documented in
`CLAUDE.md`'s worker map **with ports**, and have no
`docker-compose.production.yml` service at all:

| Worker | Documented port | Compose service |
|---|---|---|
| `infinity-portal-service` | 8042 | none |
| `infinity-one-service` | 8043 | none |
| `infinity-admin-service` | 8044 | none |
| `infinity-shards-service` | 8045 | none |
| `infinity-bridge-service` | 8070 | none |
| `gateway-service` | 8040 | none |
| `dimensional-nexus-service` | 8050 | none |

Five of those seven are the **Infinity segments** — Portal, One, Admin, Shards,
Bridge. They exist, they build, and they are not deployed. This matters beyond
tidiness: the Infinity Shards service owns the power-up catalogue the CMDB now
links to, so the per-entity grant endpoints are documented and unreachable.

Adding seven services to the production compose file is a deployment-topology
decision, not a register fix, so it is recorded here rather than done.

### 3.2 Why "new" needs memory, and why ignores need reasons

"New detections" is a claim about time, and a scan with no memory cannot make
it — every run would report everything as new. `config/estate/discovery_state.json`
records each detection's first-seen and last-seen run, so **new** means "absent
from the previous scan", **standing** means seen before and unreconciled, and
**closed** means it stopped appearing.

Only `scripts/cmdb_discovery.py --record` advances the state. A check that
advances its own baseline can never fail twice.

`--check` deliberately **does not fail on a new detection**. Discovery finding
something is discovery working, and a gate that goes red every time it works
gets turned off. It fails on a stale report, and on an ignore entry matching
nothing — a stale decision in an ignore file silently widens itself when that id
comes back around.

An ignore with no written reason is dropped by the loader. The Backlog Routing
Register's rule, applied here: an undecided item stays in the queue rather than
being assigned away by judgement.

---

## 4. The colour contract, and the clause that contradicts itself

The owner asked: *"flag AI's and Locations that are fully filled in within the
CMDB as red, and if it's all Completed and ready to go live Make it have an gold
border with green inside."*

Those two clauses cannot both hold — "fully filled in" cannot be red while "all
Completed" is gold-on-green. The reading taken, stated on the page itself so it
can be overruled:

* **red** — the CMDB record is **not** fully filled in.
* **gold border, green fill** — fully filled in **and** ready to go live.
* **amber** — fully filled in, not yet ready.

The third colour is not an invention for its own sake. It is the commonest state
in this estate and the two-colour scheme has nowhere to put it: a Location can
have every CMDB field populated and still have no health check, no monitoring
target and no route. Green would claim a readiness that is not there; red would
claim an incomplete record that is complete. Both are lies.

### 4.1 Completeness and readiness are separate predicates, and neither is a score

`scripts/build_solution_packs.py`'s `readiness()` scores **presence**: status ✅
+3, path exists +2, three Python files +2, a compose service +2, one test +1.
That is the same shape as the defect `scripts/vulnerability_census.py` documents
— `security_score.py` reported 100% while 31 vulnerabilities were open. A
Location with a directory, three files and a compose entry scores 10/10 and may
answer nothing.

So nothing in `src/cmdb/readiness.py` scores. Each property is a named
yes/no/unknown with a source; a Location is complete only when **every**
completeness property holds and ready only when **every** readiness property
holds; and an `unknown` is counted apart from a `yes`, never as one.

**Measured 2026-12-07:**

| | Locations | AI role records |
|---|---|---|
| Complete and ready (gold/green) | 6 | 29 |
| Complete, not ready (amber) | 15 | 63 |
| Incomplete record (red) | 22 | 0 |

The commonest blockers, in order: `monitoring_target` (28 Locations),
`environment_declared` (22), `deployed_from_this_repo` (10),
`healthcheck_declared` (9), `addressable` (8).

---

## 5. What was completed, not just measured

| Gap | Before | After |
|---|---|---|
| Locations with no CMDB service row | 3 (API Marketplace, Think Tank, The Citadel) | **0** |
| Locations the conformance report counted as documented | 34 of 43 | **43 of 43** |
| Locations whose environment is fully declared | 8 | **21** |
| Locations complete on all five conformance properties | 6 | **21** |
| Doc-pack directories not reachable by the canonical slug | 3 | **0** |
| Host port conflicts | 1 | **0** |
| Prometheus targets naming another service's port | 7 lines / 6 services | **0** |

Three of these deserve their own note.

**The three missing service rows** were already named by `scripts/pid_coverage.py`
and had been for months. They are the awkward ones — two in-process routers and
the platform itself — which is why nobody added them. Each now has a row with
`DeploymentID` **deliberately blank** rather than a fabricated commit hash, and
`MonitoringEnabled` measured against `prometheus.yml` rather than assumed. The
Citadel's ServiceID is `SRV-CITADEL-PLATFORM-001` and not `SRV-CITADEL-001`,
because the latter differs from the server ID `SRV-CITADEL-01` by one character
and the two registers would be read for each other.

**The documentation gap was a slug bug, not missing documents.** All 43 doc packs
existed. `src/domain/conformance.py` found them with `src.domain.model._snake`,
a CamelCase-to-snake_case converter right for a database table name and wrong
for a directory: `DocUtari` → `doc-utari`, `TateKing` → `tate-king`, `VRAR3D` →
`vrar3-d`. Seven Locations read as undocumented while sitting on disk. It now
uses the same `pack_slug` the solution packs and the Backlog Routing Register
share. Separately, three directories genuinely did not match that slug and were
renamed — including `the-dutchy`, named after the **Lead AI**, a survivor of the
Location/Lead-AI inversion the owner corrected on 2026-07-31. Its pack's own
header still read `Entity: The Dutchy` and quoted the superseded `CLAUDE.md`
note; corrected, with the history kept rather than erased.

**`ALLOWED_ORIGINS` was the estate's single most undeclared variable.** 91 Python
files read it, compose already treats it as the fallback for `CORS_ORIGINS` in
three places, and `.env.example` declared only `CORS_ORIGINS`. 30 of 43 Locations
therefore counted as having an undeclared environment, and an operator reading
the example file could not learn the variable existed.

---

## 6. Role-based validation: why the answer is a chain, not a verdict

"Can this AI act at this Location?" has five independent answers in five places
and no one of them is the answer. `src/cmdb/rbac.py` walks all five in order and
returns the whole chain, because the useful output is not "denied" — it is
**which link broke**.

1. Is the AI one of the 47? (`src/entities/platform.py`)
2. Does the Location have that seat, and who was it designed for? (57 seats
   across the 43 Locations plus one PlatformRole; 5 carry an **external**
   mandate; 13 are non-primary)
3. Who holds it *now*? (`src/roles/registry.py`, SQLite, mutable at runtime —
   the seed and the live state diverge the moment an operator reassigns)
4. Does the tier resolve? (Trance-One / T2ance / Tranc3)
5. Is the seat a declared module role, and does row-level security grant it
   anything? (`src/domain/model.py`)

**Measured across all 57 seats:** 3 complete chains, 0 denials, 54 indeterminate
— all 54 at the same link, `row_level_security_grant`, because the domain model
holds 5 entities across 3 of the 43 modules. That is a **roadmap fact, not 54
permission defects**, and the code says so: a module the model has not reached
reports `unknown`, while a modelled module whose seat no rule names reports
`deny`. Collapsing the two would have filed 40 roadmap items as 40 defects.

Two guards against false positives are worth naming, because each briefly
produced one:

* `_access_rules_for` matched only Job Description titles at first, and the real
  rules use generic slots (`*`, `Location seat`, `The Citadel seat`). Every
  existing rule read as absent.
* `Dimensionals` is a `PlatformRole` — a named responsibility that is
  deliberately **not** a Location, because forcing it into the 43-entity
  registry "would corrupt the entity model to solve an ownership problem". It
  was this check's single denied seat until that was accounted for. **A guard
  whose one finding is a design decision teaches people to ignore it.**

This is a diagnostic surface, not an enforcement point. `src/auth/` and the
generated policies decide what may happen. A register that can take the platform
down stops being consulted.

---

## 7. Standing, not reputation — and cohort-relative on purpose

The owner's framing: *"say on Dorris's profile that the mad hatter might be
lower reputation then some of the others as such... helps with there personally
development."*

A single reputation number would be wrong here in a specific, predictable way,
and **The Mad Hatter is the clearest case of it**. `CLAUDE.md` is explicit that
The Chaos Party's split exists because "a chaos agent seeks variance and an
acceptance agent requires none". The Mad Hatter runs adversarial testing — fault
injection, chaos, boundary abuse. Any score built from stability, predictability
or green-build signals ranks it last for doing exactly the job it was created
for, and the estate would then "develop" it towards being worse at that job.

Three rules, enforced in code rather than stated:

1. **No single number.** Standing is a list of named components, each with its
   own state, source and — where a `no` is actionable — a next action.
2. **Cohort-relative.** A component count is reported only beside its cohort's
   own, where a cohort is the same orchestration tier and the same function
   class. `adversarial` is a function class precisely so that chaos work is
   compared with chaos work.
3. **Evidence only.** Every component is read from a register. There is
   deliberately no field to type an opinion into: "lower reputation" has to be
   something the estate can show, or it does not belong in a CMDB.

What that produces for the owner's own example:

| AI | Cohort | Components met | Cohort median | Reading |
|---|---|---|---|---|
| The Mad Hatter | `Tranc3/adversarial` | 4 of 8 | 4 | **Typical for its kind**, not deficient |
| Dorris Fontaine | `T2ance/general` | 6 of 8 | 5 | Above its cohort median |

Had the cohort been dropped, the same two numbers would have read as "The Mad
Hatter is worse than Dorris". With it, the honest sentence is that The Mad
Hatter sits exactly at the middle of the five AIs doing adversarial work, and
its shortfalls — no monitoring target, no specialized variant, its Location not
ready — are its **Location's** shortfalls, not its own.

`specialized_model_variant` is a shortfall for 45 of 47 AIs and carries **no**
next action on purpose: most AIs run the base tier and should. A variant is
earned through the governed advancement pipeline, not awarded to raise a count.

Relationships are derived the same way — 242 edges across 47 AIs: `serves`,
`oversees`, `co_leads_with`, `reports_to`, `staffs`, and
`shares_persona_file_with`, which is deliberate for the Porter family and a
defect anywhere it was not chosen.

---

## 8. "Smart, adaptive, proactive, modular" — what that means here, and what it does not

The owner asked for the CMDB to be "smart logical intelligent adaptive proactive
automated... with modular and nano service design strategies". Taken literally
that invites a pile of machinery; taken usefully it names five properties, and
each one is a design decision with a cost:

**Derived, never typed.** Every value in every register is read from compose,
`api.py`, the entity register, the workbook, the Dockerfiles or the persona
profiles. `CONTAINER-JURISDICTION.md` already records the alternative: "a
register nobody regenerates describes the estate it was written for". This is
the whole of what "automated" should mean for a CMDB — not that it acts, but
that it cannot go stale without CI saying so.

**Proactive means scheduled sweeps, not alerts.** `rbac.audit()` walks all 57
seats without waiting for a complaint; discovery scans the whole estate rather
than the diff. Both are read-only and neither pages anyone. The estate already
learned this lesson once in `verdict-sweep.yml`: what you watch is the passage
of time, and the thing being watched does not move.

**Adaptive means the ratchets and the reasoned exception files**, not learned
behaviour: `config/estate/port_allocations.yaml` and
`config/estate/discovery_ignore.yaml` let a human record a decision the checker
must then respect, so the guard adapts to the estate instead of being bypassed.
`check_workflow_drift.py`'s `ACCEPTED_DIVERGENCES` is the same pattern, for the
same reason: a guard with no way to say "no, this is fine" gets turned off
rather than satisfied.

**Modular, and deliberately not a nanoservice.** Each register is one module
with one job and an explicit "cannot measure" exception
(`CannotEnumerateNetwork`, `CannotBuildCrossReference`, `CannotAssessReadiness`,
`CannotValidateRoles`, `CannotAssessStanding`, `CannotDiscover`,
`CannotReadMonitoring`), so a caller can never mistake unavailable for empty.
They compose: `crossref` reads `network`, `readiness` reads both, `relations`
reads all three.

The read surface is a **router mounted in the main app**, not a standalone
worker, and that is the one place this design departs from the estate's usual
shape. The reason is concrete: these modules read the repository's own files, so
a separate container would need them mounted in — and `CLAUDE.md` records four
rounds of the opposite mistake, a `src/<thing>/` router and a
`workers/<thing>/` worker both claiming one Location with the dead one left
mounted. A nanoservice that cannot see the files it describes is a nanoservice
that describes nothing.

**What is deliberately NOT built.** No scoring. No anomaly detection over
registers that change a few times a week. No auto-remediation: `src/immune/`'s
antibodies already establish that automated fixes are proposed as a diff and
never applied, and a CMDB that edits compose to resolve a port conflict is a
CMDB that can take the estate down.

---

## 9. Where to look

| Thing | Path |
|---|---|
| Network register | `docs/architecture/ea-workbook/20_network.csv` |
| Cross-reference (Location side) | `docs/architecture/ea-workbook/21_cross_references.csv` |
| AI registry (AI side) | `docs/architecture/ea-workbook/22_ai_registry.csv` |
| The view page | `docs/architecture/cmdb/index.html` |
| Readiness / relations / RBAC / discovery | `docs/architecture/cmdb/*.json` |
| Accepted port conflicts | `config/estate/port_allocations.yaml` |
| Ignored detections | `config/estate/discovery_ignore.yaml` |
| Discovery baseline | `config/estate/discovery_state.json` |
| Runtime surface | `/cmdb/*` — `src/cmdb/routes.py` |
| Tests | `tests/test_cmdb_network_and_readiness.py` |

Regenerate all of it:

```bash
python3 scripts/build_cmdb_network.py
python3 scripts/build_cmdb_crossref.py
python3 scripts/cmdb_discovery.py --record
python3 scripts/build_cmdb_view.py
```

Each takes `--check` and runs in `ci.yml`'s Service Topology job.

---

## 10. Open, and owed to the owner

1. **The seven undeployed workers, five of them Infinity segments.** Documented
   with ports, buildable, no compose service. A deployment-topology decision.
2. **ChronosSphere / ArcStream is one Location, not two.** `src/entities/platform.py`
   has had a single `"ChronosSphere / ArcStream"` entity (`PID-CHR`,
   `AID-CHR-01`, Chronos, port 8021, `workers/cron-service/`) throughout, and
   two files special-case the slash in its name. Splitting it would make the 43
   a 44 — a platform-level change, not a register fix, and the number 43 is
   asserted in `CLAUDE.md`, `PLATFORM_ENTITIES.md` and a dozen checkers.
3. **The domain model reaches 3 of 43 modules.** Until it grows, 54 of 57 seats
   report `indeterminate` on row-level security. That is honest and it is also
   the single biggest gap in answering "can this AI do this".
4. **22 Locations are red on `environment_declared` alone.** The variables are
   per-Location and mostly single-use; declaring them in `.env.example` is
   mechanical work with a measurable result — `ALLOWED_ORIGINS` alone moved 13
   Locations.
5. **28 Locations have no Prometheus target.** The commonest readiness blocker
   by a distance, and the cheapest to close.

## Verified but not fixed

Four automated reviewers read this work on 2026-12-12 and between them raised
around twenty findings. The ones that were real were fixed in place and are
described above where they belong. These were checked against the code, found
to be real, and deliberately left — each needs a decision rather than a patch,
and a finding recorded here is one a reader can act on, where a finding fixed
badly is one nobody looks at again.

| What | Where | Why it is left |
|---|---|---|
| `diagnose()` returns the same verdict for `read` and `delete` | `src/cmdb/rbac.py` — `_access_rules_for()` drops `AccessRule.access` | `src/domain/ddl.py::rls_ddl()` deliberately emits SELECT/UPDATE policies and no DELETE policy for some seats, so the generated policy really does distinguish the two and this really does not. Fixing it means deciding what a request for an unmodelled action should return — `deny` reads as "forbidden" when the truth is "not modelled", and 40 of 43 modules are unmodelled, so the wrong choice turns a roadmap fact into 54 fabricated denials. |
| Is a tier *suitable* for a seat | `src/cmdb/rbac.py` — `_TIER_RANK` is a membership test | Withdrawn in code rather than guessed at. `CLAUDE.md` records Norman Hawkins correctly holding The Observatory's Lead AI seat and The Spark's Prime seat, so a Prime in a Lead-AI column is sometimes the design and sometimes the bug. The estate has not written the rule that separates them. |
| `/cmdb/permissions/audit` can report a superseded holder | `src/cmdb/routes.py` — `_cache_key()` watches five repository files, not the SQLite role registry | Real: reassigning through `/roles` leaves the cached audit stale until a file changes, so `/cmdb/permissions` can diagnose the new holder while the audit still names the old one. The fix is either to stop caching the live audit with the static registers or to invalidate on a registry revision, and the registry has no revision counter to watch yet. |
| "could not read" renders as "none" in two CSV columns | `src/cmdb/crossref.py` — `_seats_for` returns `[]` on any failure, and `build_cmdb_crossref.py` joins both `seats` and `power_ups_available` with no UNKNOWN sentinel | The module's own docstring promises the opposite for power-ups. Narrow in practice — `build()` has already imported `platform.py` by then, so only a bug inside `get_seats` reaches it — but it is the `unknown`-as-`no` collapse this estate forbids, in the estate's own code. |
| Distinct AIs share one `AIRefID` | `docs/architecture/ea-workbook/22_ai_registry.csv` | Ann Porter and Clarence Porter are separate AIs with separate agent pairs, and both resolve to `the-porter-family.json` by design. Sharing a *profile* is correct; sharing a *reference identity* means a join keyed on `AIRefID` cannot tell them apart. Needs a per-AI identity scheme, which is a registry decision. |
| `--check` ignores a stale ignore reason | `scripts/cmdb_discovery.py` — `_STABLE` omits `disposition` and `ignore_reason` | Deliberate as far as it goes: those fields are time-dependent, which is why comparing them made `--check` fail immediately after `--record`. But editing an ignore's written reason now passes silently, and the reason is the whole point of the file. |
| One good scrape masks a bad one | `src/cmdb/network.py` — the Prometheus check accepts a service when *any* scraped port is known | A host with both a correct and an incorrect target port reports clean for both. This is the same shape as the defect that had `observatory:8040` scraped where nothing listens, so it matters; validating each target separately needs a list of each service's legitimate metrics ports, which does not exist yet. |
