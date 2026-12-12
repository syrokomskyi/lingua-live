"""Shared contracts for LinguaLive.

The module deliberately contains no runtime service implementation.  It is the
small vocabulary used by capture, recognition, translation, persistence, and UI.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

SUPPORTED_LANGUAGES = frozenset({"ru", "uk", "en", "de"})
TARGET_LANGUAGES = frozenset({"de", "en", "ru", "uk"})
DEFAULT_TARGET_LANGUAGE = "de"
AZURE_PROVIDER_ID = "azure-translator-v3"
IDENTITY_PROVIDER_ID = "identity"
FIXED_TEST_TEXT = "We will find a way."


class SegmentState(StrEnum):
    CAPTURED = "CAPTURED"
    NEEDS_LANGUAGE = "NEEDS_LANGUAGE"
    ASR_FAILED = "ASR_FAILED"
    NO_SPEECH = "NO_SPEECH"
    RECOGNIZED = "RECOGNIZED"
    TRANSLATING = "TRANSLATING"
    RETRY_WAIT = "RETRY_WAIT"
    MT_FAILED = "MT_FAILED"
    COMPLETE = "COMPLETE"


class SessionState(StrEnum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    INTERRUPTED = "INTERRUPTED"


class CaptureStatus(StrEnum):
    LOADING = "loading"
    LISTENING = "listening"
    PAUSED = "paused"
    ERROR = "error"
    STOPPED = "stopped"


class CloudStatus(StrEnum):
    DISABLED = "disabled"
    READY = "ready"
    CONNECTING = "connecting"
    OFFLINE = "offline"
    RATE_LIMITED = "rate_limited"
    QUOTA_EXHAUSTED = "quota_exhausted"
    AUTH_ERROR = "auth_error"
    ERROR = "error"


class TranslationErrorKind(StrEnum):
    TRANSIENT = "transient"
    PERMANENT = "permanent"
    AUTH = "auth"
    QUOTA_EXHAUSTED = "quota_exhausted"
    RATE_LIMITED = "rate_limited"
    INVALID_RESPONSE = "invalid_response"
    BLOCKED = "blocked"


@dataclass(frozen=True, slots=True)
class AudioFrame:
    samples: object  # numpy.ndarray[float32], mono normalized
    sample_rate: int
    monotonic_ms: int
    discontinuity: bool = False


@dataclass(frozen=True, slots=True)
class SpeechSegment:
    session_id: str
    sequence: int
    start_ms: int
    end_ms: int
    pcm16le: bytes
    speech_end_ms: int


@dataclass(frozen=True, slots=True)
class RecognitionResult:
    text: str
    source_lang: str | None
    language_probability: float
    status: str
    model_revision: str
    no_speech_probability: float = 0.0


@dataclass(frozen=True, slots=True)
class TranslationSuccess:
    text: str
    target_lang: str
    provider: str = AZURE_PROVIDER_ID


@dataclass(frozen=True, slots=True)
class TranslationFailure:
    kind: TranslationErrorKind
    safe_code: str
    retry_after_seconds: float | None = None


@dataclass(frozen=True, slots=True)
class SessionRecord:
    id: str
    title: str
    created_at: str
    ended_at: str | None
    state: SessionState
    target_lang: str
    source_mode: str
    profile_id: str
    generation: int
    projection_revision: int


@dataclass(frozen=True, slots=True)
class SegmentRecord:
    id: str
    session_id: str
    sequence: int
    start_ms: int
    end_ms: int
    state: SegmentState
    source_lang: str | None
    source_text: str | None
    target_text: str | None
    pending_pcm: bytes | None
    asr_model_revision: str | None
    mt_provider: str | None
    attempt_count: int
    next_attempt_at: str | None
    error_code: str | None
    completed_at: str | None
    speech_end_ms: int | None = None
