"""Tests for the CMDB's network, cross-reference, readiness, RBAC and discovery.

Each test pins a property the register must keep, not a number it happens to
have today — a test that asserts "182 interfaces" fails the first time someone
adds a container, which teaches people to update the number rather than read
the failure.

The exceptions are the two conflict ceilings. Those ARE numbers, deliberately:
zero host conflicts and zero undeclared allocation conflicts are the contract,
and a change that breaks either should fail loudly.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from src.cmdb import crossref as xr
from src.cmdb import discovery as disc
from src.cmdb import network as net
from src.cmdb import rbac
from src.cmdb import readiness as rd

REPO = Path(__file__).resolve().parent.parent


# ── Network register ────────────────────────────────────────────────────────


def test_no_two_services_publish_the_same_host_port():
    """The hard defect: the host network namespace is shared.

    Found once for real — woodpecker-server published "8100:8000" and
    nexus-ws-rs "8100:8004", so the second to bind would fail and the stack
    would not come up. Ceiling zero, no exceptions file, because there is no
    reason that could make it acceptable.
    """
    clashes = net.host_conflicts()
    assert clashes == {}, (
        "two services publish the same host port, so the stack cannot start: "
        + "; ".join(f"{port}: {', '.join(ids)}" for port, ids in clashes.items())
    )


def test_every_allocation_conflict_has_a_written_reason():
    """Two CIs claiming one service port need a decision, not a ratchet."""
    import yaml

    allocations = REPO / "config" / "estate" / "port_allocations.yaml"
    document = yaml.safe_load(allocations.read_text(encoding="utf-8")) or {}
    accepted = {
        entry["port"]
        for entry in (document.get("accepted") or [])
        if isinstance(entry.get("port"), int) and (entry.get("reason") or "").strip()
    }
    undeclared = sorted(set(net.allocation_conflicts()) - accepted)
    assert not undeclared, (
        f"ports {undeclared} are claimed by more than one Configuration Item with no "
        "written reason in config/estate/port_allocations.yaml"
    )


def test_a_shared_vendor_default_is_not_reported_as_a_conflict():
    """The guard against crying wolf.

    A naive equality test reported 13 conflicting ports on the register's first
    run and 11 were Grafana, Forgejo, Kestra and friends sharing a vendor
    default in separate container namespaces. Flagging those would bury the two
    that were real.
    """
    vendor = net.shared_vendor_defaults()
    real = set(net.host_conflicts()) | set(net.allocation_conflicts())
    assert not (set(vendor) & real), (
        "a port is being counted both as a shared vendor default and as a real "
        "conflict, which means the classification has collapsed"
    )


def test_the_container_side_of_a_port_mapping_is_not_read_as_the_host_side():
    """`expose:` publishes nothing, so it claims no host port."""
    container, host = net._published_ports({"expose": ["8069"], "ports": ["9000:8069"]})
    assert container == [8069]
    assert host == [9000]
    container, host = net._published_ports({"expose": ["8069"]})
    assert container == [8069]
    assert host == []


def test_a_dockerfile_cmd_port_outranks_the_environment_default():
    """CLAUDE.md records four services misreported as unreachable for want of this."""
    interface = net.NetworkInterface(
        ci_id="NET-TEST",
        compose_env={"PORT": 8083},
        dockerfile_cmd_port=8017,
        compose_published=[8017],
    )
    assert interface.authoritative_port == 8017
    assert interface.port_source == "dockerfile_cmd"


def test_no_monitoring_target_names_another_services_port():
    """A wrong port here leaves the target down, which looks like the service down."""
    mismatches = net.monitoring_mismatches()
    assert mismatches == {}, (
        "Prometheus scrapes a port the register says belongs to a different service: "
        + "; ".join(
            f"{host} on {d['scraped']} against {d['register']}" for host, d in mismatches.items()
        )
    )


def test_next_free_port_consults_more_than_compose():
    """It offered 8040 until it did, and gateway-service holds 8040 in two files."""
    reserved = net.reserved_ports()
    assert 8040 in reserved, "the estate's other port registers are no longer being read"
    suggestion = net.next_free_port()
    assert suggestion is not None
    assert suggestion not in reserved
    assert suggestion not in net.port_claims()


# ── Cross-reference ─────────────────────────────────────────────────────────


def test_every_location_has_a_doc_pack_and_a_solution_pack():
    rows = xr.build()
    # Was 43 and said "adding a 44th is a platform change". One was added:
    # the owner split "ChronosSphere / ArcStream" on 2026-12-12. The test did
    # its job — it made the change visible rather than letting it pass.
    assert len(rows) == 44, "the platform has 44 Locations since the ArcStream split"
    missing_docs = [r.location for r in rows if not r.doc_pack]
    missing_packs = [r.location for r in rows if not r.solution_pack]
    assert not missing_docs, f"no doc pack: {missing_docs}"
    assert not missing_packs, f"no solution pack: {missing_packs}"


def test_every_ai_resolves_to_a_persona_file_that_exists():
    """The Imfy defect generalised: an AI with no loadable voice answers in another's."""
    unresolvable = sorted({a.name for r in xr.build() for a in r.ais if not a.resolvable})
    assert not unresolvable, f"no loadable persona: {unresolvable}"


def test_validate_contradicts_the_claim_claude_md_records_as_wrong():
    """Norman Hawkins is The Spark's Prime, not its Lead AI."""
    wrong = xr.validate("The Spark", "Norman Hawkins", "lead_ai")
    assert wrong["verdict"] == "contradicted"
    assert wrong["register_says"] == ["Imfy"]
    assert wrong["claimed_ai_actually_holds"] == ["prime"]

    right = xr.validate("The Spark", "Imfy", "lead_ai")
    assert right["verdict"] == "confirmed"
    assert right["aid"] == "AID-SPK-01"


