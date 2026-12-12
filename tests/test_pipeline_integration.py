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
    last_error = None
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except Exception as exc:
            last_error = exc
        time.sleep(0.03)
    if last_error is not None:
        message = f"{message} (last predicate error: {last_error!r})"
    raise AssertionError(message)


def make_pipeline(tmp_path: Path, translator: FakeTranslator, recognizer=None, source=None):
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
    recognizer = recognizer or StaticRecognizer(text="hello world", language="en")
    pipeline = Pipeline(
        storage=storage,
        config=cfg,
        recognizer=recognizer,
        vad_factory=EnergyVad,
        credential_store=credentials,
        translation_client_factory=lambda: translator,
        audio_source_factory=source or ScriptedSource,
    )
    return storage, recognizer, pipeline


def test_console_vertical_slice_durable_asr_translation_and_txt(tmp_path):
    storage, recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    event_times = {}
    all_events = []

    def record_event(kind, payload):
        event_times.setdefault(kind, dict(payload))
        all_events.append((kind, dict(payload)))

    pipeline.subscribe(record_event)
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
    wait_for(
        lambda: "complete" in event_times and "projection" in event_times,
        message="completion and projection events were not published",
    )
    leaked = "\n".join(str(payload) for _kind, payload in all_events)
    assert "hello world" not in leaked, "runtime events must not carry transcript text"
    assert "secret-never-logged" not in leaked, "runtime events must not carry credentials"
    projection_delay = (
        event_times["projection"]["monotonic"] - event_times["complete"]["committed_monotonic"]
    )
    assert projection_delay < 1.0, (
        "Automatic TXT projection must be written within one second of durable completion "
        "under normal load; inspect the projection worker scheduling path."
    )
    pipeline.stop()
    storage.close()


def test_recognizer_swap_applies_to_subsequent_segments(tmp_path):
    first = StaticRecognizer(text="before swap", language="en")
    storage, _, pipeline = make_pipeline(
        tmp_path, FakeTranslator(), recognizer=first, source=EndlessSource
    )
    session_id = pipeline.create_session("swap")
    pipeline.start_capture()
    wait_for(
        lambda: any(
            segment.source_text == "before swap" for segment in storage.session_segments(session_id)
        ),
        message="pre-swap recognition did not complete",
    )
    pipeline.recognizer = StaticRecognizer(text="after swap", language="en")
    wait_for(
        lambda: any(
            segment.source_text == "after swap" for segment in storage.session_segments(session_id)
        ),
        message="swapped recognizer did not serve subsequent segments",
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


class BurstSource:
    def __init__(self, bursts: int = 2, *, endless: bool = False, frame_delay: float = 0.0):
        self.bursts = bursts
        self.endless = endless
        self.frame_delay = frame_delay
        self.closed = False

    def frames(self):
        tone = np.full(VAD_FRAME_SAMPLES, 0.25, dtype=np.float32)
        silence = np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)
        monotonic = 0
        burst = 0
        while not self.closed and (self.endless or burst < self.bursts):
            for _idx in range(10):
                if self.closed:
                    return
                yield AudioFrame(samples=tone, sample_rate=16000, monotonic_ms=monotonic)
                monotonic += 32
                if self.frame_delay:
                    time.sleep(self.frame_delay)
            for _idx in range(16):
                if self.closed:
                    return
                yield AudioFrame(samples=silence, sample_rate=16000, monotonic_ms=monotonic)
                monotonic += 32
                if self.frame_delay:
                    time.sleep(self.frame_delay)
            burst += 1

    def close(self):
        self.closed = True


class TwoBurstSource(BurstSource):
    def __init__(self):
        super().__init__(2)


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


class SlowRecognizer(StaticRecognizer):
    def __init__(self, delay: float):
        super().__init__(text="hello world", language="en")
        self.delay = delay
        self.started = 0

    def recognize(self, pcm16le: bytes, *, source_mode: str):
        self.started += 1
        time.sleep(self.delay)
        return super().recognize(pcm16le, source_mode=source_mode)


