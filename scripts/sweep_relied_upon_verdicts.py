#!/usr/bin/env python3
"""Find heads whose relied-upon merge-gate green has expired, and say so.

WHY THIS EXISTS

`scripts/check_verdict_freshness.py` expires a verdict at the moment the gate
runs. It cannot expire one already recorded, and its own documentation says so:
"an idle pull request whose head stops moving keeps its recorded green, and
GitHub keeps accepting it". That gap is not theoretical. Measured 2026-12-06:

    #1408 "Sentinel: [CRITICAL] Fix authentication bypass in token verification"
    head dca4b705, merged 2026-12-05T21:27:05Z
      Production merge gate  success  @ 2026-10-19T22:05:46Z   <- 47 days old
      Pytest                 failure  @ 2026-10-19T22:11:12Z
      Service Topology       failure  @ 2026-10-19T22:01:11Z

A CRITICAL security fix merged on a gate green that predated, by minutes, two
failures on the same commit -- and then sat unchanged for seven weeks while
seventeen-plus advisories landed. GitHub satisfies a required check from any
green on the head, however old, so nothing in the repository objected.

This sweep is the missing half. It runs on a schedule rather than on a push,
because the thing it watches is the passage of time, not a commit. For every
open pull request and the default branch it reads the recorded conclusion of
the gate on that head, measures its age against the same TTL the gate itself
uses, and reports the heads whose answer has expired.

WHAT IT DOES NOT DO

It does not post anything. It prints a plan as JSON and exits; a workflow step
with `statuses: write` publishes `immune/census-verdict` beside the aging
conclusion. That split is deliberate and is inherited from
`check_verdict_freshness.py`: "this script measures, and a step that measures
should not also hold a write token." It also does not re-run the gate -- an
expired pass is a statement about what is not known, and re-running is the
owner's decision, not a sweep's.

Nor does it touch the check-run itself. A recorded conclusion is history; the
answer is a second, current status next to it, so a reader sees both the old
green and the fact that it has expired.

USAGE

    python scripts/sweep_relied_upon_verdicts.py --repo owner/name
    python scripts/sweep_relied_upon_verdicts.py --repo owner/name --ttl-hours 24

Reads `GITHUB_TOKEN` (or `GH_TOKEN`) for the API. Exit codes:

    0  every relied-upon verdict is within the TTL
    1  at least one has expired (the plan on stdout says which)
    2  the sweep could not measure (no token, API error) -- never reported as
       clean, following the rule `docs/governance/IMMUNE-SYSTEM.md` sets for
       sensors: a sensor that cannot see must not report what a clean estate
       reports.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from src.immune.verdict import DEFAULT_TTL_HOURS  # noqa: E402  - path set above

#: The same context `check_verdict_freshness.py` publishes, so the scheduled
#: sweep and the in-gate check speak with one voice rather than two.
STATUS_CONTEXT = "immune/census-verdict"

#: The check whose recorded conclusion is the one branch protection relies on.
GATE_NAME = "Production merge gate"

API = "https://api.github.com"


def _get(path: str, token: str) -> object:
    """One GET against the API, returning parsed JSON."""
    request = urllib.request.Request(  # nosec B310 - fixed https API constant
        f"{API}{path}",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            # Deliberately generic: this tool must not identify the operator.
            "User-Agent": "trancendos-verdict-sweep",
        },
    )
    # The URL is built from the `API` constant, a literal https://api.github.com,
    # so no caller-supplied scheme reaches urlopen.
    with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310 - literal API URL
        return json.loads(response.read().decode("utf-8"))


def _paged(path: str, token: str, *, limit: int = 10) -> list[dict]:
    """Every page of a list endpoint, explicitly rather than with `--paginate`.

    Paged by `per_page=100&page=N` because pagination that stops silently after
    page one is how a sweep comes to report on a fraction of the estate and call
    it the whole.
    """
    joiner = "&" if "?" in path else "?"
    out: list[dict] = []
    for page in range(1, limit + 1):
        chunk = _get(f"{path}{joiner}per_page=100&page={page}", token)
        if not isinstance(chunk, list) or not chunk:
            break
        out.extend(chunk)
        if len(chunk) < 100:
            break
    return out


def _instant(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def gate_conclusion(repo: str, sha: str, token: str) -> tuple[str | None, datetime | None]:
    """The gate's recorded conclusion on `sha`, and when it was recorded.

    The newest run wins when a head carries several, because that is the one
    GitHub shows and the one a reviewer reads.
    """
    runs = _get(f"/repos/{repo}/commits/{sha}/check-runs?per_page=100", token)
    best: tuple[str | None, datetime | None] = (None, None)
    if isinstance(runs, dict):
        for run in runs.get("check_runs") or []:
            if run.get("name") != GATE_NAME:
                continue
            when = _instant(run.get("completed_at"))
            if when is not None and (best[1] is None or when > best[1]):
                best = (run.get("conclusion"), when)
    return best


def sweep(repo: str, token: str, ttl_hours: float, now: datetime) -> list[dict]:
    """One record per head that relies on a gate conclusion, expired or not."""
    heads: list[tuple[str, str]] = []

    default = _get(f"/repos/{repo}", token)
    branch = (default or {}).get("default_branch", "main") if isinstance(default, dict) else "main"
    head = _get(f"/repos/{repo}/commits/{branch}", token)
    if isinstance(head, dict) and head.get("sha"):
        heads.append((branch, head["sha"]))

    for pull in _paged(f"/repos/{repo}/pulls?state=open", token):
        sha = (pull.get("head") or {}).get("sha")
        if sha:
            heads.append((f"#{pull['number']}", sha))

    records = []
    for label, sha in heads:
        conclusion, when = gate_conclusion(repo, sha, token)
        if conclusion != "success" or when is None:
            # Nothing relies on a green here, so there is nothing to expire.
            continue
        age = (now - when).total_seconds() / 3600.0
        records.append(
            {
                "subject": label,
                "sha": sha,
                "recorded_at": when.isoformat().replace("+00:00", "Z"),
                "age_hours": round(age, 1),
                "expired": age > ttl_hours,
                "context": STATUS_CONTEXT,
                "state": "failure" if age > ttl_hours else "success",
                "description": (
                    f"{GATE_NAME} green is {age:.0f}h old (TTL {ttl_hours:g}h); "
                    "re-run the gate — this answer predates today's advisory feed"
                    if age > ttl_hours
                    else f"{GATE_NAME} green is {age:.0f}h old, within the {ttl_hours:g}h TTL"
                )[:140],
            }
        )
    return records


def main(argv: list[str] | None = None) -> int:
    """Measure the relied-upon verdicts and print the plan. See the module docstring."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--repo", required=True, help="owner/name")
    parser.add_argument(
        "--ttl-hours",
        type=float,
        default=DEFAULT_TTL_HOURS,
        help=(
            f"age at which a recorded pass stops counting ({DEFAULT_TTL_HOURS:g}h, "
            "the interval supply-chain-watch.yml already commits to)"
        ),
    )
    parser.add_argument(
        "--expired-only",
        action="store_true",
        help="print only the heads whose verdict has expired",
    )
    args = parser.parse_args(argv)

    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if not token:
        print(
            "Verdict sweep: UNKNOWN — no GITHUB_TOKEN, so no head was measured. "
            "This is not a pass.",
            file=sys.stderr,
        )
        return 2

    # `not x > 0` rejects NaN as well as zero and negatives, because every
    # comparison against NaN is False. Spelled this way round deliberately: the
    # earlier `x != x` NaN idiom said the same thing and read as a mistake.
    if not args.ttl_hours > 0:
        print("Verdict sweep: UNKNOWN — --ttl-hours must be positive.", file=sys.stderr)
        return 2

    try:
        records = sweep(args.repo, token, args.ttl_hours, datetime.now(timezone.utc))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError) as exc:
        print(
            f"Verdict sweep: UNKNOWN — the API could not be read ({exc}). "
            "A sweep that could not look is not a sweep that found nothing.",
            file=sys.stderr,
        )
        return 2

    expired = [r for r in records if r["expired"]]
    shown = expired if args.expired_only else records
    for record in shown:
        print(json.dumps(record, sort_keys=True))

    print(
        f"\nVerdict sweep: {len(records)} head(s) rely on a recorded "
        f"{GATE_NAME} green; {len(expired)} expired against a {args.ttl_hours:g}h TTL.",
        file=sys.stderr,
    )
    return 1 if expired else 0


if __name__ == "__main__":
    sys.exit(main())
