"""Where this repository ends, every counting control must stop.

Some jobs check out with `submodules: recursive` and most do not. Measured
across both workflow trees, 123 checkout steps as of 2026-12-06: **6 of 123** pass it
— in `.github` (the tree that actually runs) `ci.yml`'s `topology` and `test`
jobs and `test.yml`'s `test` job; in the dormant `.forgejo` tree `ci.yml`'s
`full-suite` and the two CranBania sync workflows. `submodule-pins.yml` sets
it `false` on purpose. So before `src/immune/repo.py` existed, the suppression
ratchet, the bandit ratchet and the disposition-premise checker all measured a
larger tree in those jobs than anywhere else — and the ceilings recorded in a
normal worktree failed there for a reason nobody's diff had caused. Measured
on #1403: `Pytest` red on `5a309946` while every other job on the same commit,
and `main`, were green.

(This file said "`ci.yml`'s Pytest job is the only one" until the set was
counted, and the first count said three because it globbed one tree. The
consequence was right both times and the set was not, which is why the set and
both denominators are now derived in a test rather than written down.)

Each case here plants a file where a submodule would be and asserts the
control ignores it. The boundary itself is derived from GITLINKS, so a
submodule added later is excluded without anyone remembering to -- and a
`.gitmodules` entry that is only a declaration excludes nothing. That second
half matters: reading the file alone let a change assert `path = src` and drop
every file under `src/` out of three ratchets at once (cubic, #1403), so the
fixtures below build real repositories with real gitlinks rather than writing
a text file and hoping.
"""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import src.immune.repo as repo_module
from src.immune.repo import (
    declared_non_gitlinks,
    declared_paths,
    inside_submodule,
    submodule_paths,
    undeclared_gitlinks,
)

ROOT = Path(__file__).resolve().parents[1]


def _repo_with_gitlinks(
    root: Path, *paths: str, declare: bool = True, object_format: str = "sha1"
) -> Path:
    """A real git repository with a real gitlink at each of `paths`.

    `git update-index --cacheinfo 160000` records a gitlink without needing an
    actual nested clone, which is exactly the structure `submodule_paths` reads
    and the thing a `.gitmodules` line cannot fake.

    `object_format` exists because an object id is 40 hex characters under
    SHA-1 and 64 under SHA-256, and both readers of a gitlink parse that id
    with a pattern. A fixture that can only build SHA-1 repositories cannot
    catch a pattern that accepts only SHA-1.
    """
    # SCRUBBED ENV for every git call below. These commands must act on `root`
    # and nothing else, and `-C`/a path argument does not win against an
    # inherited GIT_DIR or GIT_INDEX_FILE -- probed in `src/immune/repo.py`.
    # A pre-commit hook sets exactly those, and `.pre-commit-config.yaml` runs
    # two of this estate's checkers, so an unscrubbed fixture could have staged
    # its synthetic gitlinks into the REAL index. Raised by coderabbit on #1403.
    env = {k: v for k, v in os.environ.items() if k not in repo_module._GIT_LOCATION_VARS}
    subprocess.run(
        ["git", "init", "-q", f"--object-format={object_format}", str(root)],
        check=True,
        timeout=30,
        env=env,
    )
    width = 64 if object_format == "sha256" else 40
    for i, path in enumerate(paths):
        sha = f"{i + 1:0{width}x}"
        subprocess.run(
            [
                "git",
                "-C",
                str(root),
                "update-index",
                "--add",
                "--cacheinfo",
                f"160000,{sha},{path}",
            ],
            check=True,
            timeout=30,
            env=env,
        )
    # COMMITTED, not merely staged, because the two readers of a gitlink read
    # different places: `src/immune/repo.py` asks the INDEX (`ls-files
    # --stage`, which is what is checked out now) and
    # `scripts/validate_submodule_pins.py` asks the COMMIT (`ls-tree -r HEAD`,
    # which is what the pin is). Both are right for their own question and they
    # agree in any real checkout -- but a fixture that stages without
    # committing has an empty HEAD, so the validator saw no gitlinks at all and
    # called every declaration unbacked. The fixture was the unrealistic part.
    subprocess.run(
        [
            "git",
            "-C",
            str(root),
            "-c",
            "user.email=t@e.invalid",
            "-c",
            "user.name=t",
            "commit",
            "-q",
            "-m",
            "fixture",
            "--no-verify",
        ],
        check=True,
        timeout=30,
        env=env,
    )
    if declare:
        (root / ".gitmodules").write_text(
            "".join(
                f'[submodule "{path}"]\n\tpath = {path}\n\turl = https://example.invalid/{i}.git\n'
                for i, path in enumerate(paths)
            ),
            encoding="utf-8",
        )
    return root


