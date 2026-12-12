from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from lingualive.contracts import SegmentState
from lingualive.quota import QuotaBlockedError, estimate_billable_chars, iso_now
from lingualive.storage import Storage


def iso_days_ago(days: float) -> str:
    return (
        (datetime.now(UTC) - timedelta(days=days))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def make_recognized(storage: Storage):
    session_id = storage.create_session(
        title="t", target_lang="de", source_mode="en", profile_id="profile"
    )
    segment_id, _ = storage.add_captured_segment(
        session_id=session_id, start_ms=0, end_ms=100, pcm16le=b"\0" * 320
    )
    assert storage.complete_asr_recognized(
        segment_id=segment_id, text="hello", source_lang="en", model_revision="test"
    )
    return session_id, segment_id


def test_capture_recognize_identity_complete_cycle_and_pcm_clearing(tmp_path):
    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="t", target_lang="en", source_mode="en", profile_id="profile"
    )
    segment_id, sequence = storage.add_captured_segment(
        session_id=session_id, start_ms=0, end_ms=32, pcm16le=b"\1" * 640
    )
    assert sequence == 0
    assert storage.get_segment(segment_id).pending_pcm is not None
    assert storage.complete_asr_recognized(
        segment_id=segment_id, text="hello", source_lang="en", model_revision="test"
    )
    recognized = storage.get_segment(segment_id)
    assert recognized.state == SegmentState.RECOGNIZED
    assert recognized.pending_pcm is None
    assert storage.complete_identity(segment_id=segment_id, expected_generation=1)
    complete = storage.get_segment(segment_id)
    assert complete.state == SegmentState.COMPLETE
    assert complete.target_text == "hello"
    assert complete.mt_provider == "identity"
    storage.close()


def test_begin_translation_atomic_reservation_and_crash_recovery(tmp_path):
    storage = Storage(tmp_path)
    _, segment_id = make_recognized(storage)
    attempt = str(uuid.uuid4())
    assert storage.begin_translation(
        segment_id=segment_id,
        attempt_id=attempt,
        profile_id="profile",
        text="hello",
        cap_chars=100,
        consent=True,
        expected_generation=1,
    )
    segment = storage.get_segment(segment_id)
    assert segment.state == SegmentState.TRANSLATING
    assert segment.attempt_count == 1
    assert storage.quota_attempt_outcome(attempt) == "RESERVED"

    storage.recover_startup()
    recovered = storage.get_segment(segment_id)
    assert recovered.state == SegmentState.RECOGNIZED
    assert storage.quota_attempt_outcome(attempt) == "RESERVED"  # never refunded
    assert storage.quota_usage_since(iso_days_ago(1)) == estimate_billable_chars("hello")
    storage.close()


def test_generation_guard_prevents_duplicate_or_stale_completion(tmp_path):
    storage = Storage(tmp_path)
    _, segment_id = make_recognized(storage)
    assert not storage.begin_translation(
        segment_id=segment_id,
        attempt_id=str(uuid.uuid4()),
        profile_id="profile",
        text="hello",
        cap_chars=100,
        consent=True,
        expected_generation=999,
    )
    assert storage.quota_usage_since(iso_days_ago(1)) == 0
    storage.close()


def test_quota_rolling_window_cap_consent_and_clock_rollback(tmp_path):
    storage = Storage(tmp_path)
    storage.insert_quota_attempt(
        attempt_id="old",
        segment_id=None,
        profile_id="p",
        charged_estimate_chars=1000,
        reserved_at=iso_days_ago(32),
    )
    storage.insert_quota_attempt(
        attempt_id="recent",
        segment_id=None,
        profile_id="p",
        charged_estimate_chars=50,
        reserved_at=iso_now(),
    )
    assert storage.quota_usage_since(iso_days_ago(31)) == 50

    _, segment_id = make_recognized(storage)
    with pytest.raises(QuotaBlockedError, match="local_quota_cap"):
        storage.begin_translation(
            segment_id=segment_id,
            attempt_id="cap-test",
            profile_id="p",
            text="x" * 60,
            cap_chars=100,
            consent=True,
            expected_generation=1,
        )
    with pytest.raises(QuotaBlockedError, match="cloud_consent"):
        storage.begin_translation(
            segment_id=segment_id,
            attempt_id="consent-test",
            profile_id="p",
            text="x",
            cap_chars=100,
            consent=False,
            expected_generation=1,
        )
    with pytest.raises(RuntimeError, match="clock_rollback"):
        storage.insert_quota_attempt(
            attempt_id="rollback",
            segment_id=None,
            profile_id="p",
            charged_estimate_chars=1,
            reserved_at=iso_days_ago(1),
        )
    storage.close()


