"""Fixture manifest integrity: documented hashes must match reality.

The manifest is a compliance artifact claiming fixtures are self-generated
and documented. An unverified manifest would be publication-risk theater.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
MEDIA_SUFFIXES = {".wav"}
ANNOTATION_SUFFIX = ".annotations.json"


def load_manifest() -> dict[str, dict]:
    manifest = json.loads((REPO / "fixtures" / "manifest.json").read_text(encoding="utf-8"))
    return {entry["path"]: entry for entry in manifest["files"]}


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def test_every_manifest_entry_exists_with_matching_hash_and_license_fields():
    entries = load_manifest()
    assert len(entries) >= 8, "manifest must document the generated fixture set"
    mismatched = []
    for relative, entry in entries.items():
        path = REPO / relative
        for field in ("license", "source"):
            if not str(entry.get(field, "")).strip():
                mismatched.append((relative, f"empty {field}"))
        if not path.is_file():
            if entry.get("in_repo", True):
                mismatched.append((relative, "missing file"))
            continue
        if sha256(path) != entry["sha256"]:
            mismatched.append((relative, "hash mismatch"))
    assert not mismatched, f"fixture manifest integrity failures: {mismatched}"


def test_all_media_and_annotation_fixtures_are_documented():
    entries = load_manifest()
    undocumented = []
    for path in sorted((REPO / "fixtures" / "generated").iterdir()):
        if not path.is_file():
            continue
        name = path.name
        is_media = path.suffix.lower() in MEDIA_SUFFIXES
        is_annotation = name.endswith(ANNOTATION_SUFFIX)
        if not (is_media or is_annotation):
            continue
        relative = f"fixtures/generated/{name}"
        if relative not in entries:
            undocumented.append(relative)
    assert not undocumented, f"media fixtures missing from manifest.json: {undocumented}"
