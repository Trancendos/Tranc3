# Where the CMDB sits against the market, and the one axis nobody else is on

> **What this is.** Research into the companies selling what Trancendos' CMDB,
> discovery and AI registers now do: who they are, who owns them, what they
> actually ship, and what of it is worth taking, changing or deliberately not
> copying.
>
> **Source quality, stated first.** Nearly every comparison page in this space
> is written by a vendor in it — Virima publishes several of the "top CMDB
> tools" rankings it appears in, and Pillar Security's "best AI governance
> platforms" recommends Pillar. `EXTERNAL-ASSESSMENT-REVIEW.md` sets this
> estate's rule for externally generated material: **act on the findings and
> ignore the aggregates.** So the corporate facts below are from primary
> sources (SEC filings, company press releases) and the capability claims are
> marked directional. Prices in particular disagree across sources by 2–3× and
> none is quoted here as fact.
>
> **Researched 2026-12-12.**

---

## 1. Three markets, and Trancendos is in all three

The estate's registers do not map onto one product category. They land in
three, and the competitive position is different in each.

| What we built | The market it lands in | Who leads it |
|---|---|---|
| `20_network.csv`, `src/cmdb/discovery.py`, the EA workbook | **CMDB and IT discovery** | ServiceNow, Device42/Freshworks, BMC Helix, OpenText |
| `docs/architecture/cmdb/index.html`, readiness colours, solution packs | **Internal developer portal** | Backstage, Port, Cortex, OpsLevel |
| `21_cross_references.csv`, `22_ai_registry.csv`, `src/cmdb/{rbac,relations}.py` | **AI agent registry and governance** | Microsoft Agent 365, AWS Bedrock AgentCore, Credo AI, SailPoint |

The third is the interesting one and §4 is about it.

---

## 2. CMDB and discovery: a consolidating market

### Who owns whom — primary sources