def test_provider_quota_exhausted_blocks_before_debit(tmp_path):
    storage = Storage(tmp_path)
    _, segment_id = make_recognized(storage)
    storage.set_provider_quota_exhausted(True)
    with pytest.raises(QuotaBlockedError, match="provider_quota"):
        storage.begin_translation(
            segment_id=segment_id,
            attempt_id="provider-cap",
            profile_id="p",
            text="hello",
            cap_chars=100,
            consent=True,
            expected_generation=1,
        )
    assert storage.quota_usage_since(iso_days_ago(1)) == 0
    assert storage.get_segment(segment_id).state == SegmentState.RECOGNIZED
    storage.close()


def test_pending_pcm_total_cap_and_age_expiry(tmp_path, monkeypatch):
    import lingualive.storage as storage_module

    monkeypatch.setattr(storage_module, "MAX_PENDING_PCM_BYTES", 400)
    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="cap", target_lang="de", source_mode="en", profile_id="p"
    )
    storage.add_captured_segment(session_id=session_id, start_ms=0, end_ms=100, pcm16le=bytes(300))
    with pytest.raises(storage_module.StorageCapError, match="pending_pcm_cap"):
        storage.add_captured_segment(
            session_id=session_id, start_ms=100, end_ms=200, pcm16le=bytes(200)
        )
    assert len(storage.session_segments(session_id)) == 1

    monkeypatch.setattr(storage_module, "MAX_PENDING_PCM_BYTES", 10_000)
    segment = storage.session_segments(session_id)[0]
    old = "2000-01-01T00:00:00Z"
    with storage._tx() as conn:
        conn.execute("UPDATE segments SET created_at=? WHERE id=?", (old, segment.id))
    storage.add_captured_segment(
        session_id=session_id, start_ms=200, end_ms=300, pcm16le=bytes(100)
    )
    assert storage.get_segment(segment.id).pending_pcm is None
    counts = storage.session_counts(session_id)
    assert counts["known_gaps"] == 0  # PCM expiry is explicit but is not a capture timeline gap
    storage.close()


def test_multithreaded_writer_serialization_and_sequence_integrity(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="concurrent", target_lang="de", source_mode="en", profile_id="p"
    )

    def add_one(index):
        return storage.add_captured_segment(
            session_id=session_id,
            start_ms=index * 100,
            end_ms=index * 100 + 50,
            pcm16le=bytes(64),
        )[1]

    with ThreadPoolExecutor(max_workers=8) as pool:
        sequences = list(pool.map(add_one, range(24)))
    assert sorted(sequences) == list(range(24))
    stored = [segment.sequence for segment in storage.session_segments(session_id)]
    assert sorted(stored) == list(range(24))
    storage.close()


def test_quota_exact_cap_boundary_succeeds_and_next_attempt_blocks(tmp_path):
    storage = Storage(tmp_path)
    _, segment_id = make_recognized(storage)
    assert storage.begin_translation(
        segment_id=segment_id,
        attempt_id="exact-cap",
        profile_id="p",
        text="hello",
        cap_chars=5,
        consent=True,
        expected_generation=1,
    )
    assert storage.quota_usage_since(iso_days_ago(1)) == 5

    storage.recover_startup()
    with pytest.raises(QuotaBlockedError, match="local_quota_cap"):
        storage.begin_translation(
            segment_id=segment_id,
            attempt_id="after-cap",
            profile_id="p",
            text="x",
            cap_chars=5,
            consent=True,
            expected_generation=1,
        )
    assert storage.quota_usage_since(iso_days_ago(1)) == 5
    storage.close()


