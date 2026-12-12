from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from lingualive.config import AppConfig
from lingualive.contracts import (
    AudioFrame,
    CaptureStatus,
    SegmentState,
    TranslationErrorKind,
    TranslationFailure,
    TranslationSuccess,
)
from lingualive.credentials import MemoryCredentialStore
from lingualive.pipeline import Pipeline
from lingualive.quota import iso_now
from lingualive.recognition import StaticRecognizer
from lingualive.storage import Storage
from lingualive.vad import VAD_FRAME_SAMPLES, EnergyVad


class ScriptedSource:
    def __init__(self):
        self.closed = False

    def frames(self):
        tone = np.full(VAD_FRAME_SAMPLES, 0.25, dtype=np.float32)
        silence = np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)
        for idx in range(10):
            yield AudioFrame(samples=tone, sample_rate=16000, monotonic_ms=idx * 32)
        for idx in range(16):
            yield AudioFrame(samples=silence, sample_rate=16000, monotonic_ms=(idx + 10) * 32)

    def close(self):
        self.closed = True


class EndlessSource:
    def __init__(self):
        self.closed = False

    def frames(self):
        tone = np.full(VAD_FRAME_SAMPLES, 0.25, dtype=np.float32)
        silence = np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)
        monotonic = 0
        while not self.closed:
            for _idx in range(10):
                if self.closed:
                    return
                yield AudioFrame(samples=tone, sample_rate=16000, monotonic_ms=monotonic)
                monotonic += 32
                time.sleep(0.032)
            for _idx in range(16):
                if self.closed:
                    return
                yield AudioFrame(samples=silence, sample_rate=16000, monotonic_ms=monotonic)
                monotonic += 32
                time.sleep(0.032)

    def close(self):
        self.closed = True


class FakeTranslator:
    def __init__(self, fail=False):
        self.fail = fail
        self.calls = []

    def translate(self, *, text, source_lang, target_lang, attempt_id):
        self.calls.append((text, source_lang, target_lang, attempt_id))
        if self.fail:
            return TranslationFailure(TranslationErrorKind.TRANSIENT, "timeout")
        return TranslationSuccess(text=f"DE::{text}", target_lang=target_lang)


def wait_for(predicate, timeout=5.0, message="condition was not reached"):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(0.03)
    raise AssertionError(message)


def make_pipeline(tmp_path: Path, translator: FakeTranslator):
    storage = Storage(tmp_path)
    cfg = AppConfig(
        azure_region="westus",
        setup_complete=True,
        f0_acknowledged=True,
        cloud_consent=True,
        source_mode="en",
        target_lang="de",
    )
    credentials = MemoryCredentialStore()
    credentials.set_key(cfg.profile_id, "secret-never-logged")
    recognizer = StaticRecognizer(text="hello world", language="en")
    pipeline = Pipeline(
        storage=storage,
        config=cfg,
        recognizer=recognizer,
        vad_factory=EnergyVad,
        credential_store=credentials,
        translation_client_factory=lambda: translator,
        audio_source_factory=ScriptedSource,
    )
    return storage, recognizer, pipeline


def test_console_vertical_slice_durable_asr_translation_and_txt(tmp_path):
    storage, recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    event_times = {}
    pipeline.subscribe(lambda kind, payload: event_times.setdefault(kind, dict(payload)))
    session_id = pipeline.create_session("integration")
    pipeline.start_capture()
    txt = tmp_path / "sessions" / session_id / "transcript.de.txt"
    wait_for(
        lambda: txt.exists() and "DE::hello world" in txt.read_text(encoding="utf-8"),
        message="automatic transcript was not written",
    )
    segments = storage.session_segments(session_id)
    assert len(segments) == 1
    assert segments[0].state == SegmentState.COMPLETE
    assert segments[0].pending_pcm is None
    assert segments[0].source_text == "hello world"
    assert segments[0].target_text == "DE::hello world"
    assert segments[0].mt_provider == "azure-translator-v3"
    assert recognizer.calls == 1
    assert storage.quota_usage_since("2000-01-01T00:00:00Z") == len("hello world")
    assert "complete" in event_times and "projection" in event_times
    projection_delay = (
        event_times["projection"]["monotonic"] - event_times["complete"]["committed_monotonic"]
    )
    assert projection_delay < 1.0, (
        "Automatic TXT projection must be written within one second of durable completion "
        "under normal load; inspect the projection worker scheduling path."
    )
    pipeline.stop()
    storage.close()