def test_slow_asr_builds_durable_backlog_and_drains_fifo(tmp_path):
    recognizer = SlowRecognizer(delay=0.25)
    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator(), recognizer)
    pipeline.audio_source_factory = lambda: BurstSource(3)
    completion_order = []

    def record_completion(kind, payload):
        if kind == "complete":
            completion_order.append(storage.get_segment(payload["segment_id"]).sequence)

    pipeline.subscribe(record_completion)
    session_id = pipeline.create_session("slow asr")
    pipeline.start_capture()
    wait_for(
        lambda: len(storage.session_segments(session_id)) == 3,
        timeout=4,
        message="three bursts were not durably captured",
    )
    backlog_at_capture_end = sum(
        segment.state == SegmentState.CAPTURED for segment in storage.session_segments(session_id)
    )
    assert backlog_at_capture_end >= 2, (
        "the slow recognizer should leave a durable CAPTURED backlog instead of dropping audio"
    )
    wait_for(
        lambda: all(
            segment.state == SegmentState.COMPLETE
            for segment in storage.session_segments(session_id)
        ),
        timeout=8,
        message="slow ASR backlog did not drain to completion",
    )
    wait_for(
        lambda: len(completion_order) == 3,
        timeout=4,
        message="completion events were not all published",
    )
    assert completion_order == [0, 1, 2]
    pipeline.stop()
    storage.close()


def test_restart_drains_durable_asr_backlog_without_recapture(tmp_path):
    recognizer = SlowRecognizer(delay=0.5)
    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator(), recognizer)
    pipeline.audio_source_factory = lambda: BurstSource(4)
    session_id = pipeline.create_session("restart drain")
    pipeline.start_capture()
    wait_for(
        lambda: len(storage.session_segments(session_id)) == 4,
        timeout=4,
        message="four bursts were not durably captured",
    )
    pipeline.stop(close_session=False, wait=True)
    captured_before_restart = [
        segment
        for segment in storage.session_segments(session_id)
        if segment.state == SegmentState.CAPTURED
    ]
    assert len(captured_before_restart) >= 2, "test must restart with a real pending ASR backlog"
    storage.close()

    reopened = Storage(tmp_path)
    reopened.recover_startup()
    cfg = AppConfig(
        azure_region="westus",
        setup_complete=True,
        f0_acknowledged=True,
        cloud_consent=True,
        source_mode="en",
        target_lang="de",
        profile_id=reopened.get_session(session_id).profile_id,
    )
    credentials = MemoryCredentialStore()
    credentials.set_key(cfg.profile_id, "secret-never-logged")
    fast_recognizer = StaticRecognizer(text="hello world", language="en")
    restarted = Pipeline(
        storage=reopened,
        config=cfg,
        recognizer=fast_recognizer,
        vad_factory=EnergyVad,
        credential_store=credentials,
        translation_client_factory=FakeTranslator,
        audio_source_factory=None,
    )
    restarted.start_workers()
    wait_for(
        lambda: all(
            segment.state == SegmentState.COMPLETE
            for segment in reopened.session_segments(session_id)
        ),
        timeout=8,
        message="durable ASR backlog did not drain after restart",
    )
    assert fast_recognizer.calls == len(captured_before_restart), (
        "restart must recognize only segments still needing ASR; recognized text must not require recapture"
    )
    restarted.stop(close_session=False)
    reopened.close()