def test_quota_survives_reinstall_reopen_key_rotation_and_session_deletion(tmp_path):
    storage = Storage(tmp_path)
    session_id, segment_id = make_recognized(storage)
    assert storage.begin_translation(
        segment_id=segment_id,
        attempt_id="durable-quota",
        profile_id="old-profile",
        text="hello",
        cap_chars=100,
        consent=True,
        expected_generation=1,
    )
    assert storage.delete_session(session_id)
    storage.close()

    reopened = Storage(tmp_path)
    reopened.recover_startup()
    usage = reopened.quota_usage_since(iso_days_ago(1))
    assert usage == estimate_billable_chars("hello")
    new_session_id, new_segment_id = make_recognized(reopened)
    with pytest.raises(QuotaBlockedError, match="local_quota_cap"):
        reopened.begin_translation(
            segment_id=new_segment_id,
            attempt_id="new-key-still-capped",
            profile_id="rotated-profile",
            text="x" * (100 - estimate_billable_chars("hello") + 1),
            cap_chars=100,
            consent=True,
            expected_generation=1,
        )
    assert reopened.quota_usage_since(iso_days_ago(1)) == estimate_billable_chars("hello")
    assert new_session_id != session_id
    reopened.close()


def test_pending_pcm_expires_after_24h_cap_and_is_evented(tmp_path):
    import sqlite3
    from datetime import UTC, datetime, timedelta

    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="expiry", target_lang="de", source_mode="en", profile_id="p"
    )
    old_segment, _ = storage.add_captured_segment(
        session_id=session_id, start_ms=0, end_ms=1000, pcm16le=b"\x01" * 320
    )
    fresh_segment, _ = storage.add_captured_segment(
        session_id=session_id, start_ms=1000, end_ms=2000, pcm16le=b"\x02" * 320
    )
    backdated = (
        (datetime.now(UTC) - timedelta(hours=25))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
    conn = sqlite3.connect(tmp_path / "history.sqlite3")
    conn.execute("UPDATE segments SET created_at=? WHERE id=?", (backdated, old_segment))
    conn.commit()
    conn.close()

    # the next capture write triggers the expiry sweep
    storage.add_captured_segment(
        session_id=session_id, start_ms=2000, end_ms=3000, pcm16le=b"\x03" * 320
    )
    segments = {segment.id: segment for segment in storage.session_segments(session_id)}
    assert segments[old_segment].pending_pcm is None, (
        "pending PCM older than 24h must be expired rather than kept forever"
    )
    assert segments[old_segment].state == SegmentState.ASR_FAILED, (
        "expired segments must reach a terminal state; a PCM-less CAPTURED segment jams the ASR queue"
    )
    assert segments[old_segment].error_code == "pcm_expired"
    assert segments[fresh_segment].pending_pcm is not None, (
        "fresh pending PCM must survive the expiry sweep"
    )
    conn = sqlite3.connect(tmp_path / "history.sqlite3")
    rows = conn.execute("SELECT type, safe_detail FROM events WHERE type='pcm_expired'").fetchall()
    conn.close()
    assert len(rows) == 1, "expiry must be recorded as an explicit durable event"
    assert "24h" in rows[0][1]
    storage.close()


def test_manual_language_override_drives_need_language_segment_to_retry(tmp_path):
    """Manual language correction is the user-facing recovery when auto-detection stalls."""
    storage = Storage(tmp_path)
    session_id = storage.create_session(
        title="override", target_lang="de", source_mode="auto", profile_id="p"
    )
    segment_id, _seq = storage.add_captured_segment(
        session_id=session_id, start_ms=0, end_ms=1000, pcm16le=b"" * 320
    )
    assert storage.complete_asr_needs_language(
        segment_id=segment_id, text="hallo", model_revision="test"
    )
    assert storage.set_segment_language_and_retry(segment_id, "de")
    segment = next(row for row in storage.session_segments(session_id) if row.id == segment_id)
    assert segment.state == SegmentState.RECOGNIZED
    assert segment.source_lang == "de"
    assert segment.pending_pcm is None, (
        "override reuses stored text; retaining PCM would invite re-ASR waste"
    )
    assert not storage.set_segment_language_and_retry(segment_id, "de"), (
        "override must apply exactly once per NEEDS_LANGUAGE state, not rewrite settled segments"
    )
    storage.close()
