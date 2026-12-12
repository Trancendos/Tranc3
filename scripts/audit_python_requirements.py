"""Run the existing pip-audit scanner strictly for each selected manifest."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path


def audit(paths: list[str]) -> int:
    root = Path.cwd().resolve()
    failed = not paths
    for name in dict.fromkeys(paths):
        path = (root / name).resolve()
        if (
            not path.is_relative_to(root)
            or not path.is_file()
            or not path.name.startswith("requirements")
            or path.suffix != ".txt"
        ):
            print("Invalid requirements manifest", file=sys.stderr)
            failed = True
            continue
        try:
            result = subprocess.run(
                [sys.executable, "-m", "pip_audit", "--strict", "-r", str(path)],
                check=False,
                timeout=300,
            )
            failed |= result.returncode != 0
        except (OSError, subprocess.TimeoutExpired):
            print("Dependency audit unavailable", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    sys.exit(audit(sys.argv[1:]))
