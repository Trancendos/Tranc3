"""The estate's network layer as Configuration Items, and the port register.

Why this module exists
----------------------
The CMDB had no network dimension at all. `02_service_inventory.csv` carries a
health-check path and a hosting model; `09_servers.csv` holds three rows and
`13_load_balancers.csv` one. Nothing recorded which port a Location answers on,
which host rule reaches it, or whether two things claim the same number — and
"which port is free?" is the question an estate of ninety services is asked
most often.

What a port number is claimed by
--------------------------------
A single port has up to five independent claimants in this repository, and they
disagree often enough that recording one of them would be recording a guess:

1. ``worker_port`` in ``src/entities/platform.py`` — what the entity register
   says the Location answers on.
2. The published mapping in ``docker-compose.production.yml`` (``ports:``) —
   what the host exposes.
3. The Traefik ``loadbalancer.server.port`` label — where the proxy sends
   traffic inside the container.
4. ``PORT`` (or a service-specific ``*_PORT``) in the compose ``environment:``
   block — what the process reads at runtime.
5. The Dockerfile ``CMD``'s ``--port`` argument — which **overrides** the
   environment default, because uvicorn's CLI flag wins over the Python
   fallback. `CLAUDE.md`'s routing-defects note records four services where
   reading only the Python default produced a false "unreachable" finding.

So every claimant is recorded separately and `authoritative_port` states which
one was used and why. A service whose claimants disagree is reported as
disagreeing rather than reconciled silently — the same rule
`src/cmdb/containers.py` applies to SBOM contents.

Conflict detection, and the three kinds that are not one kind
-------------------------------------------------------------
The owner's question was "if the same number is applied twice in the CMDB can
we get it to flag that is already taken?". Answering it with a single equality
test produces a register that cries wolf, and the first run proved it: naive
grouping reported 13 conflicting ports, of which **11 were not conflicts**.
Grafana, Forgejo, Outline, Cal.com, Langfuse and Gotenberg all listen on 3000;
cAdvisor, Kestra, KrakenD, Weaviate, Dozzle and both Dependency-Track
containers all listen on 8080. Each sits in its own container network
namespace, so none of them can collide with another. Flagging them would bury
the two that are real.

So three classes, measured separately:

**Host conflicts** — two compose services publishing the same *host-side* port.
These share one namespace, so the stack genuinely cannot start. This is the
hard defect and its ceiling is zero.

**Allocation conflicts** — two Configuration Items claiming the same number as
their own service port where at least one is **built from this repository**,
i.e. the estate chose that number. 8004 claimed by both `infinity-ws` and
`nexus-ws-rs`, or 8065 by both `observatory` and Mattermost, are decisions
somebody owes an answer to even though Docker tolerates them. This is the
register defect, and the one the owner's question is really about.

**Shared vendor defaults** — the same number inside two pulled images we did
not choose the port for. Recorded as a fact about the estate, never flagged:
there is nothing to fix in "Grafana listens on 3000".

`next_free_port()` is the other half. Knowing 8065 is taken is only useful
beside knowing which number to use instead.

Measurement, never assertion: nothing here hard-codes a port. A service absent
from compose is reported as having no deployed interface, which is a finding
about the estate, not a gap in this module.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.production.yml"

#: The public base the estate is served from. Traefik host rules in compose are
#: read for the real value; this is only the fallback for a Location routed by
#: path prefix on the apex host, which is the estate's documented default
#: ("All Trancendos services are subdirectories of trancendos.com").
APEX_HOST = "trancendos.com"

_HOST_RULE = re.compile(r"Host\(`([^`]+)`\)")
_PATH_PREFIX = re.compile(r"PathPrefix\(`([^`]+)`\)")
_LB_PORT = re.compile(r"loadbalancer\.server\.port=(\d+)")
_CMD_PORT = re.compile(r'--port[",\s]+["\s]*(\d+)')
_CODE_PORT = re.compile(r'getenv\(\s*"([A-Z_]*PORT)"\s*,\s*"?(\d+)"?\s*\)')


class CannotEnumerateNetwork(RuntimeError):
    """The network inventory could not be read, so no measurement was taken.

    Raised rather than returning an empty register, because an empty register
    and an unreadable one look identical to a caller and mean opposite things —
    `IMMUNE-SYSTEM.md`'s rule for a sensor that cannot see.
    """


@dataclass
class PortClaim:
    """One claim on one port number, and who made it."""

    port: int
    claimant: str
    #: "entity_register" | "compose_published" | "compose_target" |
    #: "compose_env" | "dockerfile_cmd" | "code_default"
    source: str
    detail: str = ""


@dataclass
class NetworkInterface:
    """One Location's or service's network presence, from every claimant."""

    ci_id: str
    service: str = ""
    pid: str = ""
    location: str = ""
    declared_port: Optional[int] = None
    compose_published: List[int] = field(default_factory=list)
    #: Host-side ports from ``ports:``. These share one namespace, so two
    #: services naming the same one is a defect that stops the stack.
    host_published: List[int] = field(default_factory=list)
    compose_target: Optional[int] = None
    compose_env: Dict[str, int] = field(default_factory=dict)
    dockerfile_cmd_port: Optional[int] = None
    code_default_port: Optional[int] = None
    traefik_host: str = ""
    traefik_prefix: str = ""
    protocol: str = "HTTPS"
    deployed: bool = False
    #: True when the image is built from this repository, so the estate chose
    #: this port. False for a pulled third-party image, whose internal default
    #: is not ours to collide with.
    owned: bool = False

    @property
    def authoritative_port(self) -> Optional[int]:
        """The port traffic actually reaches, by the estate's own precedence.

        Dockerfile ``CMD --port`` first: a uvicorn CLI flag overrides whatever
        the process would otherwise read from the environment. Then the Traefik
        target, then the compose environment, then the published mapping, then
        the entity register's claim — which is a statement of intent and the
        weakest evidence of all, so it is last.
        """
        if self.dockerfile_cmd_port:
            return self.dockerfile_cmd_port
        if self.compose_target:
            return self.compose_target
        for name, value in self.compose_env.items():
            if name.endswith("PORT"):
                return value
        if self.compose_published:
            return self.compose_published[0]
        return self.declared_port

    @property
    def port_source(self) -> str:
        """Which claimant `authoritative_port` came from."""
        if self.dockerfile_cmd_port:
            return "dockerfile_cmd"
        if self.compose_target:
            return "compose_target"
        if any(n.endswith("PORT") for n in self.compose_env):
            return "compose_env"
        if self.compose_published:
            return "compose_published"
        if self.declared_port:
            return "entity_register"
        return "none"

    @property
    def disagreements(self) -> List[str]:
        """Claimants that name a port other than the authoritative one."""
        target = self.authoritative_port
        if target is None:
            return []
        out: List[str] = []
        if self.declared_port and self.declared_port != target:
            out.append(f"entity_register={self.declared_port}")
        if self.compose_target and self.compose_target != target:
            out.append(f"compose_target={self.compose_target}")
        for name, value in sorted(self.compose_env.items()):
            if name.endswith("PORT") and value != target:
                out.append(f"compose_env:{name}={value}")
        for published in self.compose_published:
            if published != target:
                out.append(f"compose_published={published}")
        if self.code_default_port and self.code_default_port != target:
            # Not a defect on its own: a Dockerfile CMD --port overrides it, and
            # CLAUDE.md records four services where treating this as a defect
            # produced a false "unreachable" finding. Recorded, not escalated.
            out.append(f"code_default={self.code_default_port}")
        return out

    @property
    def internal_url(self) -> str:
        port = self.authoritative_port
        if not self.service or port is None:
            return ""
        return f"http://{self.service}:{port}"

    @property
    def public_url(self) -> str:
        if self.traefik_host:
            return f"https://{self.traefik_host}{self.traefik_prefix}"
        if self.traefik_prefix:
            return f"https://{APEX_HOST}{self.traefik_prefix}"
        return ""

    def claims(self) -> List[PortClaim]:
        """Every distinct port this CI claims, deduplicated by number.

        Deduplication matters: a container publishing ``8069:8069`` with
        ``PORT=8069`` and a Traefik target of 8069 makes one claim on 8069, not
        four. Counting them separately would report every correctly configured
        service as a four-way conflict with itself.
        """
        seen: Dict[int, PortClaim] = {}

        def add(port: Optional[int], source: str, detail: str = "") -> None:
            if not port or port in seen:
                return
            seen[port] = PortClaim(port=port, claimant=self.ci_id, source=source, detail=detail)

        add(self.authoritative_port, self.port_source)
        add(self.dockerfile_cmd_port, "dockerfile_cmd")
        add(self.compose_target, "compose_target")
        for name, value in sorted(self.compose_env.items()):
            if name.endswith("PORT"):
                add(value, "compose_env", name)
        for published in self.host_published:
            add(published, "compose_host")
        for published in self.compose_published:
            add(published, "compose_published")
        add(self.declared_port, "entity_register")
        return [seen[p] for p in sorted(seen)]


def _as_list(value) -> List[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(v) for v in value]
    return [str(value)]


def _published_ports(spec: dict) -> tuple[List[int], List[int]]:
    """``(container_side, host_side)`` from compose ``ports:`` and ``expose:``.

    Both halves matter and they answer different questions. The container side
    (the right half of ``host:container``) is what the process listens on, and
    is namespaced per container — two services naming the same one cannot
    collide. The host side is shared across the whole machine, so two services
    naming the same one is a defect that stops the stack. Recording only one
    half was the mistake that made the first run of this register report eleven
    false conflicts.

    ``expose:`` has no host side at all — it publishes nothing — so it
    contributes to the container list only.
    """
    container: List[int] = []
    host: List[int] = []

    def _port(token: str) -> Optional[int]:
        token = token.split("/")[0].strip()
        return int(token) if token.isdigit() else None

    for mapping in _as_list(spec.get("ports")):
        parts = [p for p in str(mapping).strip('"').split(":") if p]
        if not parts:
            continue
        target = _port(parts[-1])
        if target is not None and target not in container:
            container.append(target)
        # "8069:8069" and "127.0.0.1:8069:8069" both publish on the host; a bare
        # "8069" lets Docker pick a random host port, so it claims none.
        if len(parts) >= 2:
            published = _port(parts[-2])
            if published is not None and published not in host:
                host.append(published)

    for mapping in _as_list(spec.get("expose")):
        target = _port(str(mapping).strip('"'))
        if target is not None and target not in container:
            container.append(target)

    return container, host


def _env_ports(spec: dict) -> Dict[str, int]:
    out: Dict[str, int] = {}
    environment = spec.get("environment")
    pairs: List[str] = []
    if isinstance(environment, list):
        pairs = [str(e) for e in environment]
    elif isinstance(environment, dict):
        pairs = [f"{k}={v}" for k, v in environment.items()]
    for pair in pairs:
        if "=" not in pair:
            continue
        name, _, value = pair.partition("=")
        name, value = name.strip(), value.strip()
        if name.endswith("PORT") and value.isdigit():
            out[name] = int(value)
    return out


def _traefik(spec: dict) -> tuple[str, str, Optional[int]]:
    host, prefix, target = "", "", None
    for label in _as_list(spec.get("labels")):
        if not host:
            match = _HOST_RULE.search(label)
            if match:
                host = match.group(1)
        if not prefix:
            match = _PATH_PREFIX.search(label)
            if match:
                prefix = match.group(1)
        if target is None:
            match = _LB_PORT.search(label)
            if match:
                target = int(match.group(1))
    return host, prefix, target


def _build_dir(spec: dict) -> str:
    build = spec.get("build")
    if isinstance(build, dict):
        return str(build.get("context", "") or "")
    if isinstance(build, str):
        return build
    return ""


def _dockerfile_cmd_port(spec: dict) -> Optional[int]:
    """The ``--port`` in the Dockerfile ``CMD``, which overrides the env default."""
    build = spec.get("build")
    context, name = "", "Dockerfile"
    if isinstance(build, dict):
        context = str(build.get("context", "") or "")
        name = str(build.get("dockerfile", "") or "") or "Dockerfile"
    elif isinstance(build, str):
        context = build
    if not context:
        return None
    path = (REPO / context.strip("./") / name) if not name.startswith("/") else None
    if path is None or not path.is_file():
        return None
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.upper().startswith(("CMD", "ENTRYPOINT")):
            continue
        match = _CMD_PORT.search(stripped)
        if match:
            return int(match.group(1))
    return None


def _code_default_port(spec: dict) -> Optional[int]:
    """The port the process would bind with no environment and no CLI flag."""
    context = _build_dir(spec)
    if not context:
        return None
    directory = REPO / context.strip("./")
    if not directory.is_dir():
        return None
    for candidate in ("main.py", "worker.py", "app.py", "server.py"):
        source = directory / candidate
        if not source.is_file():
            continue
        try:
            text = source.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        match = _CODE_PORT.search(text)
        if match:
            return int(match.group(2))
    return None


def _entity_index() -> Dict[str, object]:
    try:
        from src.entities.platform import PLATFORM_ENTITIES
    except Exception as exc:  # pragma: no cover - defensive
        raise CannotEnumerateNetwork(
            "src/entities/platform.py could not be imported, so no Location can be "
            "joined to a network interface and no register can be taken."
        ) from exc
    return dict(PLATFORM_ENTITIES)


def discover() -> List[NetworkInterface]:
    """Every network interface in the estate, from compose and the entity register.

    Compose services come first: a deployed interface is the strongest evidence
    of a network presence. Then every Location with no compose service of its
    own is added with ``deployed=False``, so a Location that answers nowhere is
    a row in the register rather than an absence from it.
    """
    try:
        import yaml
    except ImportError as exc:
        raise CannotEnumerateNetwork(
            "PyYAML is not installed, so docker-compose.production.yml cannot be "
            "parsed and no network register can be taken."
        ) from exc
    if not COMPOSE.is_file():
        raise CannotEnumerateNetwork(f"{COMPOSE} is missing, so no network register can be taken.")

    document = yaml.safe_load(COMPOSE.read_text(encoding="utf-8")) or {}
    services = document.get("services") or {}
    entities = _entity_index()

    # Join compose services to Locations by worker_path, longest match first,
    # then by declared port. Same two joins as src/cmdb/containers.py, for the
    # same reason: neither alone covers the estate.
    by_path: List[tuple[str, str, object]] = []
    for name, entity in entities.items():
        worker_path = (getattr(entity, "worker_path", None) or "").strip("./").rstrip("/")
        if worker_path:
            by_path.append((worker_path, name, entity))
    by_path.sort(key=lambda row: len(row[0]), reverse=True)
    by_port = {
        getattr(e, "worker_port", None): (n, e)
        for n, e in entities.items()
        if getattr(e, "worker_port", None)
    }

    interfaces: List[NetworkInterface] = []
    matched: set[str] = set()

    for name, spec in sorted(services.items()):
        if not isinstance(spec, dict):
            continue
        host, prefix, target = _traefik(spec)
        published, host_published = _published_ports(spec)
        env = _env_ports(spec)
        context = _build_dir(spec).strip("./").rstrip("/")
        # Ownership is "this compose service is built from this repository",
        # which is the presence of a `build:` declaration — not the shape of
        # its context path. Deriving it from `context` read the root build
        # context `.` as not owned, because `.strip("./")` leaves "": the
        # estate's own backend, api-gateway, infinity-auth, infinity-ws and
        # users-service all recorded Owned=FALSE, and port 8000 was filed as a
        # SHARED-VENDOR-DEFAULT ("recorded, never flagged") alongside paperless
        # and woodpecker-server when by this module's own definition it is an
        # allocation conflict that owes a written reason. `context` stays the
        # path, because "" correctly matches no `workers/...` prefix below.
        owned = bool(spec.get("build"))

        location, entity = "", None
        for worker_path, candidate, candidate_entity in by_path:
            if context and context.startswith(worker_path):
                location, entity = candidate, candidate_entity
                break
        if not location:
            for port in [target, *published, *env.values()]:
                if port and port in by_port:
                    location, entity = by_port[port]
                    break

        interfaces.append(
            NetworkInterface(
                ci_id=f"NET-{name.upper().replace('_', '-')}",
                service=name,
                pid=str(getattr(entity, "pid", "") or "") if entity else "",
                location=location,
                declared_port=getattr(entity, "worker_port", None) if entity else None,
                compose_published=published,
                host_published=host_published,
                compose_target=target,
                compose_env=env,
                dockerfile_cmd_port=_dockerfile_cmd_port(spec),
                code_default_port=_code_default_port(spec),
                traefik_host=host,
                traefik_prefix=prefix,
                protocol="HTTPS" if (host or prefix) else "HTTP",
                deployed=True,
                owned=owned,
            )
        )
        if location:
            matched.add(location)

    for name, entity in sorted(entities.items()):
        if name in matched:
            continue
        interfaces.append(
            NetworkInterface(
                ci_id=f"NET-{str(getattr(entity, 'pid', '') or name).upper()}",
                service="",
                pid=str(getattr(entity, "pid", "") or ""),
                location=name,
                declared_port=getattr(entity, "worker_port", None),
                protocol="HTTP",
                deployed=False,
                owned=True,
            )
        )

    return interfaces


def port_claims(interfaces: Optional[List[NetworkInterface]] = None) -> Dict[int, List[PortClaim]]:
    """Every port number in the estate, mapped to the CIs that claim it."""
    rows = discover() if interfaces is None else interfaces
    claims: Dict[int, List[PortClaim]] = {}
    for interface in rows:
        for claim in interface.claims():
            claims.setdefault(claim.port, []).append(claim)
    return claims


def host_conflicts(
    interfaces: Optional[List[NetworkInterface]] = None,
) -> Dict[int, List[str]]:
    """Host-side ports published by more than one service — the hard defect.

    The host network namespace is shared, so this is not a question of taste:
    the second container to bind fails and the stack does not come up. Ceiling
    zero.
    """
    rows = discover() if interfaces is None else interfaces
    by_port: Dict[int, List[str]] = {}
    for interface in rows:
        for port in interface.host_published:
            by_port.setdefault(port, []).append(interface.ci_id)
    return {p: sorted(set(c)) for p, c in sorted(by_port.items()) if len(set(c)) > 1}


def allocation_conflicts(
    interfaces: Optional[List[NetworkInterface]] = None,
) -> Dict[int, List[str]]:
    """One number claimed as the service port by two CIs, one of them ours.

    "Already taken" in the sense the owner meant: somebody is about to write a
    port into the CMDB that something else in the estate already answers on.
    Two pulled images sharing a vendor default are excluded — we did not choose
    either number, and there is nothing to decide.
    """
    rows = discover() if interfaces is None else interfaces
    by_port: Dict[int, List[NetworkInterface]] = {}
    for interface in rows:
        port = interface.authoritative_port
        if port:
            by_port.setdefault(port, []).append(interface)
    out: Dict[int, List[str]] = {}
    for port, claimants in sorted(by_port.items()):
        ids = sorted({c.ci_id for c in claimants})
        if len(ids) > 1 and any(c.owned for c in claimants):
            out[port] = ids
    return out


def shared_vendor_defaults(
    interfaces: Optional[List[NetworkInterface]] = None,
) -> Dict[int, List[str]]:
    """Pulled images that happen to share an internal default port.

    Recorded so the register can say why these are not flagged, rather than
    being silently absent from it.
    """
    rows = discover() if interfaces is None else interfaces
    by_port: Dict[int, List[NetworkInterface]] = {}
    for interface in rows:
        port = interface.authoritative_port
        if port:
            by_port.setdefault(port, []).append(interface)
    out: Dict[int, List[str]] = {}
    for port, claimants in sorted(by_port.items()):
        ids = sorted({c.ci_id for c in claimants})
        if len(ids) > 1 and not any(c.owned for c in claimants):
            out[port] = ids
    return out


def conflicts(interfaces: Optional[List[NetworkInterface]] = None) -> Dict[int, List[str]]:
    """Every port that is genuinely already taken — host plus allocation.

    Kept as the single name a caller asks for "is this taken?", with the two
    real classes merged and the vendor-default noise left out.
    """
    rows = discover() if interfaces is None else interfaces
    merged: Dict[int, List[str]] = {}
    for port, ids in host_conflicts(rows).items():
        merged.setdefault(port, []).extend(ids)
    for port, ids in allocation_conflicts(rows).items():
        merged.setdefault(port, []).extend(ids)
    return {p: sorted(set(ids)) for p, ids in sorted(merged.items())}


#: Files outside compose that allocate ports in the estate's own range. Scanned
#: by `reserved_ports()` so that `next_free_port()` does not offer a number
#: something else already uses. The list is short and explicit on purpose: a
#: whole-repository grep would pick up timeouts, byte counts and version
#: strings and call them ports.
_PORT_REGISTERS = (
    "monitoring/prometheus.yml",
    "deploy/ansible/playbooks/citadel-deploy.yml",
    "Dimensionals/dimensionals/registry.py",
)

_ANY_PORT = re.compile(r"\b(8[0-9]{3})\b")


def reserved_ports(start: int = 8000, end: int = 8999) -> Dict[int, List[str]]:
    """Ports named in the estate's other port registers, with where.

    `port_claims()` sees compose and the entity register. It does not see the
    Ansible health-check list, the Prometheus scrape targets or the Dimensionals
    service registry, and the first run of `next_free_port()` offered 8040 —
    which `gateway-service` holds in two of those three. A "free" port that is
    not free is worse than no suggestion at all, so these are unioned in.

    Returns a mapping rather than a set so a caller can say *where* a number is
    already spoken for.
    """
    out: Dict[int, List[str]] = {}
    for relative in _PORT_REGISTERS:
        path = REPO / relative
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for match in _ANY_PORT.findall(text):
            value = int(match)
            if start <= value <= end and relative not in out.setdefault(value, []):
                out[value].append(relative)
    return dict(sorted(out.items()))


def next_free_port(start: int = 8000, end: int = 8999) -> Optional[int]:
    """The lowest port in the estate's range that nothing it knows of claims.

    The practical other half of conflict detection: knowing a number is taken
    is only useful alongside knowing which one to use instead.

    Scans compose, the entity register and the files in `_PORT_REGISTERS`. It
    cannot scan everything — a port hard-coded in a source file nobody listed
    stays invisible — so this is a suggestion to verify, not a guarantee, and
    `reserved_ports()` says which sources were consulted.
    """
    taken = set(port_claims()) | set(reserved_ports(start, end))
    for port in range(start, end + 1):
        if port not in taken:
            return port
    return None


def summary() -> Dict[str, object]:
    rows = discover()
    claimed = port_claims(rows)
    host = host_conflicts(rows)
    allocation = allocation_conflicts(rows)
    vendor = shared_vendor_defaults(rows)
    return {
        "interfaces": len(rows),
        "deployed": sum(1 for r in rows if r.deployed),
        "not_deployed": sum(1 for r in rows if not r.deployed),
        "owned": sum(1 for r in rows if r.owned),
        "with_port": sum(1 for r in rows if r.authoritative_port),
        "without_port": sum(1 for r in rows if not r.authoritative_port),
        "publicly_routed": sum(1 for r in rows if r.public_url),
        "ports_claimed": len(claimed),
        "host_conflicts": len(host),
        "host_conflicting_ports": sorted(host),
        "allocation_conflicts": len(allocation),
        "allocation_conflicting_ports": sorted(allocation),
        "shared_vendor_defaults": len(vendor),
        "disagreeing_interfaces": sum(1 for r in rows if r.disagreements),
        "next_free_port": next_free_port(),
    }


# ── Monitoring cross-check ──────────────────────────────────────────────────
#
# A port register that only describes itself is worth little. The question
# worth asking of it is whether everything *else* in the estate that names a
# port names the same one. Prometheus is where that pays off immediately: it
# scrapes by `service:port`, and a wrong port there does not fail loudly — the
# target is simply down, which looks like the service being down.
#
# Found on the register's first run: `observatory:8040` in both the scrape job
# and the blackbox probe list, against The Observatory's measured 8065
# (`OBSERVATORY_PORT=8065`, published `8065:8065`, Traefik target 8065). The
# platform's audit log had its metrics and health scraped on a port nothing
# listens on.

PROMETHEUS = REPO / "monitoring" / "prometheus.yml"

_TARGET = re.compile(r"['\"]([a-z0-9][a-z0-9._-]*):(\d{2,5})['\"]")
_PROBE_URL = re.compile(r"https?://([a-z0-9][a-z0-9._-]*):(\d{2,5})")


class CannotReadMonitoring(RuntimeError):
    """The monitoring configuration could not be read, so nothing was checked."""


def monitoring_targets() -> Dict[str, List[int]]:
    """Every ``service: port`` pair Prometheus names, scrape and probe alike.

    Read as text rather than as YAML on purpose: the blackbox probe list holds
    URLs inside a module's parameter block, and the scrape targets are strings
    in nested lists. One regex over both finds every pair without having to
    model two different shapes, and a pair this misses is reported as
    unchecked by its absence rather than as agreeing.
    """
    if not PROMETHEUS.is_file():
        raise CannotReadMonitoring(
            f"{PROMETHEUS} is missing, so no monitoring target can be checked "
            "against the port register."
        )
    text = PROMETHEUS.read_text(encoding="utf-8")
    found: Dict[str, List[int]] = {}
    for pattern in (_TARGET, _PROBE_URL):
        for host, port in pattern.findall(text):
            value = int(port)
            ports = found.setdefault(host, [])
            if value not in ports:
                ports.append(value)
    return {host: sorted(ports) for host, ports in sorted(found.items())}


def monitoring_mismatches(
    interfaces: Optional[List[NetworkInterface]] = None,
) -> Dict[str, Dict[str, object]]:
    """Prometheus targets whose port disagrees with the register.

    Only services the register actually holds are compared. A Prometheus target
    naming a service the register has never heard of is not a mismatch — it is
    a discovery finding, and `scripts/cmdb_discovery.py` is where it belongs.
    """
    rows = discover() if interfaces is None else interfaces
    by_service = {r.service: r for r in rows if r.service}
    out: Dict[str, Dict[str, object]] = {}
    for host, ports in monitoring_targets().items():
        interface = by_service.get(host)
        if interface is None:
            continue
        expected = interface.authoritative_port
        if expected is None:
            continue
        # A service may legitimately expose a second port for metrics; the
        # mismatch is only interesting when NONE of the scraped ports is one
        # the register knows this service answers on.
        known = {expected, *interface.compose_published, *interface.compose_env.values()}
        if not any(port in known for port in ports):
            out[host] = {
                "scraped": ports,
                "register": expected,
                "location": interface.location,
            }
    return out
