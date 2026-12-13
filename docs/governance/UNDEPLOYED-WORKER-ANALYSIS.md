# The seven built-but-undeployed workers: what they are, what is wrong, what to merge

> **Why this exists.** `src/cmdb/discovery.py`'s first scan found seven workers with
> a Dockerfile, a documented port in `CLAUDE.md`'s worker map, and **no
> `docker-compose.production.yml` service at all**. They cannot receive traffic.
> This is the analysis the owner asked for: can they be improved, what flags are
> there, and can their abilities be associated or merged with existing workers,
> bots or routers.
>
> Everything below is measured from the source. **Measured 2026-12-07.**

---

## 1. They are not abandoned stubs. That was the first thing to check, and it was wrong.

The hypothesis going in was "half-finished experiments". Three of the seven turn
out to be **the best-structured services in the estate** — the Phase 25+ modular
layout (`config.py` / `database.py` / `models.py` / `service.py` / `router.py` /
`main.py`) with a `worker.py` kept only as a backwards-compatibility shim so
`uvicorn worker:app` still resolves. Most deployed workers are a single
`worker.py`.

| Worker | Port | Impl lines | Test files | Test lines | Structure |
|---|---|---|---|---|---|
| `infinity-admin-service` | 8044 | 2,035 | 3 | 399 | modular |
| `gateway-service` | 8040 | 1,616 | 4 | 698 | modular |
| `infinity-portal-service` | 8042 | 1,361 | 4 | 570 | modular |
| `infinity-one-service` | 8043 | 1,008 | 0 | 0 | single file |
| `infinity-shards-service` | 8045 | 674 | 0 | 0 | single file |
| `infinity-bridge-service` | 8070 | 268 | 0 | 0 | single file |
| `dimensional-nexus-service` | 8050 | 229 | 0 | 0 | wrapper |
| **Total** | | **7,191** | **11** | **1,667** | |

**7,191 lines of implementation and 1,667 lines of tests are built and not
running.** That is the headline. The question is not "should we finish these" but
"why is finished work not deployed".

---

## 2. Flags, in severity order

### 2.1 `infinity-one-service` — 1,008 lines of identity CRUD with no authentication and no tests

`POST /one/identities` creates an identity record. `DELETE
/one/identities/{user_id}` removes one. `GET /one/resolve/{identifier}` resolves
any identifier — username, email, device — to a person. **None of the thirteen
routes has a `Depends()` guard, a `Header` check, or an `INTERNAL_SECRET`
comparison.** The only match for "secret" in the file is `jwt_secret=JWT_SECRET`
being passed to a helper.

Every deployed worker that writes does gate itself —
`workers/ice-box-service/` is typical:

```python
from Dimensionals.service_auth_fastapi import guard_internal_secret
INTERNAL_SECRET = os.getenv("INTERNAL_SECRET", "")
def _require_internal_auth(x_internal_secret: str = Header(default="")) -> None:
    """Gate the quarantine-release write behind INTERNAL_SECRET. Fails closed."""
```

So the pattern exists, is shared, and this service does not use it. **Deploying
it as it stands would put an unauthenticated identity-resolution endpoint on the
estate.** That alone is reason enough that "just add it to compose" is the wrong
move.

### 2.2 `gateway-service` — real RBAC/ABAC, but an anonymous fallback rather than a refusal

This one is more subtle and the first reading of it was wrong. It **does** have
access control: it imports `ABACEngine` and `RBACEngine` from
`Dimensionals.infinity`, and every route calls `check_rbac(request, endpoint,
method)` explicitly rather than through a dependency.

The flag is `service.py:237`:

```python
return user or {"sub": "anonymous", "tier": "human", "role": "user", "is_active": False}
```

An unauthenticated request does not become a refusal — it becomes a `user`-role
anonymous principal, and whether anything is denied then depends entirely on
`RBACEngine`'s default policy. That is a fail-*open* shape in a service whose job
is proxying to upstreams. `is_active: False` suggests the author intended it to
be caught downstream; nothing in `check_rbac` reads that field.

### 2.3 `infinity-portal-service` — login, register and logout with no gate of its own

`POST /portal/login`, `POST /portal/register`, `POST /portal/logout`,
`POST /gate/route`. No `Depends()`, no header check. It delegates to
`call_auth_service()`, so credentials are verified *somewhere* — by
`infinity-auth` — but `/gate/route` decides where a user is sent, and nothing
proves the caller is the portal.

### 2.4 Four of seven have zero tests

