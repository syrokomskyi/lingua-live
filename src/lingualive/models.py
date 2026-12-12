"""Verified immutable local model artifacts."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ModelFile:
    path: str
    sha256: str
    size: int


@dataclass(frozen=True, slots=True)
class ModelArtifact:
    id: str
    kind: str
    revision: str
    license: str
    source: str
    files: tuple[ModelFile, ...]


def sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def load_manifest(path: Path) -> dict[str, ModelArtifact]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    artifacts: dict[str, ModelArtifact] = {}
    for item in raw.get("artifacts", []):
        files = tuple(
            ModelFile(path=f["path"], sha256=f["sha256"].lower(), size=int(f["size"]))
            for f in item.get("files", [])
        )
        artifact = ModelArtifact(
            id=item["id"],
            kind=item["kind"],
            revision=item["revision"],
            license=item["license"],
            source=item["source"],
            files=files,
        )
        artifacts[artifact.id] = artifact
    return artifacts


def verify_artifact(artifact: ModelArtifact, root: Path) -> tuple[bool, list[str]]:
    errors: list[str] = []
    base = root / artifact.id
    for file in artifact.files:
        path = base / file.path
        if not path.exists():
            errors.append(f"missing {artifact.id}/{file.path}")
            continue
        size = path.stat().st_size
        if size != file.size:
            errors.append(
                f"size mismatch {artifact.id}/{file.path}: expected {file.size}, got {size}"
            )
            continue
        digest = sha256_file(path)
        if digest != file.sha256:
            errors.append(f"sha256 mismatch {artifact.id}/{file.path}")
    return not errors, errors


def require_verified_artifact(artifact: ModelArtifact, root: Path) -> Path:
    ok, errors = verify_artifact(artifact, root)
    if not ok:
        raise FileNotFoundError("model artifact failed verification: " + "; ".join(errors[:6]))
    return root / artifact.id