def test_network_failure_recovers_without_repeated_asr_or_fake_output(tmp_path):
    translator = FakeTranslator(fail=True)
    storage, recognizer, pipeline = make_pipeline(tmp_path, translator)
    session_id = pipeline.create_session("offline recovery")
    pipeline.start_capture()
    wait_for(
        lambda: storage.session_segments(session_id)[0].state
        in {SegmentState.RETRY_WAIT, SegmentState.MT_FAILED},
        message="transient network failure did not produce recoverable retry state",
    )
    segment = storage.session_segments(session_id)[0]
    assert segment.source_text == "hello world"
    assert segment.pending_pcm is None
    txt = tmp_path / "sessions" / session_id / "transcript.de.txt"
    assert not txt.exists() or "hello world" not in txt.read_text(encoding="utf-8")

    translator.fail = False
    assert storage.retry_segment_now(segment.id)
    wait_for(
        lambda: storage.get_segment(segment.id).state == SegmentState.COMPLETE,
        message="eligible pending segment did not recover after network returned",
    )
    assert recognizer.calls == 1
    assert len(translator.calls) == 2
    assert storage.quota_usage_since("2000-01-01T00:00:00Z") == 2 * len("hello world")
    pipeline.stop()
    storage.close()


def test_pause_resume_preserves_timeline_and_records_gap(tmp_path):
    translator = FakeTranslator()
    storage, _recognizer, pipeline = make_pipeline(tmp_path, translator)
    pipeline.audio_source_factory = EndlessSource
    session_id = pipeline.create_session("pause gap")
    pipeline.start_capture()
    wait_for(
        lambda: len(storage.session_segments(session_id)) >= 1,
        timeout=4,
        message="first segment not captured",
    )
    first_end = storage.session_segments(session_id)[0].end_ms
    pipeline.pause_capture()
    time.sleep(0.25)
    pipeline.resume_capture()
    wait_for(
        lambda: len(storage.session_segments(session_id)) >= 2,
        timeout=4,
        message="second segment not captured after resume",
    )
    segments = storage.session_segments(session_id)
    assert segments[1].start_ms >= first_end + 150
    events = storage.export_snapshot(session_id)[2]
    gaps = [row for row in events if row["type"] == "capture_gap" and row["start_ms"] is not None]
    assert gaps
    assert gaps[-1]["end_ms"] - gaps[-1]["start_ms"] >= 150
    pipeline.stop()
    storage.close()


def test_identity_completes_without_cloud_consent_or_key(tmp_path):
    storage = Storage(tmp_path)
    cfg = AppConfig(source_mode="en", target_lang="en", setup_complete=False, cloud_consent=False)
    pipeline = Pipeline(
        storage=storage,
        config=cfg,
        recognizer=StaticRecognizer(text="same text", language="en"),
        vad_factory=EnergyVad,
        credential_store=MemoryCredentialStore(),
        translation_client_factory=lambda: (_ for _ in ()).throw(
            AssertionError("identity must not use client")
        ),
        audio_source_factory=ScriptedSource,
    )
    session_id = pipeline.create_session("identity")
    pipeline.start_capture()
    wait_for(
        lambda: bool(storage.session_segments(session_id))
        and storage.session_segments(session_id)[0].state == SegmentState.COMPLETE
    )
    segment = storage.session_segments(session_id)[0]
    assert segment.target_text == "same text"
    assert segment.mt_provider == "identity"
    assert storage.quota_usage_since("2000-01-01T00:00:00Z") == 0
    pipeline.stop()
    storage.close()


class StaticFailureTranslator:
    def __init__(self, failure):
        self.failure = failure
        self.calls = 0

    def translate(self, *, text, source_lang, target_lang, attempt_id):
        self.calls += 1
        return self.failure


def test_rate_limit_breaker_and_provider_quota_stop(tmp_path):
    rate_limited = StaticFailureTranslator(
        TranslationFailure(TranslationErrorKind.RATE_LIMITED, "rate_limited", 30)
    )
    storage, _recognizer, pipeline = make_pipeline(tmp_path, rate_limited)
    pipeline.create_session("rate limit")
    pipeline.start_capture()
    wait_for(
        lambda: pipeline._breaker_until is not None,
        timeout=5,
        message="429 did not activate Retry-After breaker",
    )
    assert pipeline.cloud_status.value == "rate_limited"
    remaining = (
        pipeline._breaker_until - __import__("datetime").datetime.now(__import__("datetime").UTC)
    ).total_seconds()
    assert 20 < remaining <= 31
    pipeline.stop()
    storage.close()

    quota_failure = StaticFailureTranslator(
        TranslationFailure(TranslationErrorKind.QUOTA_EXHAUSTED, "403001")
    )
    storage, _recognizer, pipeline = make_pipeline(tmp_path / "quota", quota_failure)
    pipeline.create_session("provider quota")
    pipeline.start_capture()
    wait_for(
        lambda: storage.provider_quota_exhausted(),
        timeout=5,
        message="403001 did not activate provider stop",
    )
    assert pipeline.cloud_status.value == "quota_exhausted"
    pipeline.stop()
    storage.close()


