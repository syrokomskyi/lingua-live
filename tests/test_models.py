from __future__ import annotations

import pytest

from lingualive.models import (
    ModelArtifact,
    ModelFile,
    require_verified_artifact,
    sha256_file,
    verify_artifact,
)


def test_model_artifact_verification_detects_missing_size_and_hash(tmp_path):
    payload = b"model-bytes"
    import hashlib

    artifact = ModelArtifact(
        id="artifact",
        kind="test",
        revision="rev",
        license="MIT",
        source="test",
        files=(
            ModelFile(
                path="model.bin", sha256=hashlib.sha256(payload).hexdigest(), size=len(payload)
            ),
        ),
    )
    base = tmp_path / "artifact"
    base.mkdir()
    (base / "model.bin").write_bytes(payload)
    ok, errors = verify_artifact(artifact, tmp_path)
    assert ok and not errors
    assert require_verified_artifact(artifact, tmp_path) == base

    (base / "model.bin").write_bytes(payload + b"x")
    ok, errors = verify_artifact(artifact, tmp_path)
    assert not ok and "size mismatch" in errors[0]

    bad = ModelArtifact(
        id="artifact",
        kind="test",
        revision="rev",
        license="MIT",
        source="test",
        files=(ModelFile(path="model.bin", sha256="0" * 64, size=len(payload) + 1),),
    )
    ok, errors = verify_artifact(bad, tmp_path)
    assert not ok and any("sha256 mismatch" in item for item in errors)

    (base / "model.bin").unlink()
    with pytest.raises(FileNotFoundError):
        require_verified_artifact(artifact, tmp_path)


def test_sha256_large_file_streaming(tmp_path):
    path = tmp_path / "large.bin"
    path.write_bytes(b"abc" * 1000)
    assert len(sha256_file(path)) == 64