`infinity-one-service` (1,008 lines), `infinity-shards-service` (674),
`infinity-bridge-service` (268), `dimensional-nexus-service` (229). The three
with tests have 1,667 lines of them, so the estate knows how to test a worker;
these four were not given the chance.

### 2.5 `dimensional-nexus-service` is a launcher, not a service

229 lines, one route (`/health`), and its real content is three imports:

```python
from Dimensionals.nexus.nexus_core import (...)
from Dimensionals.service_auth import check_internal_secret
```

Judging it on size would be wrong — the implementation lives in the shared core
and this is the thin standalone entry point for it. It is also the only one of
the seven whose own header documents a **three-bridge architecture**:

> Bridge 1 — InfinityBridge: user context / human traffic
> Bridge 2 — The Nexus (this): AI, Agent and Bot movement
> Bridge 3 — The HIVE: data movement and swarm coordination

That matters for §3, because it means `infinity-bridge-service` and
`dimensional-nexus-service` are **not duplicates of each other**. They are two
deliberate bridges carrying different traffic.

---

## 3. Can their abilities be merged or associated? One case at a time.

The instinct with seven undeployed services is to consolidate. Measured, the
answer differs per service, and in two cases consolidation would destroy a real
distinction.

### 3.1 The identity family: four services, four different jobs — do NOT merge, but DO share a key

This looked like the clearest duplication in the estate. It is not. Measured route
surfaces:

| Service | Port | Status | Routes | What it actually owns |
|---|---|---|---|---|
| `infinity-auth` | 8005 | deployed | 15 | OAuth2/OIDC issuer: register, login, refresh, MFA, `.well-known/openid-configuration`, JWKS, authorize, token |
| `users-service` | 8006 | deployed | 13 | Account administration: lock/unlock, roles, password reset, admin bulk deactivate |
| `identity-service` | 8015 | deployed | 11 | Federated identity linkage: `by-provider/{provider}/{provider_id}`, verify/unverify |
| `infinity-one-service` | 8043 | **not deployed** | 13 | One person across apps and devices: `/one/identities/{user_id}/apps`, `/devices`, `/one/resolve/{identifier}` |

Authentication, account administration, external-provider linkage and
cross-app single identity are four distinct concerns. Collapsing them produces
the monolith the estate has spent four duplication sweeps undoing.

**What is genuinely wrong is subtler and worse:** all four key on a user, and
nothing guarantees they key on the *same* user. `identity-service` has
`by-user/{user_id}`, `users-service` has `/users/{user_id}`, `infinity-one-service`
has `/one/identities/{user_id}` — three independent SQLite databases with a
`user_id` column and no declared authority over what a `user_id` is.

> **Recommendation.** Not a merge: a declared owner of the user key.
> `infinity-auth`'s `sub` claim is the only identifier the estate already issues
> cryptographically, so it should be the authority, and the other three should
> record that they are foreign keys onto it. That is a contract and a conformance
> check, not a code merge — and it is the kind of thing
> `docs/architecture/conformance.json` already checks for other properties.

### 3.2 `gateway-service` → this is the self-hosted replacement CLAUDE.md already says is needed

`CLAUDE.md` lists `cloudflare/trancendos-api-gateway` under "Legacy Cloudflare
Workers (being decommissioned)" with the note *"migrating to Traefik"*. But
Traefik is a reverse proxy: it does TLS, routing and rate limiting. It does not
do RBAC/ABAC per endpoint, response caching, an access audit trail, or an
aggregated `/api/overview` across vault, topology, model-router, workflow,
benchmark and langchain — all of which `gateway-service` has, in 1,616 lines with
698 lines of tests.

> **Recommendation.** `gateway-service` is not a candidate for merging into
> something else — it is the missing half of a migration the documentation
> already describes as underway. Traefik keeps TLS and routing; `gateway-service`
> takes the policy and aggregation layer the CF Worker held. Fix §2.2 first.

### 3.3 `infinity-bridge-service` + `dimensional-nexus-service` → associate, do not merge

Both are bridges in the same three-bridge model, and The HIVE is the third. The
temptation is to fold the 268-line bridge into the 229-line nexus launcher and
call it one service. That would merge **human traffic** with **AI/Agent/Bot
traffic**, which is exactly the distinction the architecture draws.

There is also a live overlap worth naming: `workers/infinity-ws/` (The Nexus,
port 8004, 526 lines, **deployed**) and `dimensional-nexus-service` (8050, **not
deployed**) are both The Nexus. One is the WebSocket hub; the other wraps
`Dimensionals/nexus/nexus_core` with causal ordering, tier-aware access and
health aggregation. `CLAUDE.md` records four rounds of exactly this shape — a
`src/<thing>/` router and a `workers/<thing>/` worker both claiming one Location,
with the dead one left mounted.

