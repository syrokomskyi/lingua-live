"""Guard the third-party inventory against dependency drift.

The inventory is a compliance artifact: if the frozen dependency set changes
without updating it, the publication review would silently lose accuracy.
This test does not prove legal compliance; it proves the machine-readable
inventory is in sync with the locked environment it claims to describe.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def normalize(name: str) -> str:
    """PEP 503 normalization so lock and inventory spelling variants compare equal."""
    return re.sub(r"[-_.]+", "-", name.lower())


def locked_packages() -> dict[str, str]:
    with (REPO / "uv.lock").open("rb") as fh:
        data = tomllib.load(fh)
    return {normalize(pkg["name"]): pkg["version"] for pkg in data["package"]}


def inventory_rows() -> dict[str, str]:
    text = (REPO / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    rows: dict[str, str] = {}
    for line in text.splitlines():
        match = re.match(r"^\| ([^|]+) \| ([0-9][^| ]*) \|", line)
        if match:
            rows[normalize(match.group(1).strip())] = match.group(2).strip()
    return rows


def test_every_locked_package_is_inventoried_with_exact_version():
    locked = locked_packages()
    rows = inventory_rows()
    assert len(rows) >= 20, "inventory table parsing must find the package rows"
    missing = sorted((name, version) for name, version in locked.items() if name not in rows)
    assert not missing, f"locked packages missing from THIRD_PARTY_NOTICES.md: {missing}"
    mismatched = sorted(
        (name, locked[name], rows[name])
        for name in locked
        if name in rows and rows[name] != locked[name]
    )
    assert not mismatched, (
        f"inventory versions diverge from uv.lock (name, locked, inventoried): {mismatched}"
    )


def test_no_stale_inventory_rows_for_removed_packages():
    locked = locked_packages()
    rows = inventory_rows()
    stale = sorted(name for name in rows if name not in locked)
    assert not stale, f"inventory rows without a locked package (stale or typo): {stale}"


def test_license_metadata_present_for_every_row():
    text = (REPO / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")
    incomplete = []
    for line in text.splitlines():
        match = re.match(r"^\| ([^|]+) \| [0-9][^| ]* \| ([^|]*) \|", line)
        if match and not match.group(2).strip():
            incomplete.append(match.group(1).strip())
    assert not incomplete, f"inventory rows without license metadata: {incomplete}"
