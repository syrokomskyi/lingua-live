"""Single-process capture → ASR → guarded translation pipeline."""

from __future__ import annotations

import contextlib
import queue
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from .audio import AudioSource
from .config import AppConfig
from .contracts import (
    CaptureStatus,
    CloudStatus,
    SegmentState,
    TranslationErrorKind,
    TranslationFailure,
    TranslationSuccess,
)
from .credentials import CredentialStore
from .export import ProjectionService
from .quota import QuotaBlockedError, iso_now
from .recognition import SessionLanguageStabilizer, SpeechRecognizer
from .storage import Storage
from .translation import retry_delay_seconds
from .vad import VAD_FRAME_MS, SpeechSegmenter, VoiceActivityDetector


def _iso_days_ago(days: int) -> str:
    return (
        (datetime.now(UTC) - timedelta(days=days))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


def _iso_after(seconds: float) -> str:
    return (
        (datetime.now(UTC) + timedelta(seconds=seconds))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


class Pipeline:
    """Threaded runtime with bounded in-memory queues and durable SQLite handoff."""

    def __init__(
        self,
        *,
        storage: Storage,
        config: AppConfig,
        recognizer: SpeechRecognizer,
        vad_factory: Callable[[], VoiceActivityDetector],
        credential_store: CredentialStore,
        translation_client_factory: Callable[[], Any] | None = None,
        audio_source_factory: Callable[[], AudioSource] | None = None,
    ):
        self.storage = storage
        self.config = config
        self.recognizer = recognizer
        self.vad_factory = vad_factory
        self.credential_store = credential_store
        self.translation_client_factory = translation_client_factory
        self.audio_source_factory = audio_source_factory
        self.projection = ProjectionService(storage)
        self.active_session_id: str | None = None
        self.capture_status = CaptureStatus.STOPPED
        self.cloud_status = CloudStatus.DISABLED
        self.asr_status = "idle"
        self.archive_status = "idle"
        self._listeners: list[Callable[[str, dict[str, Any]], None]] = []
        self._raw_queue: queue.Queue[tuple[str, object]] = queue.Queue(maxsize=128)
        self._projection_queue: queue.Queue[str | None] = queue.Queue()
        self._stop_workers = threading.Event()
        self._capture_stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._projection_thread: threading.Thread | None = None
        self._capture_thread: threading.Thread | None = None
        self._source: AudioSource | None = None
        self._source_lock = threading.Lock()
        self._language: dict[str, SessionLanguageStabilizer] = {}
        self._language_probe_end_ms: dict[str, int] = {}
        self._time_offsets: dict[str, int] = {}
        self._capture_ended_monotonic: dict[str, float] = {}
        self._translation_client = None
        self._transient_failures = 0
        self._breaker_until: datetime | None = None
        self._live_jobs_since_backlog = 0
        self._capture_run = 0
        self._latest_capture_end_ms: dict[str, int] = {}

    def subscribe(self, listener: Callable[[str, dict[str, Any]], None]) -> None:
        self._listeners.append(listener)

    def _emit(self, kind: str, payload: dict[str, Any]) -> None:
        for listener in list(self._listeners):
            with contextlib.suppress(Exception):
                listener(kind, payload)

    def create_session(self, title: str | None = None) -> str:
        session_id = self.storage.create_session(
            title=title or time.strftime("Session %Y-%m-%d %H:%M"),
            target_lang=self.config.target_lang,
            source_mode=self.config.source_mode,
            profile_id=self.config.profile_id,
        )
        self.active_session_id = session_id
        self._time_offsets[session_id] = 0
        self._emit("session", {"session_id": session_id, "action": "created"})
        return session_id

    def new_session(self, title: str | None = None) -> str:
        if self.capture_status == CaptureStatus.LISTENING:
            self.pause_capture()
        if self.active_session_id:
            self.storage.close_session(self.active_session_id)
        session_id = self.create_session(title)
        if self.audio_source_factory is not None:
            self.start_capture()
        return session_id

    def start_workers(self) -> None:
        if self._threads and any(thread.is_alive() for thread in self._threads):
            return
        self._stop_workers.clear()
        self._projection_thread = threading.Thread(
            target=self._projection_loop, name="lingualive-projection", daemon=True
        )
        self._threads = [
            threading.Thread(target=self._segment_loop, name="lingualive-segmenter", daemon=True),
            threading.Thread(target=self._asr_loop, name="lingualive-asr", daemon=True),
            threading.Thread(
                target=self._translation_loop, name="lingualive-translation", daemon=True
            ),
            self._projection_thread,
        ]
        for thread in self._threads:
            thread.start()

    def start_capture(self) -> None:
        if self.audio_source_factory is None:
            raise RuntimeError("no audio source factory configured")
        if self.active_session_id is None:
            self.create_session()
        if self._capture_thread and self._capture_thread.is_alive():
            return
        session_id = self.active_session_id
        ended_at = self._capture_ended_monotonic.pop(session_id, None) if session_id else None
        if session_id and ended_at is not None:
            gap_ms = int((time.monotonic() - ended_at) * 1000)
            if gap_ms >= VAD_FRAME_MS:
                base = self._time_offsets.get(session_id, 0)
                self._time_offsets[session_id] = base + gap_ms
                with contextlib.suppress(Exception):
                    self.storage.add_event(
                        session_id=session_id,
                        event_type="capture_gap",
                        start_ms=base,
                        end_ms=base + gap_ms,
                        safe_detail="capture paused/interrupted; timeline preserved",
                    )
        self.start_workers()
        self._capture_stop.clear()
        self._capture_run += 1
        self.capture_status = CaptureStatus.LISTENING
        self._capture_thread = threading.Thread(
            target=self._capture_loop,
            args=(self._capture_run,),
            name="lingualive-capture",
            daemon=True,
        )
        self._capture_thread.start()
        self._emit("capture", {"status": self.capture_status.value})

    def pause_capture(self) -> None:
        self.capture_status = CaptureStatus.PAUSED
        self._capture_stop.set()
        with self._source_lock:
            source = self._source
        if source is not None:
            with contextlib.suppress(Exception):
                source.close()
        if (
            self._capture_thread
            and self._capture_thread.is_alive()
            and threading.current_thread() is not self._capture_thread
        ):
            self._capture_thread.join(timeout=1.0)
        self._emit("capture", {"status": CaptureStatus.PAUSED.value})

    def resume_capture(self) -> None:
        if self.audio_source_factory is not None:
            self.start_capture()

    def stop(self, *, close_session: bool = True, wait: bool = True) -> None:
        self.pause_capture()
        if close_session and self.active_session_id:
            self.storage.close_session(self.active_session_id)
        if wait and self._capture_thread:
            self._capture_thread.join(timeout=3)
        self._stop_workers.set()
        if wait:
            # Producers drain before the projection consumer retires: in-flight
            # work keeps committing completions after the stop flag is set, and
            # those final requests must still find a live projection worker.
            for thread in self._threads:
                if thread is not self._projection_thread:
                    thread.join(timeout=3)
        self._projection_queue.put(None)
        if wait and self._projection_thread is not None:
            self._projection_thread.join(timeout=3)
        self.capture_status = CaptureStatus.STOPPED

    def _capture_loop(self, run_id: int) -> None:
        assert self.audio_source_factory is not None
        session_id = self.active_session_id
        dropped = 0
        pending_gap_ms = 0
        source = self.audio_source_factory()
        with self._source_lock:
            self._source = source
        try:
            self._raw_queue.put(("start", (session_id, run_id)), timeout=1)
            self._emit("capture_started", {"session_id": session_id, "monotonic": time.monotonic()})
            for frame in source.frames():
                if self._capture_stop.is_set() or self._stop_workers.is_set():
                    break
                frame_ms = max(1, round(len(frame.samples) * 1000 / frame.sample_rate))
                try:
                    # Dropped-frame gaps ride on the next frame that actually
                    # enters the queue, so the discontinuity is applied exactly
                    # where it happened instead of overtaking the backlog.
                    self._raw_queue.put_nowait(("frame", (frame, pending_gap_ms)))
                    pending_gap_ms = 0
                except queue.Full:
                    dropped += 1
                    pending_gap_ms += frame_ms
        except Exception as exc:
            if not self._capture_stop.is_set():
                self.capture_status = CaptureStatus.ERROR
                if session_id:
                    with contextlib.suppress(Exception):
                        self.storage.add_event(
                            session_id=session_id,
                            event_type="capture_gap",
                            safe_detail=f"render endpoint read failed: {type(exc).__name__}",
                        )
                self._emit("capture_error", {"safe_code": type(exc).__name__})
        finally:
            if (
                not self._capture_stop.is_set()
                and not self._stop_workers.is_set()
                and self.capture_status == CaptureStatus.LISTENING
            ):
                self.capture_status = CaptureStatus.STOPPED
            with contextlib.suppress(Exception):
                source.close()
            with self._source_lock:
                if self._source is source:
                    self._source = None
            with contextlib.suppress(queue.Full):
                if pending_gap_ms:
                    self._raw_queue.put(("gap", (session_id, run_id, pending_gap_ms)), timeout=1)
            with contextlib.suppress(queue.Full):
                self._raw_queue.put(("eof", (session_id, run_id)), timeout=1)
            if session_id:
                self._capture_ended_monotonic[session_id] = time.monotonic()
            if dropped and session_id:
                with contextlib.suppress(Exception):
                    self.storage.add_event(
                        session_id=session_id,
                        event_type="capture_gap",
                        safe_detail=f"bounded memory queue overflow dropped {dropped} frame(s)",
                    )

    def _segment_loop(self) -> None:
        segmenter: SpeechSegmenter | None = None
        segmenter_run = -1
        # Shutdown drain semantics: once the capture thread has ended there is a
        # finite, bounded number of queued items left, and every one of them is
        # already-captured audio the user expects to survive pressing stop.
        # Exit only when stop was requested *and* the queue has been drained,
        # so the eof final flush always runs for an in-progress utterance.
        while True:
            try:
                kind, payload = self._raw_queue.get(timeout=0.1)
            except queue.Empty:
                if self._stop_workers.is_set():
                    break
                continue
            if kind == "start":
                session_id, run_id = payload  # type: ignore[misc]
                if session_id is None:
                    continue
                segmenter = SpeechSegmenter(
                    session_id=session_id,
                    vad=self.vad_factory(),
                    initial_sequence=0,
                    time_offset_ms=self._time_offsets.get(session_id, 0),
                )
                segmenter_run = run_id
                continue
            if segmenter is None:
                continue
            if kind == "gap":
                session_id, run_id, gap_ms = payload  # type: ignore[misc]
                if run_id == segmenter_run:
                    try:
                        for segment in segmenter.gap(int(gap_ms)):
                            self._write_captured(segment)
                        self._note_capture_clock(segmenter.session_id, segmenter.next_output_ms)
                    except Exception as exc:
                        self._archive_error(
                            segmenter.session_id, "segmenter_gap_error", type(exc).__name__
                        )
                continue
            if kind == "frame":
                frame, preceding_gap_ms = payload  # type: ignore[misc]
                try:
                    if preceding_gap_ms:
                        for segment in segmenter.gap(int(preceding_gap_ms)):
                            self._write_captured(segment)
                    if frame.discontinuity:
                        for segment in segmenter.flush(final=False):
                            self._write_captured(segment)
                    segments = segmenter.process(frame)
                    self._note_capture_clock(segmenter.session_id, segmenter.next_output_ms)
                    for segment in segments:
                        self._write_captured(segment)
                except Exception as exc:
                    self._archive_error(segmenter.session_id, "segmenter_error", type(exc).__name__)
                continue
            if kind == "eof":
                session_id, run_id = payload  # type: ignore[misc]
                if run_id != segmenter_run:
                    continue
                try:
                    for segment in segmenter.flush(final=True):
                        self._write_captured(segment)
                    self._note_capture_clock(segmenter.session_id, segmenter.next_output_ms)
                    self._time_offsets[segmenter.session_id] = max(
                        self._time_offsets.get(segmenter.session_id, 0),
                        segmenter.next_output_ms,
                    )
                except Exception as exc:
                    self._archive_error(segmenter.session_id, "flush_error", type(exc).__name__)
                segmenter = None

    def _note_capture_clock(self, session_id: str, end_ms: int) -> None:
        self._latest_capture_end_ms[session_id] = max(
            self._latest_capture_end_ms.get(session_id, 0), int(end_ms)
        )

    def _write_captured(self, segment) -> None:
        try:
            segment_id, sequence = self.storage.add_captured_segment(
                session_id=segment.session_id,
                start_ms=segment.start_ms,
                end_ms=segment.end_ms,
                pcm16le=segment.pcm16le,
                speech_end_ms=segment.speech_end_ms,
            )
            self._note_capture_clock(segment.session_id, segment.end_ms)
            self._emit(
                "captured",
                {
                    "session_id": segment.session_id,
                    "segment_id": segment_id,
                    "sequence": sequence,
                    "end_ms": segment.end_ms,
                    "monotonic": time.monotonic(),
                },
            )
        except Exception as exc:
            self.capture_status = CaptureStatus.ERROR
            self._capture_stop.set()
            with self._source_lock:
                source = self._source
            if source is not None:
                with contextlib.suppress(Exception):
                    source.close()
            self._archive_error(segment.session_id, "capture_write_error", type(exc).__name__)

    def _archive_error(self, session_id: str | None, event_type: str, safe_code: str) -> None:
        self.archive_status = "error"
        with contextlib.suppress(Exception):
            self.storage.add_event(
                session_id=session_id, event_type=event_type, safe_detail=safe_code
            )
        self._emit("archive_error", {"session_id": session_id, "safe_code": safe_code})

    def _asr_loop(self) -> None:
        while not self._stop_workers.is_set():
            job = self.storage.next_asr_job(self.active_session_id)
            if job is None:
                time.sleep(0.08)
                continue
            session = self.storage.get_session(job.session_id)
            if session is None:
                continue
            if job.pending_pcm is None:
                self.storage.complete_asr_terminal(
                    segment_id=job.id,
                    state=SegmentState.ASR_FAILED,
                    model_revision="none",
                    error_code="pcm_expired",
                )
                continue
            try:
                recognizer_mode = session.source_mode
                if session.source_mode == "auto":
                    stabilizer = self._language.setdefault(
                        job.session_id, SessionLanguageStabilizer()
                    )
                    stable_before = stabilizer.stable_language
                    last_probe = self._language_probe_end_ms.get(job.session_id, -10_000)
                    probe_auto = stable_before is None or job.end_ms - last_probe >= 10_000
                    recognizer_mode = "auto" if probe_auto else stable_before
                    if probe_auto:
                        self._language_probe_end_ms[job.session_id] = job.end_ms
                self._emit("asr_start", {"segment_id": job.id, "monotonic": time.monotonic()})
                asr_started = time.monotonic()
                result = self.recognizer.recognize(job.pending_pcm, source_mode=recognizer_mode)
                self._emit(
                    "asr_end",
                    {
                        "segment_id": job.id,
                        "monotonic": time.monotonic(),
                        "elapsed_seconds": time.monotonic() - asr_started,
                    },
                )
                self.asr_status = "ready"
                if not result.text.strip():
                    self.storage.complete_asr_terminal(
                        segment_id=job.id,
                        state=SegmentState.NO_SPEECH,
                        model_revision=result.model_revision,
                        error_code="no_speech",
                    )
                    continue
                if session.source_mode != "auto":
                    self.storage.complete_asr_recognized(
                        segment_id=job.id,
                        text=result.text,
                        source_lang=session.source_mode,
                        model_revision=result.model_revision,
                    )
                    continue
                stabilizer = self._language.setdefault(job.session_id, SessionLanguageStabilizer())
                decision = stabilizer.observe(
                    result.source_lang, result.language_probability, job.end_ms - job.start_ms
                )
                if decision.needs_language or decision.language is None:
                    self.storage.complete_asr_needs_language(
                        segment_id=job.id,
                        text=result.text,
                        model_revision=result.model_revision,
                    )
                else:
                    self.storage.complete_asr_recognized(
                        segment_id=job.id,
                        text=result.text,
                        source_lang=decision.language,
                        model_revision=result.model_revision,
                    )
                    promoted = self.storage.promote_needs_language(
                        session_id=job.session_id, source_lang=decision.language
                    )
                    if promoted:
                        self._request_projection(job.session_id)
            except Exception as exc:
                with contextlib.suppress(Exception):
                    self.storage.complete_asr_terminal(
                        segment_id=job.id,
                        state=SegmentState.ASR_FAILED,
                        model_revision=getattr(self.recognizer, "model_revision", "unknown"),
                        error_code=type(exc).__name__,
                    )
                self.asr_status = "error"
                self._emit("asr_error", {"segment_id": job.id, "safe_code": type(exc).__name__})

    def _translation_loop(self) -> None:
        while not self._stop_workers.is_set():
            now = datetime.now(UTC)
            if self._breaker_until and now < self._breaker_until:
                if self.cloud_status != CloudStatus.RATE_LIMITED:
                    self.cloud_status = CloudStatus.OFFLINE
                time.sleep(0.2)
                continue
            candidates = self.storage.eligible_translation_segments(now_iso=iso_now(), limit=30)
            if not candidates:
                time.sleep(0.08)
                continue
            job = self._choose_translation_job(candidates)
            if job is None:
                time.sleep(0.08)
                continue
            session = self.storage.get_session(job.session_id)
            if session is None or not job.source_text or not job.source_lang:
                continue
            if job.source_lang == session.target_lang:
                if self.storage.complete_identity(
                    segment_id=job.id, expected_generation=session.generation
                ):
                    committed_monotonic = time.monotonic()
                    self._request_projection(job.session_id)
                    self._emit(
                        "complete",
                        {
                            "session_id": job.session_id,
                            "segment_id": job.id,
                            "provider": "identity",
                            "committed_monotonic": committed_monotonic,
                            "capture_end_ms": self._latest_capture_end_ms.get(
                                job.session_id, job.end_ms
                            ),
                        },
                    )
                continue
            if not self.config.can_send_cloud:
                self.cloud_status = CloudStatus.DISABLED
                time.sleep(0.2)
                continue
            key = self.credential_store.get_key(session.profile_id)
            if not key:
                self.cloud_status = CloudStatus.AUTH_ERROR
                time.sleep(0.5)
                continue
            client = self._client()
            if client is None:
                self.cloud_status = CloudStatus.ERROR
                time.sleep(0.5)
                continue
            attempt_id = str(uuid.uuid4())
            try:
                began = self.storage.begin_translation(
                    segment_id=job.id,
                    attempt_id=attempt_id,
                    profile_id=session.profile_id,
                    text=job.source_text,
                    cap_chars=self.config.quota_cap_chars,
                    consent=self.config.can_send_cloud,
                    expected_generation=session.generation,
                )
            except QuotaBlockedError as exc:
                self.cloud_status = (
                    CloudStatus.QUOTA_EXHAUSTED
                    if "quota" in exc.safe_code
                    else CloudStatus.DISABLED
                )
                self._emit("cloud_blocked", {"safe_code": exc.safe_code})
                time.sleep(0.5)
                continue
            if not began:
                continue
            usage = self.storage.quota_usage_since(_iso_days_ago(31))
            if usage >= int(self.config.quota_cap_chars * 0.8):
                self._emit(
                    "quota_warning",
                    {
                        "safe_code": "local_quota_80_percent",
                        "used_chars": usage,
                        "cap_chars": self.config.quota_cap_chars,
                    },
                )
            self.cloud_status = CloudStatus.CONNECTING
            result = client.translate(
                text=job.source_text,
                source_lang=job.source_lang,
                target_lang=session.target_lang,
                attempt_id=attempt_id,
            )
            if isinstance(result, TranslationSuccess):
                committed = self.storage.complete_translation(
                    segment_id=job.id,
                    attempt_id=attempt_id,
                    target_text=result.text,
                    provider=result.provider,
                    expected_generation=session.generation,
                )
                if committed:
                    committed_monotonic = time.monotonic()
                    self._transient_failures = 0
                    self.cloud_status = CloudStatus.READY
                    self._request_projection(job.session_id)
                    self._emit(
                        "complete",
                        {
                            "session_id": job.session_id,
                            "segment_id": job.id,
                            "provider": result.provider,
                            "committed_monotonic": committed_monotonic,
                            "capture_end_ms": self._latest_capture_end_ms.get(
                                job.session_id, job.end_ms
                            ),
                        },
                    )
                continue
            self._handle_translation_failure(job, attempt_id, session.generation, result)

    def _choose_translation_job(self, candidates):
        if self.capture_status != CaptureStatus.LISTENING:
            return candidates[0]
        latest_end = self._latest_capture_end_ms.get(self.active_session_id or "", 0)
        fresh = [
            item
            for item in candidates
            if item.session_id == self.active_session_id and latest_end - item.end_ms <= 8000
        ]
        backlog = [item for item in candidates if item not in fresh]
        if fresh and (self._live_jobs_since_backlog < 5 or not backlog):
            self._live_jobs_since_backlog += 1
            return fresh[0]
        if backlog:
            self._live_jobs_since_backlog = 0
            return backlog[0]
        return fresh[0] if fresh else None

    def reset_translation_client(self) -> None:
        client = self._translation_client
        self._translation_client = None
        if client is not None:
            with contextlib.suppress(Exception):
                client.close()

    def _client(self):
        if self.translation_client_factory is None:
            return None
        if self._translation_client is None:
            self._translation_client = self.translation_client_factory()
        return self._translation_client

    def _handle_translation_failure(
        self, job, attempt_id: str, generation: int, failure: TranslationFailure
    ) -> None:
        delay = None
        if failure.kind in {TranslationErrorKind.TRANSIENT, TranslationErrorKind.RATE_LIMITED}:
            delay = retry_delay_seconds(job.attempt_count, failure.retry_after_seconds)
        retry_at = (
            _iso_after(delay)
            if delay is not None
            and failure.kind in {TranslationErrorKind.TRANSIENT, TranslationErrorKind.RATE_LIMITED}
            else None
        )
        outcome = (
            "UNCERTAIN"
            if failure.kind
            in {TranslationErrorKind.TRANSIENT, TranslationErrorKind.INVALID_RESPONSE}
            else "FAILED"
        )
        self.storage.fail_translation(
            segment_id=job.id,
            attempt_id=attempt_id,
            expected_generation=generation,
            retry_at=retry_at,
            error_code=failure.safe_code,
            outcome=outcome,
        )
        if failure.kind == TranslationErrorKind.QUOTA_EXHAUSTED:
            self.storage.set_provider_quota_exhausted(True)
            self.cloud_status = CloudStatus.QUOTA_EXHAUSTED
        elif failure.kind == TranslationErrorKind.AUTH:
            self.cloud_status = CloudStatus.AUTH_ERROR
        elif failure.kind == TranslationErrorKind.RATE_LIMITED:
            self.cloud_status = CloudStatus.RATE_LIMITED
            if failure.retry_after_seconds:
                self._breaker_until = datetime.now(UTC) + timedelta(
                    seconds=failure.retry_after_seconds
                )
        elif failure.kind == TranslationErrorKind.TRANSIENT:
            self._transient_failures += 1
            self.cloud_status = CloudStatus.OFFLINE
            if self._transient_failures >= 3:
                self._breaker_until = datetime.now(UTC) + timedelta(seconds=300)
        else:
            self.cloud_status = CloudStatus.ERROR
        self._emit("translation_failed", {"segment_id": job.id, "safe_code": failure.safe_code})

    def _request_projection(self, session_id: str) -> None:
        with contextlib.suppress(queue.Full):
            self._projection_queue.put_nowait(session_id)

    def _projection_loop(self) -> None:
        pending: set[str] = set()
        while True:
            try:
                item = self._projection_queue.get(timeout=0.1)
            except queue.Empty:
                item = "timeout"
            if item is None and self._stop_workers.is_set():
                break
            if isinstance(item, str) and item != "timeout":
                pending.add(item)
            if not pending:
                continue
            while True:
                try:
                    more = self._projection_queue.get_nowait()
                except queue.Empty:
                    break
                if more is None:
                    self._stop_workers.set()
                    break
                if isinstance(more, str):
                    pending.add(more)
            for session_id in sorted(pending):
                _, _, exported = self.projection.rebuild_session(session_id)
                if exported:
                    self.archive_status = "ready"
                    self._emit(
                        "projection", {"session_id": session_id, "monotonic": time.monotonic()}
                    )
                else:
                    self.archive_status = "export_error"
                    self._emit("export_error", {"session_id": session_id})
            pending.clear()

    def diagnostics(self) -> dict[str, object]:
        stats = self.storage.storage_stats()
        return {
            "capture": self.capture_status.value,
            "asr": self.asr_status,
            "cloud": self.cloud_status.value,
            "archive": self.archive_status,
            "active_session_id": self.active_session_id,
            "db_bytes": stats.db_bytes,
            "wal_bytes": stats.wal_bytes,
            "pending_pcm_bytes": stats.pending_pcm_bytes,
            "data_dir_bytes": stats.data_dir_bytes,
            "free_bytes": stats.free_bytes,
        }
