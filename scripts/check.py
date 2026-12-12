"""Single-command verification gate for the repository.

Runs every check that must be green before a commit, with correct exit-code
propagation — the failure mode this prevents is verification results being
swallowed by shell chains before a commit. Usage:

    ./.venv/Scripts/python.exe scripts/check.py          # fast gate (lint/format/compile)
    ./.venv/Scripts/python.exe scripts/check.py --tests  # additionally the full test suite
"""

from __future__ import annotations

import compileall
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
PYTHON = REPO / ".venv" / "Scripts" / "python.exe"
if not PYTHON.exists():
    PYTHON = Path(sys.executable)


def run(label: str, cmd: list[str]) -> bool:
    print(f"-- {label}")
    completed = subprocess.run(cmd, cwd=REPO)
    if completed.returncode != 0:
        print(f"FAILED: {label} (exit {completed.returncode})")
        return False
    return True


def main() -> int:
    ok = True
    ok &= run("ruff check", [str(PYTHON), "-m", "ruff", "check", "src", "tests", "scripts"])
    ok &= run(
        "ruff format --check",
        [str(PYTHON), "-m", "ruff", "format", "--check", "src", "tests", "scripts"],
    )
    if not compileall.compile_dir(str(REPO / "src"), quiet=1):
        print("FAILED: compileall src")
        ok = False
    ok &= run("uv lock --check", ["uv", "lock", "--check"])
    if "--tests" in sys.argv:
        ok &= run("pytest", [str(PYTHON), "-m", "pytest", "-q"])
    if not ok:
        print("VERIFY FAILED")
        return 1
    print("VERIFY OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
