"""Silero VAD and speech segmentation."""

from __future__ import annotations

from pathlib import Path
from typing import Protocol

import numpy as np
import soxr

from .audio import TARGET_SAMPLE_RATE, float32_to_pcm16le
from .contracts import AudioFrame, SpeechSegment

VAD_FRAME_SAMPLES = 512
VAD_FRAME_MS = 32


class VoiceActivityDetector(Protocol):
    def probability(self, frame16k: np.ndarray) -> float: ...

    def reset(self) -> None: ...


class SileroOnnxVad:
    """Small stateful wrapper around the verified Silero ONNX artifact."""

    def __init__(self, model_path: Path):
        import onnxruntime as ort

        self._session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
        input_names = {item.name for item in self._session.get_inputs()}
        self._has_sr = "sr" in input_names
        self.reset()

    def reset(self) -> None:
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros(64, dtype=np.float32)

    def probability(self, frame16k: np.ndarray) -> float:
        if len(frame16k) != VAD_FRAME_SAMPLES:
            raise ValueError("Silero VAD frame must contain exactly 512 samples")
        frame = frame16k.astype(np.float32, copy=False)
        # The direct ONNX graph requires a 64-sample left context in addition
        # to its recurrent state. Supplying only 512 samples is accepted by the
        # dynamic shape but produces near-zero probabilities for real speech.
        x = np.concatenate([self._context, frame])[np.newaxis, :]
        feeds = {"input": x, "state": self._state}
        if self._has_sr:
            feeds["sr"] = np.array(TARGET_SAMPLE_RATE, dtype=np.int64)
        out, state = self._session.run(None, feeds)
        self._state = state
        self._context = x[0, -64:].copy()
        return float(np.asarray(out).reshape(-1)[0])


class EnergyVad:
    """Deterministic test double; not used by the production application."""

    def __init__(self, threshold: float = 0.02):
        self.threshold = threshold

    def reset(self) -> None:
        return

    def probability(self, frame16k: np.ndarray) -> float:
        energy = float(np.sqrt(np.mean(np.square(frame16k))) if len(frame16k) else 0.0)
        return 0.9 if energy >= self.threshold else 0.05