def test_db_write_failure_stops_capture_and_surfaces_archive_error(tmp_path, monkeypatch):
    import sqlite3

    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    pipeline.audio_source_factory = lambda: BurstSource(endless=True, frame_delay=0.001)
    archive_errors = []
    pipeline.subscribe(
        lambda kind, payload: archive_errors.append(payload) if kind == "archive_error" else None
    )

    def fail_write(**_kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    monkeypatch.setattr(storage, "add_captured_segment", fail_write)
    pipeline.create_session("db full")
    pipeline.start_capture()
    wait_for(
        lambda: pipeline.capture_status == CaptureStatus.ERROR and bool(archive_errors),
        timeout=3,
        message="storage write failure did not stop capture with a visible archive error",
    )
    wait_for(
        lambda: pipeline._capture_thread is not None and not pipeline._capture_thread.is_alive(),
        timeout=3,
        message="capture thread continued after durable storage failure",
    )
    assert archive_errors[0]["safe_code"] == "OperationalError"
    assert pipeline.archive_status == "error"
    pipeline.stop(close_session=False)
    storage.close()


def test_bounded_capture_queue_overflow_records_explicit_gap(tmp_path, monkeypatch):
    import lingualive.pipeline as pipeline_module

    original_process = pipeline_module.SpeechSegmenter.process

    def slow_segmenter_process(self, frame):
        time.sleep(0.02)
        return original_process(self, frame)

    monkeypatch.setattr(pipeline_module.SpeechSegmenter, "process", slow_segmenter_process)
    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    pipeline.audio_source_factory = lambda: BurstSource(endless=True, frame_delay=0.0001)
    session_id = pipeline.create_session("queue overflow")
    pipeline.start_capture()
    wait_for(
        lambda: pipeline._raw_queue.full(),
        timeout=3,
        message="fast input did not saturate the bounded in-memory capture queue",
    )
    pipeline.stop(close_session=False, wait=True)
    details = [
        str(row["safe_detail"])
        for row in storage.session_events(session_id)
        if row["type"] == "capture_gap"
    ]
    assert any("bounded memory queue overflow dropped" in detail for detail in details), (
        "queue saturation must become an explicit capture gap, not silent audio loss"
    )
    storage.close()


class ContinuousToneSource:
    """Endless voiced frames with no silence gaps, for overflow-ordering tests."""

    def __init__(self, frame_delay: float = 0.0):
        self.frame_delay = frame_delay
        self.closed = False

    def frames(self):
        tone = np.full(VAD_FRAME_SAMPLES, 0.25, dtype=np.float32)
        monotonic = 0
        while not self.closed:
            yield AudioFrame(samples=tone, sample_rate=16000, monotonic_ms=monotonic)
            monotonic += 32
            if self.frame_delay:
                time.sleep(self.frame_delay)

    def close(self):
        self.closed = True


def test_overflow_gap_is_positioned_after_enqueued_audio_not_before(tmp_path, monkeypatch):
    """Backlog frames enqueued before a drop are valid pre-drop audio.

    The gap boundary must be applied only after they are consumed; applying it
    the moment the drop is detected orphans up to a full queue of valid audio
    from its utterance and shifts it across the discontinuity.
    """
    import threading

    import lingualive.pipeline as pipeline_module

    original_process = pipeline_module.SpeechSegmenter.process
    release = threading.Event()
    consumed = [0]

    def gated_process(self, frame):
        consumed[0] += 1
        if consumed[0] > 5:
            release.wait(timeout=10)
        return original_process(self, frame)

    monkeypatch.setattr(pipeline_module.SpeechSegmenter, "process", gated_process)
    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    pipeline.audio_source_factory = lambda: ContinuousToneSource(frame_delay=0.0005)
    session_id = pipeline.create_session("overflow ordering")
    pipeline.start_capture()
    # Consumer stalls after ~5 frames; the bounded queue then fills (128 frames)
    # and the producer starts dropping. Give the drop regime time to accumulate,
    # then release the consumer so the backlog drains.
    time.sleep(1.5)
    release.set()
    wait_for(
        lambda: len(storage.session_segments(session_id)) >= 1,
        timeout=8,
        message="continuous tone never produced a segment after overflow",
    )
    pipeline.stop(close_session=False, wait=True)
    first_end = storage.session_segments(session_id)[0].end_ms
    # Correct ordering: the first segment includes the drained backlog, ending
    # well past 100 frames (~3.2s). Misordered gap application cuts it at the
    # moment the drop was detected (~0.2s).
    assert first_end >= 100 * 32, (
        f"first segment ended at {first_end}ms: pre-drop backlog audio was cut off "
        "by a gap that overtook the queue instead of being segmented before it"
    )
    storage.close()


def test_stop_drains_segmentation_queue_and_flushes_in_progress_speech(tmp_path, monkeypatch):
    """Stopping mid-sentence must not silently discard captured audio.

    The user pressing stop during speech expects the in-progress utterance —
    including frames already dequeued by the segmenter and frames still waiting
    in the bounded queue — to be force-flushed into a durable CAPTURED segment,
    exactly as pause/resume semantics already preserve them.
    """
    import threading

    import lingualive.pipeline as pipeline_module

    original_process = pipeline_module.SpeechSegmenter.process
    release = threading.Event()
    consumed = [0]

    def gated_process(self, frame):
        consumed[0] += 1
        if consumed[0] > 5:
            release.wait(timeout=10)
        return original_process(self, frame)

    monkeypatch.setattr(pipeline_module.SpeechSegmenter, "process", gated_process)
    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    pipeline.audio_source_factory = lambda: ContinuousToneSource(frame_delay=0.002)
    session_id = pipeline.create_session("stop drain")
    pipeline.start_capture()
    # Let the backlog build behind the gated consumer, then release and stop
    # mid-sentence: the continuous tone never endpointed, so only the final
    # flush can make this speech durable.
    time.sleep(1.0)
    release.set()
    pipeline.stop(close_session=False, wait=True)
    segments = storage.session_segments(session_id)
    assert segments, (
        "stop with an in-progress utterance and a full backlog discarded all audio "
        "instead of draining the segmentation queue and flushing the tail"
    )
    durations = sum(segment.end_ms - segment.start_ms for segment in segments)
    assert durations >= 1000, (
        f"only {durations}ms of speech became durable though capture ran for over a second; "
        "the shutdown path must flush the in-progress tail, not drop it"
    )
    storage.close()


def test_stop_projects_translations_that_complete_during_shutdown(tmp_path):
    """A translation finishing inside the shutdown window must reach the transcript.

    Shutdown ordering must drain producers before the projection consumer:
    the translation worker blocks inside its in-flight HTTP call while stop()
    runs, commits the completion only after the stop flag is set, and the
    projection worker must still be alive to write that final tail instead of
    having exited on an early sentinel.
    """
    import threading

    translator = BlockingTranslator()
    storage, _recognizer, pipeline = make_pipeline(tmp_path, translator)
    pipeline.audio_source_factory = TwoBurstSource
    session_id = pipeline.create_session("shutdown projection tail")
    pipeline.start_capture()
    assert translator.started.wait(3), "first translation did not reach the blocking boundary"
    stop_thread = threading.Thread(
        target=lambda: pipeline.stop(close_session=False, wait=True), daemon=True
    )
    stop_thread.start()
    # Give a misordered shutdown time to retire the projection worker before
    # the in-flight translation commits; a correctly ordered shutdown instead
    # keeps it alive until the producers have drained.
    time.sleep(0.7)
    translator.release.set()
    stop_thread.join(timeout=15)
    assert not stop_thread.is_alive(), "stop() deadlocked behind the released translation"
    txt = tmp_path / "sessions" / session_id / "transcript.de.txt"
    assert txt.exists() and "DE::hello world" in txt.read_text(encoding="utf-8"), (
        "a translation that committed during shutdown never reached the automatic transcript; "
        "projection must outlive the producer workers at stop"
    )
    storage.close()


def test_new_session_mid_capture_isolates_old_audio_and_keeps_capturing(tmp_path):
    """Switching sessions mid-speech must not leak audio across the boundary.

    The old session keeps everything captured before the switch, the new
    session's first segment must not contain the old session's speech, and
    capture keeps running in the new session without a deadlock.
    """
    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    pipeline.audio_source_factory = lambda: ContinuousToneSource(frame_delay=0.005)
    first = pipeline.create_session("first session")
    pipeline.start_capture()
    # Let speech run mid-utterance — the tone never endpoints by itself.
    time.sleep(0.8)
    second = pipeline.new_session("second session")
    assert second != first
    wait_for(
        lambda: len(storage.session_segments(first)) >= 1,
        timeout=6,
        message="old session lost its in-progress speech at the session switch",
    )
    wait_for(
        lambda: len(storage.session_segments(second)) >= 1,
        timeout=6,
        message="capture did not continue in the new session",
    )
    pipeline.stop(close_session=False, wait=True)
    first_segments = storage.session_segments(first)
    second_segments = storage.session_segments(second)
    assert first_segments and second_segments
    first_tail = first_segments[-1].end_ms
    assert first_tail >= 500, (
        f"old session tail is only {first_tail}ms: in-progress speech was cut short at the switch"
    )
    storage.close()


def test_pending_pcm_cap_stops_capture_instead_of_silent_loss(tmp_path, monkeypatch):
    import lingualive.storage as storage_module

    monkeypatch.setattr(storage_module, "MAX_PENDING_PCM_BYTES", 1)
    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    pipeline.audio_source_factory = lambda: BurstSource(endless=True, frame_delay=0.001)
    archive_errors = []
    pipeline.subscribe(
        lambda kind, payload: archive_errors.append(payload) if kind == "archive_error" else None
    )
    session_id = pipeline.create_session("pcm cap")
    pipeline.start_capture()
    wait_for(
        lambda: pipeline.capture_status == CaptureStatus.ERROR and bool(archive_errors),
        timeout=3,
        message="pending PCM cap did not stop capture with a visible archive error",
    )
    assert archive_errors[0]["safe_code"] == "StorageCapError"
    assert pipeline.archive_status == "error"
    assert not storage.session_segments(session_id), (
        "an over-cap segment must not be partially committed as durable input"
    )
    pipeline.stop(close_session=False)
    storage.close()


class OneBurstThenSilenceSource:
    def __init__(self):
        self.closed = False

    def frames(self):
        tone = np.full(VAD_FRAME_SAMPLES, 0.25, dtype=np.float32)
        silence = np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)
        monotonic = 0
        for _idx in range(10):
            if self.closed:
                return
            yield AudioFrame(samples=tone, sample_rate=16000, monotonic_ms=monotonic)
            monotonic += 32
            time.sleep(0.001)
        while not self.closed:
            yield AudioFrame(samples=silence, sample_rate=16000, monotonic_ms=monotonic)
            monotonic += 32
            time.sleep(0.001)

    def close(self):
        self.closed = True