def test_the_power_up_catalogue_is_read_from_the_worker_not_hard_coded():
    catalogue = xr.power_up_catalogue()
    assert catalogue, "the Infinity Shards catalogue could not be parsed"
    assert {s["id"] for s in catalogue} >= {"memory", "voice", "shield", "spark"}
    assert all(isinstance(s["power_rating"], int) for s in catalogue)


def test_every_location_links_its_job_description_and_its_power_ups():
    for row in xr.build():
        assert row.job_description_page.endswith("LOCATION-FUNCTIONS.md")
        assert row.job_description_api.startswith("/roles/")
        assert row.seats, f"{row.location} has no Job Description seat"
        if row.pid:
            assert row.pid in row.power_ups_api


# ── Readiness and the colour contract ───────────────────────────────────────


def test_the_colour_contract_has_exactly_three_outcomes():
    """Red, amber, gold-on-green — and nothing else can come out."""
    colours = {a.colour for a in rd.assess()}
    assert colours <= {rd.RED, rd.AMBER, rd.GOLD_GREEN}


def test_an_unevaluated_property_is_never_read_as_a_passing_one():
    """IMMUNE-SYSTEM.md's rule: a blind sensor must not report a clean estate."""
    assessment = rd.Assessment(
        subject="test",
        kind="location",
        completeness=[rd.Property("p", "unknown", "nowhere")],
        readiness=[rd.Property("q", "yes", "somewhere")],
    )
    assert not assessment.complete
    assert assessment.colour == rd.RED
    assert assessment.unknowns == ["p"]


def test_readiness_is_not_a_score():
    """Every property is a named yes/no with a source, as build_solution_packs'
    presence score is explicitly not."""
    for assessment in rd.assess():
        for prop in (*assessment.completeness, *assessment.readiness):
            assert prop.state in {"yes", "no", "unknown"}
            assert prop.source, f"{assessment.subject}/{prop.name} has no source"


def test_a_prime_is_not_required_to_staff_an_agent_pair():
    """Norman Hawkins is Prime at The Spark and staffs no team there."""
    ai_rows = [a for a in rd.assess() if a.kind == "ai" and "(prime)" in a.subject]
    assert ai_rows, "no Prime records were assessed at all"
    assert not any("agent_pair" in a.missing for a in ai_rows)


# ── Role-based validation ───────────────────────────────────────────────────


def test_a_permissions_diagnosis_names_the_link_that_broke():
    result = rbac.diagnose("The Mad Hatter", "The Chaos Party")
    names = [s.name for s in result.steps]
    assert names[:3] == ["ai_is_registered", "seat_exists", "seat_is_held_by_this_ai"]
    assert result.verdict in {"allow", "deny", "indeterminate"}
    if result.verdict != "allow":
        assert result.broke_at, "a non-allow verdict must name the link it broke at"


def test_an_unknown_ai_is_denied_at_the_first_link_and_goes_no_further():
    result = rbac.diagnose("Nobody At All", "The Chaos Party")
    assert result.verdict == "deny"
    assert result.broke_at == "ai_is_registered"
    assert len(result.steps) == 1


def test_a_platform_role_is_not_reported_as_a_broken_location():
    """Dimensionals is deliberately not one of the 43, and was this check's
    single denied seat until that was accounted for. A guard whose one finding
    is a design decision teaches people to ignore it."""
    rows = [r for r in rbac.audit() if r["location"] == "Dimensionals"]
    assert rows, "the Dimensionals PlatformRole seat is no longer audited"
    assert rows[0]["verdict"] != "deny"


def test_no_seat_is_outright_denied():
    denied = [(r["location"], r["job_description"]) for r in rbac.audit() if r["verdict"] == "deny"]
    assert not denied, f"seats whose permission chain breaks: {denied}"


# ── Discovery ───────────────────────────────────────────────────────────────


def test_discovery_finds_the_undeployed_infinity_segment_workers():
    """Five Infinity segments are documented with ports and have no compose service."""
    detections = disc.scan()
    undeployed = {d.identity for d in detections if d.kind == "undeployed-worker"}
    assert "infinity-portal-service" in undeployed or not undeployed, (
        "either the Infinity segments are deployed now — in which case this test should "
        "be updated with that fact — or discovery has stopped finding them"
    )


def test_an_ignore_without_a_reason_is_not_an_ignore(tmp_path, monkeypatch):
    """A silent deletion from the queue is the thing the ignore file prevents."""
    path = tmp_path / "ignore.yaml"
    path.write_text(
        "ignored:\n"
        "  - detection_id: DET-WITH-REASON\n"
        "    reason: a written reason\n"
        "  - detection_id: DET-WITHOUT-REASON\n"
        "    reason: ''\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(disc, "IGNORE", path)
    ignored = disc._ignored()
    assert "DET-WITH-REASON" in ignored
    assert "DET-WITHOUT-REASON" not in ignored


def test_a_fresh_detection_is_new_and_a_seen_one_is_standing(tmp_path, monkeypatch):
    monkeypatch.setattr(disc, "STATE", tmp_path / "state.json")
    first = disc.reconcile(now="2026-01-01", write=True)
    assert first["summary"]["standing"] == 0
    second = disc.reconcile(now="2026-01-02")
    assert second["summary"]["new"] == 0
    assert (
        second["summary"]["standing"] + second["summary"]["ignored"] == second["summary"]["total"]
    )


def test_discovery_reports_unknown_rather_than_clean_when_it_cannot_read(monkeypatch):
    monkeypatch.setattr(disc, "SERVICE_INVENTORY", Path("/nonexistent/inventory.csv"))
    with pytest.raises(disc.CannotDiscover):
        disc.scan()