class SpeechSegmenter:
    """Stateful 16 kHz segmenter with pre-roll and explicit flush.

    Ownership timestamps are monotonic, non-overlapping voice intervals. Audio
    bytes may contain a small pre-roll before `start_ms`; that capture padding
    is not part of the ownership interval.
    """

    def __init__(
        self,
        *,
        session_id: str,
        vad: VoiceActivityDetector,
        threshold: float = 0.5,
        pre_roll_ms: int = 300,
        end_silence_ms: int = 450,
        min_speech_ms: int = 250,
        preferred_max_ms: int = 6000,
        hard_max_ms: int = 8000,
        initial_sequence: int = 0,
        time_offset_ms: int = 0,
    ):
        self.session_id = session_id
        self.vad = vad
        self.threshold = threshold
        self.pre_roll_samples = int(TARGET_SAMPLE_RATE * pre_roll_ms / 1000)
        self.end_silence_ms = end_silence_ms
        self.min_speech_ms = min_speech_ms
        self.preferred_max_ms = preferred_max_ms
        self.hard_max_ms = hard_max_ms
        self._resampler: soxr.ResampleStream | None = None
        self._input_rate: int | None = None
        self._reservoir = np.zeros(0, dtype=np.float32)
        self._preroll = np.zeros(0, dtype=np.float32)
        self._current: list[np.ndarray] = []
        self._in_speech = False
        self._voice_start_ms = 0
        self._last_voice_end_ms = 0
        self._voiced_ms = 0
        self._peak_probability = 0.0
        self._frames_processed = 0
        self._sequence = initial_sequence
        self._time_offset_ms = time_offset_ms
        self._flushed_final = False

    @property
    def next_output_ms(self) -> int:
        return self._time_offset_ms + self._frames_processed * VAD_FRAME_MS

    def process(self, frame: AudioFrame) -> list[SpeechSegment]:
        if self._flushed_final:
            raise RuntimeError("segmenter cannot be reused after final flush")
        samples = self._resample(frame, final=False)
        return self._process_samples(samples)

    def flush(self, *, final: bool = False) -> list[SpeechSegment]:
        out: list[SpeechSegment] = []
        if final and self._resampler is not None and not self._flushed_final:
            tail = self._resampler.resample_chunk(np.zeros(0, dtype=np.float32), last=True)
            self._flushed_final = True
            out.extend(self._process_samples(tail))
        # Complete partial frames with silence. On pause this is a real capture
        # boundary; on final input it prevents loss of the tail.
        partial = len(self._reservoir) % VAD_FRAME_SAMPLES
        if partial:
            pad = np.zeros(VAD_FRAME_SAMPLES - partial, dtype=np.float32)
            out.extend(self._process_samples(pad))
        if self._in_speech:
            # Explicit flush does not require the normal minimum duration: a
            # short "yes/no" at pause or stream end must not disappear solely
            # because the user stopped listening.
            out.extend(self._finish(end_ms=self.next_output_ms, force=True, reason="flush"))
        return out

    def gap(self, gap_ms: int) -> list[SpeechSegment]:
        """Insert a capture discontinuity without compressing the timeline."""
        out: list[SpeechSegment] = []
        partial = len(self._reservoir) % VAD_FRAME_SAMPLES
        if partial:
            pad = np.zeros(VAD_FRAME_SAMPLES - partial, dtype=np.float32)
            out.extend(self._process_samples(pad))
        if self._in_speech:
            out.extend(self._finish(end_ms=self.next_output_ms, force=True, reason="capture_gap"))
        self._time_offset_ms += max(0, int(gap_ms))
        self._preroll = np.zeros(0, dtype=np.float32)
        self.vad.reset()
        return out

    def _resample(self, frame: AudioFrame, *, final: bool) -> np.ndarray:
        samples = np.asarray(frame.samples, dtype=np.float32)
        if frame.sample_rate == TARGET_SAMPLE_RATE:
            return samples.copy()
        if self._resampler is None or self._input_rate != frame.sample_rate:
            if self._input_rate is not None and self._input_rate != frame.sample_rate:
                raise ValueError("input sample rate changed without a new capture stream")
            self._input_rate = frame.sample_rate
            self._resampler = soxr.ResampleStream(
                frame.sample_rate,
                TARGET_SAMPLE_RATE,
                1,
                dtype="float32",
                quality="VHQ",
            )
        return self._resampler.resample_chunk(samples, last=final)

    def _process_samples(self, samples: np.ndarray) -> list[SpeechSegment]:
        if len(samples):
            self._reservoir = np.concatenate([self._reservoir, samples])
        out: list[SpeechSegment] = []
        while len(self._reservoir) >= VAD_FRAME_SAMPLES:
            frame = self._reservoir[:VAD_FRAME_SAMPLES]
            self._reservoir = self._reservoir[VAD_FRAME_SAMPLES:]
            out.extend(self._process_vad_frame(frame))
        return out

    def _remember_preroll(self, frame: np.ndarray) -> None:
        self._preroll = np.concatenate([self._preroll, frame])[-self.pre_roll_samples :].copy()

    def _process_vad_frame(self, frame: np.ndarray) -> list[SpeechSegment]:
        frame_start_ms = self._time_offset_ms + self._frames_processed * VAD_FRAME_MS
        frame_end_ms = frame_start_ms + VAD_FRAME_MS
        self._frames_processed += 1
        probability = self.vad.probability(frame)
        voiced = probability >= self.threshold
        if not self._in_speech:
            if not voiced:
                self._remember_preroll(frame)
                return []
            self._in_speech = True
            self._voice_start_ms = frame_start_ms
            self._last_voice_end_ms = frame_end_ms
            self._voiced_ms = VAD_FRAME_MS
            self._peak_probability = probability
            self._current = (
                [self._preroll.copy(), frame.copy()] if len(self._preroll) else [frame.copy()]
            )
            self._preroll = np.zeros(0, dtype=np.float32)
            return []

        self._current.append(frame.copy())
        if voiced:
            self._last_voice_end_ms = frame_end_ms
            self._voiced_ms += VAD_FRAME_MS
            self._peak_probability = max(self._peak_probability, probability)
        silence_ms = frame_end_ms - self._last_voice_end_ms
        duration_ms = frame_end_ms - self._voice_start_ms
        if duration_ms >= self.hard_max_ms:
            return self._finish(end_ms=frame_end_ms, force=False, reason="hard_cap")
        if (
            duration_ms >= self.preferred_max_ms
            and silence_ms >= VAD_FRAME_MS
            and probability < self.threshold
        ):
            return self._finish(end_ms=frame_end_ms, force=False, reason="preferred_max")
        if silence_ms >= self.end_silence_ms:
            return self._finish(end_ms=frame_end_ms, force=False, reason="end_silence")
        return []

    def _finish(self, *, end_ms: int, force: bool, reason: str) -> list[SpeechSegment]:
        del reason  # lifecycle detail is intentionally not persisted in the segment contract
        if not self._in_speech:
            return []
        start_ms = self._voice_start_ms
        voiced_ms = self._voiced_ms
        confident_short = voiced_ms >= 96 and self._peak_probability >= 0.8
        keep = force or voiced_ms >= self.min_speech_ms or confident_short
        pcm = np.concatenate(self._current) if self._current else np.zeros(0, dtype=np.float32)
        self._current = []
        self._in_speech = False
        self._voiced_ms = 0
        self._peak_probability = 0.0
        self.vad.reset()
        if not keep or end_ms <= start_ms or len(pcm) == 0:
            return []
        segment = SpeechSegment(
            session_id=self.session_id,
            sequence=self._sequence,
            start_ms=start_ms,
            end_ms=max(end_ms, start_ms + 1),
            speech_end_ms=self._last_voice_end_ms,
            pcm16le=float32_to_pcm16le(pcm),
        )
        self._sequence += 1
        return [segment]