def test_capture_clock_advances_through_silence_for_stale_filtering(tmp_path):
    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    pipeline.audio_source_factory = OneBurstThenSilenceSource
    session_id = pipeline.create_session("stale clock")
    pipeline.start_capture()
    wait_for(
        lambda: bool(storage.session_segments(session_id)),
        timeout=3,
        message="initial speech burst was not captured",
    )
    segment_end = storage.session_segments(session_id)[0].end_ms
    wait_for(
        lambda: pipeline._latest_capture_end_ms.get(session_id, 0) > segment_end + 1000,
        timeout=3,
        message="capture clock did not advance through trailing silence",
    )
    pipeline.stop(close_session=False)
    storage.close()


def test_completion_event_carries_capture_clock_for_overlay_stale_filter(tmp_path):
    translator = BlockingTranslator()
    storage, _recognizer, pipeline = make_pipeline(tmp_path, translator)
    pipeline.audio_source_factory = OneBurstThenSilenceSource
    completions = []
    pipeline.subscribe(
        lambda kind, payload: completions.append(payload) if kind == "complete" else None
    )
    session_id = pipeline.create_session("stale completion")
    pipeline.start_capture()
    assert translator.started.wait(3), "translation did not reach the blocking HTTP boundary"
    wait_for(
        lambda: bool(storage.session_segments(session_id)),
        timeout=3,
        message="speech segment was not captured",
    )
    segment_end = storage.session_segments(session_id)[0].end_ms
    wait_for(
        lambda: pipeline._latest_capture_end_ms.get(session_id, 0) > segment_end + 1000,
        timeout=3,
        message="capture clock did not advance before completion",
    )
    translator.release.set()
    wait_for(lambda: bool(completions), timeout=3, message="completion event was not emitted")
    assert completions[0]["capture_end_ms"] - segment_end > 1000, (
        "overlay staleness must use the live capture clock carried with the completion event"
    )
    pipeline.stop(close_session=False)
    storage.close()