def _load(name: str, relative: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


# --- the boundary itself ---------------------------------------------------


def test_this_repository_declares_its_submodules():
    """A fact about the tree, asserted so the tests below mean something."""
    assert submodule_paths(ROOT) == {"compliance/magna-carta", "workers/cranbania"}


def test_a_tree_with_no_gitmodules_excludes_nothing(tmp_path):
    """Empty is the right answer, not a guess at what might be a submodule."""
    assert submodule_paths(tmp_path) == frozenset()


def test_the_boundary_is_derived_not_hardcoded(tmp_path):
    _repo_with_gitlinks(tmp_path, "vendor/thing")
    assert submodule_paths(tmp_path) == {"vendor/thing"}


def test_a_declaration_with_no_gitlink_excludes_nothing(tmp_path):
    """THE EVASION. `.gitmodules` is repository content; a gitlink is
    repository structure. Reading the file alone meant a change could name
    `src` and remove it from the suppression ratchet, the bandit ceiling and
    the SEC-006/020/021 manifest scans in one line. Raised by cubic on #1403.
    """
    _repo_with_gitlinks(tmp_path, "vendor/real")
    (tmp_path / ".gitmodules").write_text(
        '[submodule "vendor/real"]\n\tpath = vendor/real\n\turl = https://example.invalid/0.git\n'
        '[submodule "fake"]\n\tpath = src\n\turl = https://example.invalid/fake.git\n',
        encoding="utf-8",
    )
    assert submodule_paths(tmp_path) == {"vendor/real"}
    assert inside_submodule("src/immune/repo.py", submodule_paths(tmp_path)) is False
    # Reported, not merely distrusted -- so the shape is visible to a reader.
    assert declared_non_gitlinks(tmp_path) == {"src"}
    assert declared_paths(tmp_path) == {"vendor/real", "src"}


def test_a_gitlink_with_no_declaration_is_still_a_boundary(tmp_path):
    """The other direction. Git records it, so it IS another repository; the
    missing entry is a defect `validate_submodule_pins.py` already fails on,
    not a reason to start counting its files here."""
    _repo_with_gitlinks(tmp_path, "vendor/thing", declare=False)
    assert submodule_paths(tmp_path) == {"vendor/thing"}
    assert undeclared_gitlinks(tmp_path) == {"vendor/thing"}


def test_a_tree_that_is_not_a_repository_excludes_nothing(tmp_path):
    """No gitlinks to read means no exclusions, never invented ones. A
    boundary that cannot be established must not become one."""
    (tmp_path / ".gitmodules").write_text(
        '[submodule "x"]\n\tpath = anything\n\turl = https://example.invalid/x.git\n',
        encoding="utf-8",
    )
    assert submodule_paths(tmp_path) == frozenset()
    assert declared_non_gitlinks(tmp_path) == frozenset()


def test_matching_is_segment_wise_not_a_string_prefix():
    """`workers/cranbania` must not swallow a sibling `workers/cranbania-notes`."""
    subs = frozenset({"workers/cranbania"})
    assert inside_submodule("workers/cranbania/app/x.py", subs)
    assert inside_submodule("workers/cranbania", subs)
    assert not inside_submodule("workers/cranbania-notes/x.py", subs)
    assert not inside_submodule("workers/other/x.py", subs)


# --- the controls that depend on it ----------------------------------------


def test_the_suppression_ratchet_ignores_a_submodule_file(tmp_path):
    """A suppression in CranBania is CranBania's to adjudicate."""
    cis = _load("cis_boundary", "scripts/check_inert_suppressions.py")
    (tmp_path / "pyproject.toml").write_text(
        '[tool.ruff.lint]\nselect = ["E", "F"]\n', encoding="utf-8"
    )
    # A real gitlink, not just a declaration: that is what the boundary reads.
    _repo_with_gitlinks(tmp_path, "workers/sub")
    (tmp_path / "mine.py").write_text("x = 1  # " + "no" + "qa: ABC001\n", encoding="utf-8")
    sub = tmp_path / "workers" / "sub"
    sub.mkdir(parents=True)
    (sub / "theirs.py").write_text("y = 2  # " + "no" + "qa: ABC002\n", encoding="utf-8")

    inert, _bare, _live, unreadable = cis.scan(tmp_path)
    assert unreadable == []
    shown = {s.path for s in inert}
    assert shown == {"mine.py"}, shown


def test_the_bandit_scope_guard_demands_every_submodule_be_excluded(tmp_path):
    """`[tool.bandit] exclude_dirs` and `.gitmodules` cannot be left to drift.

    `workers/cranbania` sits under the `workers` target, so an unexcluded
    submodule there is scanned into this repository's ceiling — in the one job
    that checks it out, and nowhere else.
    """
    cbc = _load("cbc_boundary", "scripts/check_bandit_coverage.py")
    # A real gitlink, not just a declaration: that is what the boundary reads.
    _repo_with_gitlinks(tmp_path, "workers/sub")
    problems = cbc.submodule_exclusions(tmp_path, ["src", "workers"], ["tests"])
    assert len(problems) == 1
    assert "workers/sub" in problems[0]

    assert cbc.submodule_exclusions(tmp_path, ["src", "workers"], ["tests", "workers/sub"]) == []
    # Outside every scanned target, so nothing to exclude.
    assert cbc.submodule_exclusions(tmp_path, ["src"], ["tests"]) == []


def test_the_real_bandit_config_excludes_every_submodule_under_a_target():
    """The live pair, so this cannot pass on synthetic input alone."""
    cbc = _load("cbc_boundary_real", "scripts/check_bandit_coverage.py")
    targets, excluded = cbc.configured_scope(ROOT / "pyproject.toml")
    assert cbc.submodule_exclusions(ROOT, targets, excluded) == []


def test_the_premise_checker_ignores_a_submodules_manifests(tmp_path, monkeypatch):
    """CranBania declaring `mcp` is not this repository declaring it.

    Without the boundary, SEC-006 and SEC-021 both reported
    `workers/cranbania/requirements.txt` and `workers/cranbania/pyproject.toml`
    as runtime declarations of nltk and mcp. Measured by disabling it.
    """
    cdp = _load("cdp_boundary", "scripts/check_disposition_premises.py")
    # A real gitlink, not just a declaration: that is what the boundary reads.
    _repo_with_gitlinks(tmp_path, "workers/sub")
    sub = tmp_path / "workers" / "sub"
    sub.mkdir(parents=True)
    (sub / "requirements.txt").write_text("mcp==1.29.0\nnltk==3.10.3\n", encoding="utf-8")
    (sub / "pyproject.toml").write_text(
        '[project]\nname = "sub"\ndependencies = ["mcp==1.30.0"]\n', encoding="utf-8"
    )
    (sub / "uses.py").write_text("import mcp\n", encoding="utf-8")

    monkeypatch.setattr(cdp, "ROOT", tmp_path)
    cdp._boundary_reader.cache_clear()
    try:
        assert cdp._runtime_declarations("mcp") == []
        assert cdp._runtime_declarations("nltk") == []
        assert cdp._mcp_import_sites() == []
    finally:
        cdp._boundary_reader.cache_clear()


def test_the_premise_checker_still_sees_this_repositorys_own_files(tmp_path, monkeypatch):
    """The control. A boundary that hid everything would pass for free."""
    cdp = _load("cdp_boundary_control", "scripts/check_disposition_premises.py")
    # A real gitlink, not just a declaration: that is what the boundary reads.
    _repo_with_gitlinks(tmp_path, "workers/sub")
    (tmp_path / "requirements.txt").write_text("mcp==1.29.0\n", encoding="utf-8")
    (tmp_path / "ours.py").write_text("import mcp\n", encoding="utf-8")

    monkeypatch.setattr(cdp, "ROOT", tmp_path)
    cdp._boundary_reader.cache_clear()
    try:
        assert cdp._runtime_declarations("mcp") == ["requirements.txt:1"]
        assert len(cdp._mcp_import_sites()) == 1
    finally:
        cdp._boundary_reader.cache_clear()


# --- the cost of asking -------------------------------------------------


def test_the_boundary_is_read_once_per_root(tmp_path, monkeypatch):
    """REGRESSION, and a measured one. The first version of `_gitlinks` spawned
    `git ls-files` on every call, and `check_disposition_premises._in_submodule`
    calls it per path inside a tree walk: 1,771 spawns for `check_sec_021()`
    alone at ~4ms each, with SEC-006 and SEC-020 walking the tree as well.
    Reading `.gitmodules` per call was wasteful; spawning a process per call
    added roughly twenty seconds to the production gate for a function whose
    answer never changes mid-run. Raised by cubic on #1403."""
    import src.immune.repo as repo

    repo.reset_boundary_cache()
    _repo_with_gitlinks(tmp_path, "vendor/thing")

    spawns = {"n": 0}
    real = repo._git

    def counting(root, *args):
        spawns["n"] += 1
        return real(root, *args)

    monkeypatch.setattr(repo, "_git", counting)
    first = repo.submodule_paths(tmp_path)
    after_first = spawns["n"]
    for _ in range(50):
        assert repo.submodule_paths(tmp_path) == first
    assert after_first >= 1, "the first call must actually ask git"
    assert spawns["n"] == after_first, (
        f"asked git {spawns['n'] - after_first} more times for the same root"
    )
    repo.reset_boundary_cache()


def test_resetting_the_cache_re_reads_the_tree(tmp_path, monkeypatch):
    """The cache has a stated lifetime, so the escape hatch has to work.

    Asserting the same value either side of the reset proved nothing: a
    `reset_boundary_cache()` that did nothing at all would pass, because both
    calls would return the one cached answer. Raised by cubic on #1403. So
    this counts git invocations across the reset AND changes the tree, which
    is the only way to tell a cleared cache from a stale one.
    """
    import src.immune.repo as repo

    repo.reset_boundary_cache()
    _repo_with_gitlinks(tmp_path, "vendor/first")

    spawns = {"n": 0}
    real = repo._git

    def counting(root, *args):
        spawns["n"] += 1
        return real(root, *args)

    monkeypatch.setattr(repo, "_git", counting)

    assert repo.submodule_paths(tmp_path) == {"vendor/first"}
    after_first = spawns["n"]
    assert repo.submodule_paths(tmp_path) == {"vendor/first"}
    assert spawns["n"] == after_first, "the second call must come from the cache"

    # Add a second gitlink, then clear. A no-op reset would still answer
    # {"vendor/first"} from the cache and spawn nothing.
    subprocess.run(
        [
            "git",
            "-C",
            str(tmp_path),
            "update-index",
            "--add",
            "--cacheinfo",
            f"160000,{2:040x},vendor/second",
        ],
        check=True,
        timeout=30,
        # Scrubbed for the same reason as the fixture's own calls.
        env={k: v for k, v in os.environ.items() if k not in repo_module._GIT_LOCATION_VARS},
    )
    repo.reset_boundary_cache()
    assert repo.submodule_paths(tmp_path) == {"vendor/first", "vendor/second"}
    assert spawns["n"] > after_first, "the reset must make the next call ask git again"
    repo.reset_boundary_cache()


def test_an_inherited_git_dir_cannot_redirect_the_boundary(tmp_path, monkeypatch):
    """REGRESSION. `-C root` DOES NOT WIN against an inherited GIT_DIR.

    Probed before the fix, in an empty repository:

        GIT_DIR=../real/.git git -C . ls-files --stage
        160000 0a72869d... 0   vendor/REALLINK

    — the OTHER repository's gitlink, reported for a tree that has none. A
    pre-commit hook exports exactly these variables and
    `.pre-commit-config.yaml` runs two of this estate's checkers, so the
    boundary could have been read from the wrong index and `_gitlinks_for`
    would have cached it for the rest of the process. An ordinary directory
    reported as a gitlink drops its files from the suppression ratchet and
    from bandit's scope. Raised by coderabbit on #1403.
    """
    import src.immune.repo as repo

    elsewhere = tmp_path / "elsewhere"
    empty = tmp_path / "empty"
    _repo_with_gitlinks(elsewhere, "vendor/REALLINK")
    # `git init` alone, not the fixture: the fixture always commits, and an
    # empty repository has nothing to commit. `submodule_paths` reads the
    # INDEX, so an initialised repository with an empty index is exactly the
    # subject here -- a tree whose honest answer is "no gitlinks".
    empty.mkdir()
    # Scrubbed, like `_repo_with_gitlinks`. An *ambient* GIT_DIR -- which the
    # pre-commit hook named above exports -- redirects `git init` away from
    # `empty/.git` altogether: probed, no `.git` is created and `rev-parse`
    # reports "not a git repository". The assertion below would then hold
    # without an empty repository ever having existed, which is this file's
    # own subject turned on itself. Raised by cubic on #1403.
    subprocess.run(
        ["git", "init", "-q", str(empty)],
        check=True,
        timeout=30,
        env={k: v for k, v in os.environ.items() if k not in repo_module._GIT_LOCATION_VARS},
    )
    # The premise, asserted rather than assumed: a scrub that silently stopped
    # working would otherwise leave this test passing for the wrong reason.
    assert (empty / ".git").is_dir(), (
        "premise failed: `git init` created no empty/.git, so the assertion "
        "below would pass without an empty repository to read"
    )

    monkeypatch.setenv("GIT_DIR", str(elsewhere / ".git"))
    monkeypatch.setenv("GIT_INDEX_FILE", str(elsewhere / ".git" / "index"))
    repo.reset_boundary_cache()
    try:
        assert repo.submodule_paths(empty) == frozenset(), (
            "the boundary read another repository's index through GIT_DIR"
        )
        # And the real one still reads correctly with those variables set.
        assert repo.submodule_paths(elsewhere) == {"vendor/REALLINK"}
    finally:
        repo.reset_boundary_cache()


def test_the_jobs_that_check_out_submodules_are_the_ones_named_here():
    """The set named in this file's header, and in the two ratchets, is DERIVED.

    Three documents named it and all three had it wrong the same way --
    "ci.yml's Pytest job is the only one" -- because nobody had counted. The
    first attempt at this assertion was ALSO wrong: it said three, having
    globbed only `.github/workflows`, and this test is what caught that. Both
    trees matter and job ids collide between them (`ci.yml` exists in each), so
    the key carries its tree.

    If this fails, the workflows changed: update the three statements rather
    than the assertion.
    """
    import yaml

    found = set()
    checkouts = {".github/workflows": 0, ".forgejo/workflows": 0}
    for tree in checkouts:
        # BOTH suffixes: globbing `*.yml` alone let a `.yaml`-suffixed
        # workflow evade this census silently, which is the same defect class
        # the test exists to catch. Raised by cubic on #1403.
        paths = sorted(set((ROOT / tree).glob("*.yml")) | set((ROOT / tree).glob("*.yaml")))
        for path in paths:
            parsed = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(parsed, dict):
                continue
            for job_id, job in (parsed.get("jobs") or {}).items():
                for step in job.get("steps") or []:
                    if not isinstance(step, dict) or "checkout" not in str(step.get("uses", "")):
                        continue
                    checkouts[tree] += 1
                    if ((step.get("with") or {}).get("submodules")) == "recursive":
                        found.add(f"{tree.split('/')[0]}:{path.name}/{job_id}")

    assert found == {
        ".github:ci.yml/topology",
        ".github:ci.yml/test",
        ".github:test.yml/test",
        ".forgejo:ci.yml/full-suite",
        ".forgejo:matrix-suites-cranbania-sync.yml/sync",
        ".forgejo:sync-cranbania-submodule.yml/sync",
    }, (
        "the set of jobs checking out submodules has changed; three docstrings "
        "name it (this file's header, check_inert_suppressions._python_files, "
        f"check_bandit_coverage.submodule_exclusions) and must be updated: {sorted(found)}"
    )
    # The denominators the statements quote, so "6 of 123" cannot quietly
    # become "6 of 300" and still read as a measurement. 122 -> 123 on
    # 2026-12-06: `.github/workflows/verdict-sweep.yml` added one checkout, and
    # this assertion is what required the three docstrings to be corrected with
    # it rather than left reading 122. It does not check out submodules, so the
    # numerator is unchanged.
    assert checkouts == {".github/workflows": 45, ".forgejo/workflows": 78}, checkouts


# --- the other half: the validator that refuses the evasion --------------


def test_the_pin_validator_refuses_a_declaration_with_no_gitlink(tmp_path, monkeypatch, capsys):
    """`validate_submodule_pins.py` iterated the GITLINKS and asked of each
    whether `.gitmodules` gave it a URL; the reverse was never asked, so an
    entry naming a path that is no submodule sat in its `urls` map unread.
    That is the declaration half of the evasion above, and it is refused here
    as well as distrusted in `repo.py` -- one place reports the shape, another
    rejects it."""
    vsp = _load("vsp_boundary", "scripts/validate_submodule_pins.py")
    _repo_with_gitlinks(tmp_path, "vendor/real")
    (tmp_path / ".gitmodules").write_text(
        '[submodule "vendor/real"]\n\tpath = vendor/real\n\turl = https://example.invalid/0.git\n'
        '[submodule "fake"]\n\tpath = src\n\turl = https://example.invalid/fake.git\n',
        encoding="utf-8",
    )
    # ROOT alone, no chdir: `_run` already passes `cwd=ROOT`, so the relative
    # `.gitmodules` resolves against the patched root. Changing the process
    # directory instead broke conftest's own relative log path -- a test that
    # moves the cwd out from under the suite is its own hazard.
    monkeypatch.setattr(vsp, "ROOT", tmp_path)

    # `main()` reads sys.argv rather than taking argv, so the flags are set
    # there rather than passed.
    monkeypatch.setattr(sys, "argv", ["validate_submodule_pins.py"])
    assert vsp.main() == 1
    out = capsys.readouterr().out
    assert "no gitlink behind it" in out
    assert "src" in out


def test_the_pin_validator_refuses_a_declaration_with_a_path_and_no_url(
    tmp_path, monkeypatch, capsys
):
    """REGRESSION. The check above was built from the keys of `_submodule_urls`,
    which keeps a section only when it has BOTH `path` and `url` -- so

        [submodule "nourl"]
            path = src

    was dropped before the check could see it and passed silently. Measured by
    appending exactly that to this repository's own `.gitmodules`: the
    validator printed the two real submodules and exited 0. The spelling with
    no url is the cheaper evasion, not the harder one. Raised by coderabbit on
    #1403."""
    vsp = _load("vsp_nourl", "scripts/validate_submodule_pins.py")
    _repo_with_gitlinks(tmp_path, "vendor/real")
    (tmp_path / ".gitmodules").write_text(
        '[submodule "vendor/real"]\n\tpath = vendor/real\n\turl = https://example.invalid/0.git\n'
        '[submodule "nourl"]\n\tpath = src\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(vsp, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["validate_submodule_pins.py"])
    assert vsp.main() == 1
    assert "src" in capsys.readouterr().out


def test_the_pin_validator_normalises_a_trailing_slash_in_a_declaration(
    tmp_path, monkeypatch, capsys
):
    """`path = src/` and `path = src` name the same directory, and `repo.py`
    strips the slash when it compares them. Refusing one spelling and not the
    other would leave the evasion open under a character nobody reads."""
    vsp = _load("vsp_slash", "scripts/validate_submodule_pins.py")
    _repo_with_gitlinks(tmp_path, "vendor/real")
    (tmp_path / ".gitmodules").write_text(
        '[submodule "vendor/real"]\n\tpath = vendor/real\n\turl = https://example.invalid/0.git\n'
        '[submodule "slash"]\n\tpath = src/\n\turl = https://example.invalid/s.git\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(vsp, "ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", ["validate_submodule_pins.py"])
    assert vsp.main() == 1
    out = capsys.readouterr().out
    # The EXACT reported path, not `"src" in out`: `src/` contains `src`, so
    # the loose assertion passed whether or not the slash was stripped and
    # tested nothing it claimed to. Raised by cubic on #1403.
    assert "✗ src —" in out, out
    # Scoped to the reported line: the help text below it names
    # `src/immune/repo.py`, so a bare `"src/" not in out` fails on prose.
    assert "✗ src/" not in out, out


def test_the_validator_reads_a_sha256_repositorys_pins(tmp_path, monkeypatch, capsys):
    """REGRESSION. `_recorded_pins()` matched `[0-9a-f]{40}` only, so in a
    SHA-256 repository (`git init --object-format=sha256`, 64-character object
    ids) it returned an empty map -- and the unbacked-declaration check then
    reported every healthy submodule as having no gitlink and exited 1.
    Probed on a real SHA-256 repository before the fix. A guard against a
    silent evasion had become a false refusal nobody could satisfy; `repo.py`'s
    own pattern was widened for this and the validator's copy was missed.
    Raised by cubic on #1403."""
    vsp = _load("vsp_sha256", "scripts/validate_submodule_pins.py")
    try:
        _repo_with_gitlinks(tmp_path, "vendor/real", object_format="sha256")
    except subprocess.CalledProcessError as exc:  # pragma: no cover - old git
        # ONLY an unsupported `git init --object-format=sha256` is a skip. The
        # bare except caught a failing `update-index` or `commit` too, so a
        # broken fixture would have removed this regression test silently --
        # a test that cannot run reporting the same nothing as a test that
        # passed. Raised by cubic on #1403.
        if "init" not in exc.cmd or "--object-format=sha256" not in exc.cmd:
            raise
        pytest.skip("this git does not support --object-format=sha256")
    (tmp_path / ".gitmodules").write_text(
        '[submodule "vendor/real"]\n\tpath = vendor/real\n\turl = https://example.invalid/0.git\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(vsp, "ROOT", tmp_path)

    pins = vsp._recorded_pins()
    assert set(pins) == {"vendor/real"}, pins
    assert len(next(iter(pins.values()))) == 64

    # And the declaration therefore reads as BACKED: no false refusal. Asserted
    # on the PARSED payload, not on the absence of a prose phrase -- in `--json`
    # mode that phrase is absent either way, so the looser check would have
    # passed on the broken code too.
    #
    # `_is_reachable` is STUBBED. Past the unbacked check, `main()` fetches
    # every declared url, and this fixture's url is deliberately fake: the real
    # call blocks until the validator's 90-second timeout and makes the suite
    # depend on network behaviour. Observed in this container as a proxy
    # refusal for `example.invalid:443`. The claim under test is the pin
    # parsing, not reachability. Raised by cubic on #1403.
    monkeypatch.setattr(vsp, "_is_reachable", lambda url, sha: (True, ""))
    monkeypatch.setattr(sys, "argv", ["validate_submodule_pins.py", "--json"])
    vsp.main()
    payload = json.loads(capsys.readouterr().out)
    assert payload.get("unbacked", []) == [], payload


def test_the_validators_json_mode_stays_machine_readable(tmp_path, monkeypatch, capsys):
    """REGRESSION. `--json` is documented as machine-readable and the refusal
    above returned before the JSON branch, so a caller parsing the output saw
    an empty stream and a bare non-zero exit -- a failure it could not name.
    Raised by cubic on #1403."""
    import json as json_mod

    vsp = _load("vsp_json", "scripts/validate_submodule_pins.py")
    _repo_with_gitlinks(tmp_path, "vendor/real")
    (tmp_path / ".gitmodules").write_text(
        '[submodule "vendor/real"]\n\tpath = vendor/real\n\turl = https://example.invalid/0.git\n'
        '[submodule "fake"]\n\tpath = src\n\turl = https://example.invalid/fake.git\n',
        encoding="utf-8",
    )
    # ROOT alone, no chdir: `_run` already passes `cwd=ROOT`, so the relative
    # `.gitmodules` resolves against the patched root. Changing the process
    # directory instead broke conftest's own relative log path -- a test that
    # moves the cwd out from under the suite is its own hazard.
    monkeypatch.setattr(vsp, "ROOT", tmp_path)

    monkeypatch.setattr(sys, "argv", ["validate_submodule_pins.py", "--json"])
    assert vsp.main() == 1
    payload = json_mod.loads(capsys.readouterr().out)
    assert payload["unbacked"] == ["src"]
    assert payload["broken"] == 1


def test_the_pin_validator_scrubs_the_same_vars_as_the_boundary():
    """The two lists of git location variables must stay identical.

    `scripts/validate_submodule_pins.py` duplicates `_GIT_LOCATION_VARS`
    instead of importing it, because it is deliberately stdlib-only and the
    import would make it need PyYAML. Duplication is the right call there, and
    this is where its price is paid: a variable added to the boundary and not
    to the validator would leave the validator reading another repository's
    index under a pre-commit hook, reporting real pins as unbacked -- measured,
    not supposed, on #1403.
    """
    vsp = _load("vsp_scrub", "scripts/validate_submodule_pins.py")
    assert vsp._GIT_LOCATION_VARS == repo_module._GIT_LOCATION_VARS, (
        "the validator and the boundary disagree about which variables to scrub"
    )
