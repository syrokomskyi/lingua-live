from __future__ import annotations

import json
import uuid

from lingualive.config import AppConfig, ConfigStore
from lingualive.export import ProjectionService, export_session, srt_time
from lingualive.recognition import SessionLanguageStabilizer
from lingualive.storage import Storage


def complete_segment(storage: Storage, session_id: str, seq_time: int, source: str, target: str):
    segment_id, _ = storage.add_captured_segment(
        session_id=session_id,
        start_ms=seq_time,
        end_ms=seq_time + 1000,
        pcm16le=b"\0" * 320,
    )
    assert storage.complete_asr_recognized(
        segment_id=segment_id, text=source, source_lang="en", model_revision="test"
    )
    attempt = str(uuid.uuid4())
    assert storage.begin_translation(
        segment_id=segment_id,
        attempt_id=attempt,
        profile_id="p",
        text=source,
        cap_chars=10000,
        consent=True,
        expected_generation=1,
    )
    assert storage.complete_translation(
        segment_id=segment_id,
        attempt_id=attempt,
        target_text=target,
        provider="azure-translator-v3",
        expected_generation=1,
    )


def test_config_roundtrip_validation_and_no_secret_field(tmp_path):
    store = ConfigStore(tmp_path)
    cfg = AppConfig(
        azure_region="westus", setup_complete=True, f0_acknowledged=True, cloud_consent=True
    )
    store.save(cfg)
    loaded = store.load()
    assert loaded.azure_region == "westus"
    raw = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert "key" not in json.dumps(raw).lower()
    assert loaded.can_send_cloud

    bad = AppConfig(endpoint="eu", azure_region="westus", setup_complete=True)
    assert any("EU" in item or "eu" in item for item in bad.validate())
    assert AppConfig(quota_cap_chars=1_800_001).validate()


def test_projection_txt_status_and_manual_unicode_exports(tmp_path):
    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="Unicode café", target_lang="de", source_mode="en", profile_id="p"
    )
    complete_segment(storage, session_id, 0, "Hello — café 😊", "Hallo — Café 😊")
    complete_segment(storage, session_id, 2000, "Number 42", "Nummer 42")
    projection = ProjectionService(storage)
    txt_path, status_path, exported = projection.rebuild_session(session_id)
    assert exported
    text = txt_path.read_text(encoding="utf-8")
    assert "Hallo — Café 😊" in text
    assert text.index("Hallo") < text.index("Nummer")
    assert "Translation pending" not in text
    status = json.loads(status_path.read_text(encoding="utf-8"))
    assert status["complete"] == 2
    assert status["target_lang"] == "de"

    out = export_session(
        storage, session_id=session_id, destination=tmp_path / "exports", fmt="srt", mode="target"
    )
    srt = out.read_text(encoding="utf-8")
    assert "00:00:00,000 --> 00:00:01,000" in srt
    assert "Nummer 42" in srt
    out_json = export_session(
        storage,
        session_id=session_id,
        destination=tmp_path / "exports",
        fmt="json",
        mode="bilingual",
    )
    payload = json.loads(out_json.read_text(encoding="utf-8"))
    assert payload["segments"][0]["source_text"] == "Hello — café 😊"
    assert "test-key" not in out_json.read_text(encoding="utf-8")
    storage.close()


def test_export_incomplete_session_warns_and_srt_clock(tmp_path):
    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="partial", target_lang="de", source_mode="en", profile_id="p"
    )
    storage.add_captured_segment(session_id=session_id, start_ms=0, end_ms=100, pcm16le=b"\0" * 320)
    out = export_session(
        storage, session_id=session_id, destination=tmp_path, fmt="txt", mode="target"
    )
    assert out.read_text(encoding="utf-8").startswith("WARNING: session export is incomplete")
    assert srt_time(3_723_456) == "01:02:03,456"
    storage.close()


def test_language_stabilizer_threshold_short_reuse_and_change():
    stabilizer = SessionLanguageStabilizer()
    first = stabilizer.observe("ru", 0.9, 1000)
    assert first.needs_language
    second = stabilizer.observe("ru", 0.9, 1000)
    assert second.needs_language
    third = stabilizer.observe("ru", 0.9, 1000)
    assert third.stable and third.language == "ru"
    short = stabilizer.observe(None, 0.0, 100)
    assert short.language == "ru"
    assert stabilizer.observe("uk", 0.95, 1000).language == "ru"
    assert stabilizer.observe("uk", 0.95, 1000).language == "uk"


def test_projection_rebuild_after_delete_and_locked_file_failure(tmp_path):
    import msvcrt

    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="lock", target_lang="de", source_mode="en", profile_id="p"
    )
    complete_segment(storage, session_id, 0, "hello", "hallo")
    projection = ProjectionService(storage)
    txt_path, status_path, exported = projection.rebuild_session(session_id)
    assert exported
    txt_path.unlink()
    status_path.unlink()
    _, _, exported = projection.rebuild_session(session_id)
    assert exported and txt_path.exists() and status_path.exists()

    with open(txt_path, "r+", encoding="utf-8") as handle:
        msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
        try:
            _, _, exported = projection.rebuild_session(session_id)
            assert not exported
            # SQLite remains authoritative and intact despite derived-file lock.
            assert storage.session_counts(session_id)["COMPLETE"] == 1
        finally:
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    storage.close()