> **Recommendation.** Decide which of `infinity-ws` and `dimensional-nexus-service`
> is The Nexus's service, and record the other as its transport or retire it. Then
> associate the three bridges explicitly in `src/entities/platform.py` so the
> model is in the register rather than in one worker's docstring.

### 3.4 `infinity-shards-service` → no merge candidate, and the CMDB now depends on it

The power-up catalogue. Nothing else in the estate offers pluggable capability
modules, and `docs/architecture/ea-workbook/21_cross_references.csv` now links
every Location's `PowerUpsAPI` and `PowerRatingAPI` at it. **The CMDB documents
endpoints that are unreachable.** It is also the only one of the seven with an
auth guard and no tests, which is an odd pairing.

> **Recommendation.** Highest deploy priority of the seven, because something
> else now points at it. Add tests first — 674 lines, 8 shards, 6 routes is a
> small surface to cover.

### 3.5 `infinity-admin-service` → check against `config-service` before anything

2,035 lines: `/admin/config`, `/admin/features`, `/admin/primes`,
`/admin/pillars`. `config-service` (8024) is deployed and is described as
"Central configuration". `/admin/primes` and `/admin/pillars` read the entity
model, which `src/entities/platform.py` owns and `/roles` already exposes.

> **Recommendation.** The feature-flag and config halves are a real overlap with
> `config-service` and need comparing route by route before either is deployed
> alongside the other. The primes/pillars half is a read view over the entity
> register and should call `/roles` and the new `/cmdb` rather than hold its own
> copy — a third place storing which AI leads which Location is how the
> Imfy/Norman Hawkins inversion survived for four months.

### 3.6 Bots: no merge, and here is why

The estate's 12 bot types (`tranc3-bots/bots/types.py`) are GENERATE, EMBED,
EMOTION, TOKENIZE, CONSCIOUSNESS, PERSONALITY, PREDICT, CODE, MEMORY, MONITOR,
SEARCH, SUMMARISE — seven inference proxies and five utilities, all drained from
a Redis queue. They are **task executors**: give one a payload, get a result.

All seven undeployed workers are **stateful request/response services** with their
own SQLite and their own HTTP surface. There is one genuine association, and it
is not a merge: the MONITOR bot and `gateway-service`'s `/api/overview` ask the
same question of the estate, and the bot could consume the gateway's aggregate
rather than fetching the same upstreams itself.

> **Recommendation.** No worker/bot merges. One association: point the MONITOR
> bot at `gateway-service`'s aggregation endpoint once that service is deployed,
> so the estate has one answer to "how is everything doing" rather than two
> that can disagree.

---

## 4. What to do, in order

| # | Action | Why it is first |
|---|---|---|
| 1 | Add an `INTERNAL_SECRET` guard to `infinity-one-service`'s thirteen routes | It is the one that must not be deployed as-is |
| 2 | Change `gateway-service`'s anonymous fallback to a refusal | Fail-open in a proxy |
| 3 | Write tests for `infinity-shards-service` and deploy it | The CMDB already links to its endpoints |
| 4 | Declare `infinity-auth`'s `sub` as the authority for `user_id` and check it | Three databases, one key, no owner |
| 5 | Compare `infinity-admin-service` with `config-service` route by route | Decide before deploying, not after |
| 6 | Decide which of `infinity-ws` / `dimensional-nexus-service` is The Nexus | The estate's recurring defect shape |
| 7 | Deploy `gateway-service` as the policy half of the CF gateway migration | Finishes a migration already documented as underway |
| 8 | Deploy `infinity-portal-service` behind a gate | Lowest risk once 1–2 are done |

Steps 1–2 are code changes of a few lines each. Steps 4–6 are decisions, not
code, and each closes a class of defect the estate has already hit.

---

## 5. What this says about the estate, not just these seven

Seven services, 7,191 lines, 1,667 lines of tests, three of them better
structured than anything deployed — and nothing in CI noticed they were not
running until a register was built that compared the repository with compose.
`scripts/cmdb_discovery.py` now reports them on every run, and the report is
checked in.

The second-order finding is the one worth keeping: **the estate's gap is not
unfinished code, it is unrouted code.** Four duplication sweeps removed routers
that were mounted and dead. This is the mirror image — services that are alive
and unmounted — and it had no detector at all.