def test_revoking_cloud_consent_stops_new_http_after_inflight_completes(tmp_path):
    translator = BlockingTranslator()
    storage, _recognizer, pipeline = make_pipeline(tmp_path, translator)
    pipeline.audio_source_factory = TwoBurstSource
    session_id = pipeline.create_session("consent revocation")
    pipeline.start_capture()
    assert translator.started.wait(3), "first translation did not reach the HTTP boundary"
    pipeline.config.cloud_consent = False
    translator.release.set()
    wait_for(
        lambda: len(storage.session_segments(session_id)) == 2
        and any(
            segment.state == SegmentState.COMPLETE
            for segment in storage.session_segments(session_id)
        ),
        timeout=4,
        message="in-flight translation did not finish after consent revocation",
    )
    time.sleep(0.4)
    assert translator.calls == 1, (
        "revoking cloud consent must prevent new HTTP requests; the already in-flight request may finish"
    )
    states = [segment.state for segment in storage.session_segments(session_id)]
    assert states.count(SegmentState.RECOGNIZED) == 1
    pipeline.stop(close_session=False)
    storage.close()


def test_translation_client_reset_discards_cached_credentials_and_endpoint(tmp_path):
    translators = []

    def factory():
        translator = FakeTranslator()
        translators.append(translator)
        return translator

    storage, _recognizer, pipeline = make_pipeline(tmp_path, FakeTranslator())
    pipeline.translation_client_factory = factory
    first = pipeline._client()
    assert pipeline._client() is first
    pipeline.reset_translation_client()
    second = pipeline._client()
    assert second is not first
    assert len(translators) == 2
    pipeline.stop(close_session=False)
    storage.close()


