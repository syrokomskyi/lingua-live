"""Local faster-whisper recognition and session language stabilization."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .audio import pcm16le_bytes_to_float32
from .contracts import SUPPORTED_LANGUAGES, RecognitionResult


class SpeechRecognizer(Protocol):
    model_revision: str

    def recognize(self, pcm16le: bytes, *, source_mode: str) -> RecognitionResult: ...


@dataclass(slots=True)
class LanguageDecision:
    language: str | None
    stable: bool
    needs_language: bool


class SessionLanguageStabilizer:
    """Conservative auto-language state for one session.

    Initial decision requires at least 3 seconds of speech evidence and a
    probability of 0.75. A later change requires two consecutive confident
    observations for the same different language. Short segments reuse the
    established language instead of inventing a new one.
    """

    def __init__(self, initial_seconds: float = 3.0, probability_threshold: float = 0.75):
        self.initial_seconds = initial_seconds
        self.probability_threshold = probability_threshold
        self._stable_language: str | None = None
        self._evidence_seconds = 0.0
        self._pending_change: str | None = None
        self._pending_change_count = 0

    @property
    def stable_language(self) -> str | None:
        return self._stable_language

    def observe(
        self, language: str | None, probability: float, duration_ms: int
    ) -> LanguageDecision:
        if language not in SUPPORTED_LANGUAGES:
            language = None
        confident = language is not None and probability >= self.probability_threshold
        if self._stable_language is None:
            if confident:
                self._evidence_seconds += max(0, duration_ms) / 1000.0
                if self._evidence_seconds >= self.initial_seconds:
                    self._stable_language = language
                    return LanguageDecision(language, True, False)
            return LanguageDecision(language if confident else None, False, True)
        if language is None:
            return LanguageDecision(self._stable_language, True, False)
        if language == self._stable_language:
            self._pending_change = None
            self._pending_change_count = 0
            return LanguageDecision(self._stable_language, True, False)
        if confident:
            if self._pending_change == language:
                self._pending_change_count += 1
            else:
                self._pending_change = language
                self._pending_change_count = 1
            if self._pending_change_count >= 2:
                self._stable_language = language
                self._pending_change = None
                self._pending_change_count = 0
                return LanguageDecision(language, True, False)
        return LanguageDecision(self._stable_language, True, False)


class FasterWhisperRecognizer:
    """CPU-only local recognizer using a verified immutable model directory."""

    def __init__(self, *, model_dir: Path, profile: str, cpu_threads: int, revision: str):
        if profile not in {"base", "small"}:
            raise ValueError("ASR profile must be base or small")
        self.model_dir = model_dir
        self.profile = profile
        self.cpu_threads = cpu_threads
        self.model_revision = revision
        self._model = None

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            beam = 3 if self.profile == "small" else 1
            self._beam_size = beam
            self._model = WhisperModel(
                str(self.model_dir),
                device="cpu",
                compute_type="int8",
                cpu_threads=self.cpu_threads,
                local_files_only=True,
            )
        return self._model

    def recognize(self, pcm16le: bytes, *, source_mode: str) -> RecognitionResult:
        model = self._load()
        audio = pcm16le_bytes_to_float32(pcm16le)
        language = None if source_mode == "auto" else source_mode
        segments, info = model.transcribe(
            audio,
            language=language,
            task="transcribe",
            temperature=0,
            beam_size=getattr(self, "_beam_size", 3 if self.profile == "small" else 1),
            vad_filter=False,
            condition_on_previous_text=False,
        )
        text = " ".join(part.text.strip() for part in segments if part.text.strip()).strip()
        detected = getattr(info, "language", None)
        probability = float(getattr(info, "language_probability", 0.0) or 0.0)
        if source_mode != "auto":
            detected = source_mode
            probability = 1.0
        if not text:
            return RecognitionResult(
                text="",
                source_lang=None,
                language_probability=probability,
                status="no_speech",
                model_revision=self.model_revision,
                no_speech_probability=1.0,
            )
        return RecognitionResult(
            text=text,
            source_lang=detected if detected in SUPPORTED_LANGUAGES else None,
            language_probability=probability,
            status="ok",
            model_revision=self.model_revision,
        )


class StaticRecognizer:
    """Deterministic test recognizer."""

    def __init__(self, text: str = "test", language: str = "en", probability: float = 0.99):
        self.text = text
        self.language = language
        self.probability = probability
        self.model_revision = "static-test"
        self.calls = 0

    def recognize(self, pcm16le: bytes, *, source_mode: str) -> RecognitionResult:
        del pcm16le
        self.calls += 1
        language = self.language if source_mode == "auto" else source_mode
        return RecognitionResult(
            text=self.text,
            source_lang=language,
            language_probability=self.probability,
            status="ok",
            model_revision=self.model_revision,
        )
