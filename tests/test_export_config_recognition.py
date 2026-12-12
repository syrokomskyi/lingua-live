from __future__ import annotations

import json
import uuid

from lingualive.config import AppConfig, ConfigStore
from lingualive.export import ProjectionService, atomic_write_text, export_session, srt_time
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

    for fmt in {"txt", "md", "srt", "json"}:
        for mode in {"target", "source", "bilingual"}:
            out = export_session(
                storage,
                session_id=session_id,
                destination=tmp_path / "exports-matrix",
                fmt=fmt,
                mode=mode,
            )
            assert out.exists() and out.stat().st_size > 0
            body = out.read_text(encoding="utf-8")
            if fmt == "json":
                matrix_payload = json.loads(body)
                assert len(matrix_payload["segments"]) == 2
            elif mode == "target":
                assert "Hallo — Café 😊" in body
                assert "Hello — café 😊" not in body
            elif mode == "source":
                assert "Hello — café 😊" in body
                assert "Hallo — Café 😊" not in body
            else:
                assert "Hello — café 😊" in body
                assert "Hallo — Café 😊" in body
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


def test_atomic_write_text_survives_transient_destination_lock(tmp_path):
    import threading
    import time

    target = tmp_path / "transcript.de.txt"
    target.write_text("old\n", encoding="utf-8")
    locked = threading.Event()

    def hold_lock():
        with open(target, encoding="utf-8"):
            locked.set()
            time.sleep(0.4)

    holder = threading.Thread(target=hold_lock)
    holder.start()
    assert locked.wait(timeout=2)
    atomic_write_text(target, "new content\n")
    holder.join()
    assert target.read_text(encoding="utf-8") == "new content\n"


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


def test_projection_rebuild_writes_hundred_segment_transcript_within_one_second(tmp_path):
    import time

    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="projection perf", target_lang="de", source_mode="en", profile_id="p"
    )
    for index in range(100):
        complete_segment(storage, session_id, index * 2000, f"source {index}", f"target {index}")
    projection = ProjectionService(storage)
    started = time.monotonic()
    txt_path, _status_path, exported = projection.rebuild_session(session_id)
    elapsed = time.monotonic() - started
    assert exported
    assert txt_path.exists()
    assert elapsed < 1.0, (
        "Automatic transcript projection must remain below the 1 second acceptance budget "
        "for a normal 100-segment snapshot; inspect ProjectionService.rebuild_session."
    )
    storage.close()


def test_export_snapshot_is_consistent_when_writer_commits_during_read(tmp_path, monkeypatch):
    import threading

    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="snapshot", target_lang="de", source_mode="en", profile_id="p"
    )
    complete_segment(storage, session_id, 0, "before", "vorher")
    original_connect = storage._connect
    pause_before_segments = threading.Event()
    release_read = threading.Event()

    def traced_connect():
        conn = original_connect()

        def trace(statement):
            normalized = " ".join(statement.strip().upper().split())
            if (
                normalized.startswith("SELECT * FROM SEGMENTS")
                and not pause_before_segments.is_set()
            ):
                pause_before_segments.set()
                if not release_read.wait(2):
                    raise RuntimeError("test writer did not finish before the read timeout")

        conn.set_trace_callback(trace)
        return conn

    monkeypatch.setattr(storage, "_connect", traced_connect)
    snapshot_result = []
    snapshot_errors = []

    def read_snapshot():
        try:
            snapshot_result.append(storage.export_snapshot(session_id))
        except BaseException as exc:
            snapshot_errors.append(exc)

    reader = threading.Thread(target=read_snapshot)
    reader.start()
    assert pause_before_segments.wait(2), (
        "export did not reach the segment read inside one snapshot transaction"
    )
    complete_segment(storage, session_id, 2000, "after", "nachher")
    release_read.set()
    reader.join(timeout=2)
    assert not reader.is_alive()
    if snapshot_errors:
        raise snapshot_errors[0]
    _session, segments, _events = snapshot_result[0]
    assert [segment.sequence for segment in segments] == [0], (
        "Manual export must use one SQLite read snapshot. If the later writer commit appears, "
        "inspect export_snapshot transaction boundaries."
    )
    assert [segment.sequence for segment in storage.session_segments(session_id)] == [0, 1]
    storage.close()


def test_projection_disk_full_failure_preserves_existing_output_and_sqlite(tmp_path, monkeypatch):
    import lingualive.export as export_module

    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="disk full", target_lang="de", source_mode="en", profile_id="p"
    )
    complete_segment(storage, session_id, 0, "hello", "hallo")
    projection = ProjectionService(storage)
    txt_path, _status_path, exported = projection.rebuild_session(session_id)
    assert exported
    original_text = txt_path.read_text(encoding="utf-8")

    def disk_full_replace(_src, _dst):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(export_module.os, "replace", disk_full_replace)
    _txt_path, _status_path, exported = projection.rebuild_session(session_id)
    assert not exported
    assert txt_path.read_text(encoding="utf-8") == original_text
    assert storage.session_counts(session_id)["COMPLETE"] == 1
    assert storage.get_segment(storage.session_segments(session_id)[0].id).target_text == "hallo"
    storage.close()