def test_cloud_consent_off_means_no_translation_call(tmp_path):
    translator = FakeTranslator()
    storage, _recognizer, pipeline = make_pipeline(tmp_path, translator)
    pipeline.config.cloud_consent = False
    session_id = pipeline.create_session("consent off")
    pipeline.start_capture()
    wait_for(
        lambda: bool(storage.session_segments(session_id))
        and storage.session_segments(session_id)[0].state == SegmentState.RECOGNIZED
    )
    time.sleep(0.3)
    assert translator.calls == []
    assert storage.quota_usage_since("2000-01-01T00:00:00Z") == 0
    pipeline.stop()
    storage.close()


def test_translation_scheduler_prioritizes_fresh_live_and_fairly_drains_backlog(tmp_path):
    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    pipeline.active_session_id = "live"
    pipeline.capture_status = CaptureStatus.LISTENING
    pipeline._latest_capture_end_ms["live"] = 10_000
    fresh = [SimpleNamespace(session_id="live", end_ms=9_000 + index) for index in range(6)]
    stale_live = SimpleNamespace(session_id="live", end_ms=1_000)
    old_session = SimpleNamespace(session_id="old", end_ms=500)
    candidates = [stale_live, old_session, *fresh]
    assert pipeline._choose_translation_job(candidates) is fresh[0]
    pipeline._live_jobs_since_backlog = 0

    remaining = list(fresh)
    seen = []
    for _ in range(6):
        chosen = pipeline._choose_translation_job([*remaining, old_session])
        seen.append(chosen)
        if chosen in remaining:
            remaining.remove(chosen)
    assert seen[:5] == fresh[:5]
    assert seen[5] is old_session

    pipeline.capture_status = CaptureStatus.STOPPED
    assert pipeline._choose_translation_job(candidates) is stale_live
    storage.close()


def test_quota_warning_event_at_eighty_percent(tmp_path):
    translator = FakeTranslator()
    storage, _recognizer, pipeline = make_pipeline(tmp_path, translator)
    pipeline.config.quota_cap_chars = 20
    storage.insert_quota_attempt(
        attempt_id="old",
        segment_id=None,
        profile_id=pipeline.config.profile_id,
        reserved_at=iso_now(),
        charged_estimate_chars=5,
    )
    warnings = []
    pipeline.subscribe(
        lambda kind, payload: warnings.append(payload) if kind == "quota_warning" else None
    )
    pipeline.create_session("quota warning")
    pipeline.start_capture()
    wait_for(lambda: bool(warnings), timeout=5, message="80% quota warning was not emitted")
    assert warnings[0]["safe_code"] == "local_quota_80_percent"
    pipeline.stop()
    storage.close()


class TwoBurstSource:
    def frames(self):
        tone = np.full(VAD_FRAME_SAMPLES, 0.25, dtype=np.float32)
        silence = np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)
        monotonic = 0
        for _burst in range(2):
            for _idx in range(10):
                yield AudioFrame(samples=tone, sample_rate=16000, monotonic_ms=monotonic)
                monotonic += 32
            for _idx in range(16):
                yield AudioFrame(samples=silence, sample_rate=16000, monotonic_ms=monotonic)
                monotonic += 32

    def close(self):
        return


class BlockingTranslator:
    def __init__(self):
        import threading

        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = 0

    def translate(self, *, text, source_lang, target_lang, attempt_id):
        self.calls += 1
        self.started.set()
        if not self.release.wait(3):
            raise AssertionError("test deadlock waiting for translation release")
        return TranslationSuccess(text=f"DE::{text}", target_lang=target_lang)


def test_slow_http_does_not_block_independent_asr_worker(tmp_path):
    translator = BlockingTranslator()
    storage, recognizer, pipeline = make_pipeline(tmp_path, translator)
    pipeline.audio_source_factory = TwoBurstSource
    session_id = pipeline.create_session("slow network")
    pipeline.start_capture()
    assert translator.started.wait(3), "first translation did not reach the blocking HTTP boundary"
    wait_for(
        lambda: recognizer.calls == 2
        and len(
            [
                segment
                for segment in storage.session_segments(session_id)
                if segment.state in {SegmentState.RECOGNIZED, SegmentState.TRANSLATING}
            ]
        )
        == 2,
        timeout=5,
        message="ASR waited behind the in-flight HTTP worker instead of processing the next segment",
    )
    translator.release.set()
    wait_for(
        lambda: len(storage.session_segments(session_id)) == 2
        and all(
            segment.state == SegmentState.COMPLETE
            for segment in storage.session_segments(session_id)
        ),
        timeout=5,
        message="segments did not drain after the slow HTTP boundary recovered",
    )
    pipeline.stop()
    storage.close()
