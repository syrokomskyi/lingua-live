from __future__ import annotations

import json
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from lingualive.app import diagnostics_payload
from lingualive.config import AppConfig, ConfigStore
from lingualive.credentials import WindowsCredentialStore
from lingualive.storage import Storage


def test_windows_credential_manager_roundtrip_and_delete():
    if sys.platform != "win32":
        pytest.skip("Windows Credential Manager is Windows-only")
    store = WindowsCredentialStore()
    profile_id = f"test-{uuid.uuid4()}"
    secret = "test-only-not-a-real-key"
    store.delete_key(profile_id)
    try:
        store.set_key(profile_id, secret)
        assert store.get_key(profile_id) == secret
    finally:
        store.delete_key(profile_id)
    assert store.get_key(profile_id) is None


def test_diagnostics_redact_region_profile_transcript_and_secret_material(tmp_path):
    region_marker = "westus"
    profile_marker = f"profile-marker-{uuid.uuid4()}"
    source_marker = f"source-secret-{uuid.uuid4()}"
    target_marker = f"target-secret-{uuid.uuid4()}"
    cfg = AppConfig(
        azure_region=region_marker,
        profile_id=profile_marker,
        setup_complete=True,
        f0_acknowledged=True,
        cloud_consent=True,
    )
    ConfigStore(tmp_path).save(cfg)
    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title=source_marker,
        target_lang="de",
        source_mode="en",
        profile_id=profile_marker,
    )
    segment_id, _ = storage.add_captured_segment(
        session_id=session_id, start_ms=0, end_ms=100, pcm16le=b"\0" * 320
    )
    assert storage.complete_asr_recognized(
        segment_id=segment_id,
        text=source_marker,
        source_lang="en",
        model_revision="test",
    )
    storage.close()

    payload = diagnostics_payload(tmp_path, tmp_path / "models")
    serialized = json.dumps(payload, ensure_ascii=False)
    for marker in {region_marker, profile_marker, source_marker, target_marker}:
        assert marker not in serialized

    def walk_keys(value):
        if isinstance(value, dict):
            for key, child in value.items():
                yield str(key).lower()
                yield from walk_keys(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk_keys(child)

    for key in walk_keys(payload):
        assert "password" not in key
        assert "token" not in key
        assert key not in {"azure_key", "api_key", "profile_id", "azure_region"}


def test_tracked_repository_has_no_secret_material():
    repo = Path(__file__).resolve().parents[1]
    listing = subprocess.run(
        ["git", "ls-files"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout.splitlines()
    assert listing, "git ls-files must not be empty for the repository secret scan"
    forbidden_names = {
        ".env",
        ".env.local",
        ".env.development",
        ".env.production",
        ".env.test",
    }
    assert not forbidden_names.intersection(listing)

    patterns = [
        re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |PGP )?PRIVATE KEY-----"),
        re.compile(rb"github_pat_[A-Za-z0-9_]{20,}"),
        re.compile(rb"gh[opsru]_[A-Za-z0-9]{20,}"),
        re.compile(rb"sk-[A-Za-z0-9]{20,}"),
        re.compile(rb"AKIA[0-9A-Z]{16}"),
        re.compile(rb"AIza[0-9A-Za-z\-_]{35}"),
        re.compile(rb"xox[baprs]-[A-Za-z0-9-]{20,}"),
    ]
    findings = []
    for relative in listing:
        path = repo / relative
        if not path.is_file() or path.stat().st_size > 25 * 1024 * 1024:
            continue
        data = path.read_bytes()
        for pattern in patterns:
            if pattern.search(data):
                findings.append((relative, pattern.pattern.decode("ascii", "replace")))
    assert not findings, f"possible secret material in tracked files: {findings}"


def test_logging_calls_never_interpolate_transcripts_or_secrets():
    """Static regression guard: logger calls must use safe codes/counts/paths only."""
    src = Path(__file__).resolve().parents[1] / "src" / "lingualive"
    forbidden = re.compile(
        r"(source_text|target_text|transcript|api_key|subscription_key|"
        r"credential|secret|password|token|\bkey\b|\btext\b)",
        re.IGNORECASE,
    )
    findings = []
    for path in sorted(src.rglob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            stripped = line.strip()
            if not re.match(r"(logger|logging)\.(debug|info|warning|error|exception)\(", stripped):
                continue
            if forbidden.search(stripped):
                findings.append(f"{path.name}:{lineno}: {stripped}")
    assert not findings, "logging call arguments must not reference text or secrets:\n" + "\n".join(
        findings
    )


def test_translation_error_contracts_carry_only_safe_codes():
    """TranslationFailure reasons must be static safe codes, never response content."""
    import inspect

    from lingualive import translation

    source = inspect.getsource(translation)
    assert "response.text" not in source, (
        "error contracts must never include raw response bodies; use static safe codes"
    )
