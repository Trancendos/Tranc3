"""The Universe Index is derived, so the tests check the derivation.

It reports three owner rules (span, tier ceiling, three modes) without gating
on them -- those are Tier 0 decisions. What it must never do is go stale or
report Lead AI drift between registry.yaml and platform.py that nobody fixed.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

import build_universe_index  # noqa: E402
from build_universe_index import build  # noqa: E402


def test_index_is_current():
    result = subprocess.run(
        [sys.executable, str(REPO / "scripts" / "build_universe_index.py"), "--check"],
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_no_lead_ai_drift_between_registers():
    """registry.yaml said Norman Hawkins led The Spark a month after the fix."""
    drift = build()["registry_drift"]
    assert drift == [], drift


def test_counts_cover_the_whole_estate():
    """Pinned so a change to the estate shows up as a reviewed diff, not silently."""
    summary = build()["summary"]
    assert summary["locations"] == 43
    assert summary["named_ais"] == 47
    assert summary["agents"] == 102
    assert summary["bots"] == 172


def test_span_breach_is_measured_not_hidden():
    """D2 (ruled 5 Dec 2026) is not implemented in platform.py yet.

    Every Location still carries 2 Agents + 4 numbered Bots per Lead AI, so all
    43 breach 1 Agent + 3 Bot types. This number should fall as D2 lands; it must
    not fall because the rule was widened.
    """
    index = build()
    assert build_universe_index.SPAN_AGENTS == 1
    assert build_universe_index.SPAN_BOTS == 3
    assert index["summary"]["span_breaches"] == 43
    assert all(not loc["span"]["conforms"] for loc in index["locations"])


def test_agents_and_bots_carry_their_tier():
    for loc in build()["locations"]:
        assert {a["tier"] for a in loc["agents"]} == {4}
        assert {b["tier"] for b in loc["bots"]} == {5}


def _drift_with(monkeypatch, overrides: dict, drop: tuple[str, ...] = ()):
    real = build_universe_index._registry_lead_ais()
    planted = {k: v for k, v in real.items() if k not in drop}
    planted.update(overrides)
    monkeypatch.setattr(build_universe_index, "_registry_lead_ais", lambda: planted)
    return {d["location"]: d for d in build()["registry_drift"]}


def test_drift_probe_missing_entry(monkeypatch):
    """Probe: a sensor that cannot see reports what a clean estate reports."""
    drift = _drift_with(monkeypatch, {}, drop=("The Spark",))
    assert "The Spark" in drift


def test_drift_probe_null_and_subset(monkeypatch):
    drift = _drift_with(
        monkeypatch,
        {"The Library": None, "Arcadian Exchange": "Clarence Porter"},
    )
    assert "The Library" in drift
    assert drift["Arcadian Exchange"]["missing"], "a subset of five leads is not agreement"


def test_drift_probe_wrong_name(monkeypatch):
    drift = _drift_with(monkeypatch, {"The Spark": "Norman Hawkins"})
    assert drift["The Spark"]["unexpected"] == ["Norman Hawkins"]