| Company | Status | Evidence |
|---|---|---|
| **Device42** | Owned by **Freshworks** | Freshworks announced the agreement 2024-04-30 and completed the acquisition 2024-06-06, for **$230M** cash-free/debt-free plus up to **$20M** in retention RSUs ([8-K](https://www.sec.gov/Archives/edgar/data/1544522/000119312524127540/d811311d8k.htm), [completion release](https://ir.freshworks.com/news/news-details/2024/Freshworks-Completes-Acquisition-of-Device42-06-06-2024/default.aspx)) |
| **Freshservice** | Freshworks' own ITSM | Device42 now powers its discovery; the stated rationale is filling a discovery and dependency-mapping gap to move upmarket against ServiceNow |
| **ServiceNow** | Independent, public | — |
| **BMC Helix**, **OpenText / Micro Focus UCMDB**, **Ivanti**, **Lansweeper**, **ManageEngine**, **SolarWinds**, **Virima** | Named repeatedly in 2026 shortlists | Ownership not verified here — the one search run returned only the Freshworks deal, and a corporate claim without a primary source does not belong in this document |

The pattern that matters is the first row: **the discovery engine is being bought
by the service desk.** Device42's independence ended because an ITSM vendor
needed its CMDB. That is a statement about where the value sits — not in the
scan, in the join between the scan and everything else.

### What they do that this estate does not

- **Credentialed network probing.** Sweep IP ranges, connect to hosts, run
  patterns, reconcile by identification rules. ServiceNow Discovery, BMC Helix
  and Device42 all do this agentlessly, plus agents where needed.
- **Application dependency mapping from live traffic.** Watch what talks to
  what, rather than reading what the config says talks to what.
- **Hardware and licence asset management.** Lansweeper's whole position.

### What this estate does that they structurally cannot

`src/cmdb/discovery.py`'s header already states the substitution: in the
cloud-only phase there is nothing to probe, so discovery reads **declarations**
rather than a network. That looks like a weakness and is, for inventory. For
drift it is the stronger position, and the reason is simple:

> **A probe finds what is running. It cannot find what was built and never
> deployed.** Seven workers in this repository build, carry documented ports,
> and have no compose service — 7,191 lines of implementation and 1,667 lines
> of tests that no probe-based discovery would ever report, because from the
> network they do not exist.

That class of finding is invisible to every tool in §2. It is the finding this
estate most needed.

### Worth taking

1. **Identification rules as a first-class concept.** ServiceNow's CMDB
   reconciles a discovered thing against a CI by declared rules, not by name
   match. `src/cmdb/service_docpack_map.py` already argues for the same thing —
   it was hand-built *because* fuzzy matching produced confirmed wrong matches.
   Making the join rules explicit and checkable is the generalisation.
2. **A `last_seen` / `first_seen` lifecycle on every CI, not just detections.**
   `config/estate/discovery_state.json` does this for detections. Doing it for
   CIs gives "this service has not been seen in 90 days" for free.
3. **Dependency mapping from the event bus.** `src/event_bus/` already persists
   pattern-routed events to SQLite. That is observed traffic. It is the honest
   local equivalent of application dependency mapping, and nothing reads it
   that way yet.

### Deliberately not copying

- **The agent.** Every vendor here eventually ships one. `CLAUDE.md`'s
  zero-cost, self-hosted posture and `AGENT-DAEMON-FLEET-DECISION.md`'s rule —
  *a configuration file for an installed agent is a grant of authority* — both
  point away from it.
- **Scoring CI health.** ServiceNow has CMDB health dashboards with completeness
  and correctness scores. `src/cmdb/readiness.py` deliberately does not score,
  for the reason `vulnerability_census.py` documents: `security_score.py` read
  100% against 31 open vulnerabilities.

---

## 3. Internal developer portals: the staffing trap

Directional, from the 2026 comparisons:

| Tool | Shape | The recurring warning |
|---|---|---|
| **Backstage** (Spotify, CNCF) | Open source, self-hosted | Its cost is staffing. One estimate puts a 20-developer org at ~$150K/year, almost entirely platform-engineer time; a common recommendation is **two dedicated engineers** |
| **Port** | SaaS, low-setup | Positioned for teams without platform engineers |
| **Cortex**, **OpsLevel** | Scorecards, ownership, service maturity | OpsLevel auto-discovers and catalogues services |
| **Humanitec**, **Cycloid**, **Spotify Portal** | Orchestration-leaning | — |

One observation recurs across sources and is worth more than the rankings:
**most production stacks run a portal, an orchestration layer and a scorecard
platform, because no single tool covers all three.**

### Where this estate already is

`docs/architecture/cmdb/index.html` is a portal. `scripts/build_solution_packs.py`
produces per-Location architecture and acceptance criteria. `src/cmdb/readiness.py`
is a scorecard that refuses to be a score. All three, in one static page, with
**zero staffing cost** — because it is generated in CI and committed, not run
as a service.

That is the Backstage trap avoided rather than paid, and it is only possible
because the page does not need to be live. A dashboard that must be running to
show the estate cannot show the estate's main problem, which in the cloud-only
phase is that most of it is not running.

### Worth taking

1. **Scorecards with explicit levels**, as Cortex and OpsLevel do — not a
   number, but named tiers with named criteria. `readiness.py`'s three colours
   are two levels and a null; a "Bronze / Silver / Gold" ladder over the same
   property-by-property predicate would say more without scoring.
2. **Ownership as a queryable first-class field.** OpsLevel's core idea. The
   Role Assignment Registry already holds it; `/cmdb/locations` now exposes it.
3. **Self-service scaffolding.** Port and Backstage both let a developer create
   a new service from a template with the catalogue entry pre-filled. The
   equivalent here is obvious and absent: **a `new-location` generator** that
   writes the entity record, the doc pack, the solution pack, the CMDB row and
   the registry refs in one pass. The ArcStream split took six registers and
   two ID collisions to do by hand; a generator would have made it one command.

---

## 4. The axis nobody else is on, and the one they are converging towards

This is where the research changed the picture.

### The market that appeared in 2026

| Product | Owner | What it is |
|---|---|---|
| **Agent 365** | Microsoft | Agent registry and "agent map"; GA 2026-05-01; registers non-Microsoft agents |
| **Agent Registry** (Bedrock AgentCore) | AWS | GA 2026-08-31 |
| **Gemini Enterprise Agent Platform** | Google | Registry inside the platform |
| **Agent registry** | MuleSoft / Salesforce | GA 2026-01, built on the **A2A** protocol |
| **AI Agent Hub** | SAP | Launched Sapphire 2026-05, governance layer of SAP Business AI Platform |
| **Agent Registry** | Credo AI | An **"agent card"** per agent: purpose, tools, data sources, guardrails |
| **Agentic Fabric** | SailPoint | Identity-first; AI agents as non-human identities; launched 2026-03 |

Every major cloud and ERP vendor shipped an agent registry in 2026. The
category exists now and did not two years ago.

### What they all have, and what they all lack

They have a **card**: a declared description of an agent — its purpose, its
tools, its guardrails. Credo AI's own naming makes it plain. One source notes
Credo AI's enforcement integrations are listed as *planned*.

A card is a claim. Three things follow from that, and all three are already
answered here:

1. **Nothing checks the card against the system.** `src/cmdb/crossref.py`'s
   `validate()` exists precisely to refuse a claim: ask it whether Norman
   Hawkins is The Spark's Lead AI and it answers `contradicted`, says the
   register holds Imfy, and names where that came from. `CLAUDE.md` records
   that exact claim being believed in two places for months.
2. **A card has no cohort.** Credo AI records what an agent is for. It does not
   record that The Mad Hatter runs adversarial testing and must therefore be
   compared with the four other adversarial AIs rather than with Dorris
   Fontaine. `src/cmdb/relations.py` refuses a single number for exactly that
   reason.
3. **A card has no blindness.** `IMMUNE-SYSTEM.md`'s rule — a sensor that cannot
   see must not report what a clean estate reports — has no equivalent in any
   product above. Every register here distinguishes `unknown` from `no`;
   `conformance.json` counts `env_unchecked` apart from `env_ok`; the CMDB
   router returns **503 with a reason** rather than an empty list when a
   register cannot be built.

### The honest position

Trancendos is not going to out-feature Microsoft on agent registration. What it
has that none of them do is a register where **every field is derived and
CI-checked, every unevaluated property is counted apart from a passing one, and
a claim about an agent can be refused by the register itself.**

That is a narrow, real and defensible difference, and it is the one to build on.
It is also the one most at risk from the obvious next step — adding a scoring
dashboard, which would throw it away.

### Worth taking, with our own shape

1. **A2A (Agent2Agent) as the interchange format.** MuleSoft built its registry
   on it; it is becoming the lingua franca. `22_ai_registry.csv` holds the same
   facts in a shape nothing else reads. **Emitting an A2A-compatible view of
   the AI registry would make 47 named AIs legible to every tool above** at the
   cost of one exporter, with nothing given up.
2. **Non-human identity, from SailPoint's framing.** Every AI here already has
   an AID; `src/cmdb/rbac.py` already walks a five-link grant chain. What is
   missing is the thing SailPoint sells: an AI's credentials as a managed,
   expiring, revocable object. The Void and The Lighthouse are the Locations
   that would own it.
3. **An "agent card" export**, since it is becoming the expected artefact —
   generated from the registers, carrying the same fields, and **carrying its
   own provenance and freshness**, which no vendor card does. A card that says
   when it was measured and from what is strictly more useful than one that
   does not, and costs a timestamp.

### Deliberately not copying

- **Enforcement from the registry.** Several of these products are moving
  towards gating agent actions from the registry. `src/cmdb/routes.py` states
  the opposite rule in its own docstring: a register that can take the platform
  down stops being consulted. Diagnosis and enforcement stay separate.
- **Per-seat pricing shape as an architecture.** Several of these tools are
  built around a per-seat model, which pushes features towards individual
  users. This estate's unit is the Location, not the seat.

---

## 5. What to do about it, in order

| # | Action | Why first | Size |
|---|---|---|---|
| 1 | `scripts/new_location.py` — scaffold entity, doc pack, solution pack, CMDB row, registry refs and ID records in one command, with collision checks | The ArcStream split took six registers and produced two ID collisions by hand. The next one should not | one script |
| 2 | Emit an **A2A-compatible** view of `22_ai_registry.csv` | Makes 47 AIs legible to Microsoft, AWS, Google and MuleSoft registries for the cost of an exporter | one exporter |
| 3 | `first_seen` / `last_seen` on **CIs**, not just detections | Gives "not seen in 90 days" from machinery that already exists | small |
| 4 | Read `src/event_bus/`'s persisted events as **observed dependencies** | The honest local equivalent of application dependency mapping; the data is already being written | medium |
| 5 | A **levels ladder** over the readiness predicate, in place of three colours | Says more than a colour without becoming a score | small |
| 6 | Credentials for AI identities as managed, expiring objects | The one thing SailPoint sells that has no equivalent here; The Void and The Lighthouse own it | large |

Items 1, 3 and 5 are days. Item 2 is the highest leverage per line of code in
the list. Item 6 is a project.

---

## 6. What this document is not

It is not a buy recommendation, and nothing here was benchmarked. Every
capability claim about a vendor is from a comparison page that vendor or a
competitor published, and is marked directional for that reason. The corporate
facts are sourced to filings and press releases because those are checkable and
the rankings are not.

It is also not a plan to copy anyone. The three "deliberately not copying"
sections are the load-bearing parts: an agent, a CI health score, and
enforcement from the register would each undo something this estate paid to
learn.

---

**Sources** (vendor-published comparisons marked ⚠ directional):

- [Freshworks Form 8-K, Device42 acquisition terms](https://www.sec.gov/Archives/edgar/data/1544522/000119312524127540/d811311d8k.htm) — primary
- [Freshworks completes acquisition of Device42](https://ir.freshworks.com/news/news-details/2024/Freshworks-Completes-Acquisition-of-Device42-06-06-2024/default.aspx) — primary
- [Freshworks + Device42 six-month merger update](https://www.freshworks.com/theworks/company-news/6-month-merger-update-device42-freshworks/) — vendor
- ⚠ [CMDB discovery tools compared (Virima)](https://virima.com/blog/top-cmdb-discovery-tools-dont-look-any-further-than-virima) — written by a vendor in the ranking
- ⚠ [ServiceNow CMDB alternatives (Virima)](https://virima.com/blog/servicenow-cmdb-alternatives-who-are-the-top-5)
- ⚠ [Device42 alternatives (InvGate)](https://blog.invgate.com/device42-alternatives)
- ⚠ [CMDB solutions compared (ESM Guide)](https://esm-guide.com/en/blog/best-cmdb-solutions/)
- ⚠ [Top 6 internal developer portals 2026](https://guptadeepak.com/tools/top-6-internal-developer-portals-2026/)
- ⚠ [Internal developer portal software 2026 (StackBriefly)](https://stackbriefly.com/blog/internal-developer-portal-software-2026-backstage-port-cortex-opslevel-humanitec)
- ⚠ [Top 11 internal developer platforms (Cycloid)](https://www.cycloid.io/blog/top-11-internal-developer-platforms-idps-in-2026/)
- ⚠ [AI agent governance platforms 2026 (Securden)](https://www.securden.com/blog/ai-agent-governance-platforms.html)
- ⚠ [AI agent governance platforms landscape (Difinity)](https://difinity.ai/resources/ai-agent-governance-platforms-2026)
- ⚠ [Top 10 AI agent governance platforms (ObserveID)](https://observeid.com/top-10-ai-agent-governance-platforms-in-2026/)
- ⚠ [Multicloud AI agent governance (Atlan)](https://atlan.com/know/ai-agent/how-to-govern-ai-agents-across-multiple-clouds/)