def test_pcmless_captured_zombie_does_not_block_or_spin_asr_queue(tmp_path):
    """A CAPTURED segment whose PCM expired must become terminal, not jam the queue."""
    import sqlite3

    translator = FakeTranslator()
    storage, _recognizer, pipeline = make_pipeline(tmp_path, translator)
    session_id = pipeline.create_session("zombie queue")

    zombie_id, _ = storage.add_captured_segment(
        session_id=session_id, start_ms=0, end_ms=500, pcm16le=b"\x01" * 320
    )
    conn = sqlite3.connect(tmp_path / "history.sqlite3")
    conn.execute("UPDATE segments SET pending_pcm=NULL WHERE id=?", (zombie_id,))
    conn.commit()
    conn.close()

    pipeline.start_capture()
    wait_for(
        lambda: any(
            segment.state == SegmentState.COMPLETE
            for segment in storage.session_segments(session_id)
        ),
        timeout=5,
        message="live segment never completed: expired-PCM zombie jams the ASR queue",
    )
    segments = {segment.id: segment for segment in storage.session_segments(session_id)}
    zombie = segments[zombie_id]
    terminal_states = {
        SegmentState.ASR_FAILED,
        SegmentState.NO_SPEECH,
        SegmentState.MT_FAILED,
        SegmentState.COMPLETE,
    }
    assert zombie.state in terminal_states, (
        f"zombie must reach a terminal state instead of spinning in CAPTURED, got {zombie.state}"
    )
    pipeline.stop(close_session=False)
    storage.close()


def test_auto_language_needs_language_segments_are_promoted_after_stabilization(tmp_path):
    """Auto mode must not lose early utterances captured before language stabilization."""
    translator = FakeTranslator()
    storage, recognizer, pipeline = make_pipeline(tmp_path, translator)
    pipeline.config.source_mode = "auto"
    pipeline.audio_source_factory = lambda: BurstSource(8, frame_delay=0.01)
    session_id = pipeline.create_session("auto language")
    pipeline.start_capture()
    wait_for(
        lambda: len(storage.session_segments(session_id)) == 8
        and all(
            segment.state == SegmentState.COMPLETE
            for segment in storage.session_segments(session_id)
        ),
        timeout=25,
        message="pre-stabilization utterances were lost instead of promoted after language lock",
    )
    assert recognizer.calls == 8, (
        "promotion must reuse stored text; re-running ASR would waste CPU and break the durable contract"
    )
    txt = tmp_path / "sessions" / session_id / "transcript.de.txt"

    def transcript_complete() -> bool:
        if not txt.exists():
            return False
        lines = [line for line in txt.read_text(encoding="utf-8").splitlines() if line.strip()]
        return len(lines) == 8

    try:
        wait_for(
            transcript_complete,
            timeout=10,
            message="promoted segments never reached the automatic transcript",
        )
    except AssertionError:
        events = storage.session_events(session_id)
        event_summary = [(row["type"], row["safe_detail"]) for row in events]
        raise AssertionError(
            "promoted segments never reached the automatic transcript; "
            f"events={event_summary}; archive_status={pipeline.archive_status}"
        ) from None

    pipeline.stop(close_session=False)
    storage.close()
