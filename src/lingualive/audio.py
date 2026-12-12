"""Audio input and sample conversion.

The production input is WASAPI render-endpoint loopback, never a microphone.
A paced WAV source exists for calibration, tests, and the console vertical slice.
"""

from __future__ import annotations

import time
import wave
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import numpy as np

from .contracts import AudioFrame

TARGET_SAMPLE_RATE = 16_000


class AudioSource(Protocol):
    def frames(self) -> Iterator[AudioFrame]: ...

    def close(self) -> None: ...


def pcm16le_bytes_to_float32(data: bytes) -> np.ndarray:
    if len(data) % 2:
        raise ValueError("PCM16LE byte length must be even")
    return (np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0).copy()


def float32_to_pcm16le(samples: np.ndarray) -> bytes:
    clipped = np.clip(samples.astype(np.float32, copy=False), -1.0, 1.0)
    return (clipped * 32767.0).astype("<i2").tobytes()


def mix_interleaved_to_mono(samples: np.ndarray, channels: int) -> np.ndarray:
    if channels <= 0:
        raise ValueError("channels must be positive")
    if channels == 1:
        return samples.astype(np.float32, copy=False)
    usable = samples.size - (samples.size % channels)
    if usable == 0:
        return np.zeros(0, dtype=np.float32)
    return samples[:usable].reshape(-1, channels).mean(axis=1, dtype=np.float32)


@dataclass(slots=True)
class WavPcmSource:
    """Read a PCM16 mono/stereo WAV as paced or immediate frames."""

    path: Path
    chunk_ms: int = 32
    paced: bool = True
    loop: bool = False

    def frames(self) -> Iterator[AudioFrame]:
        with wave.open(str(self.path), "rb") as wav:
            channels = wav.getnchannels()
            rate = wav.getframerate()
            sample_width = wav.getsampwidth()
            if sample_width != 2:
                raise ValueError("fixture WAV must be PCM16")
            chunk_frames = max(1, int(rate * self.chunk_ms / 1000))
            monotonic_ms = 0
            stream_started = time.monotonic()
            while True:
                raw = wav.readframes(chunk_frames)
                if not raw:
                    if not self.loop:
                        break
                    wav.rewind()
                    continue
                samples = pcm16le_bytes_to_float32(raw)
                mono = mix_interleaved_to_mono(samples, channels)
                duration_ms = round(len(mono) * 1000 / rate)
                yield AudioFrame(samples=mono, sample_rate=rate, monotonic_ms=monotonic_ms)
                monotonic_ms += duration_ms
                if self.paced:
                    due = stream_started + monotonic_ms / 1000.0
                    while True:
                        remaining = due - time.monotonic()
                        if remaining <= 0:
                            break
                        if remaining > 0.003:
                            time.sleep(remaining - 0.002)
                        else:
                            time.sleep(0)

    def close(self) -> None:
        return


class WasapiLoopbackSource:
    """WASAPI render endpoint loopback source.

    This class is intentionally small around PyAudioWPatch. Device loss or read
    failure marks a discontinuity/gap through the returned exception path in the
    pipeline; it never falls back to a microphone.
    """

    def __init__(self, device_index: int | None = None, chunk_ms: int = 64):
        self.device_index = device_index
        self.chunk_ms = chunk_ms
        self._closed = False
        self._pa = None
        self._stream = None

    @staticmethod
    def list_loopback_devices() -> list[dict[str, object]]:
        import pyaudiowpatch as pyaudio

        with pyaudio.PyAudio() as pa:
            return list(pa.get_loopback_device_info_generator())

    def _open(self) -> tuple[int, int, int]:
        import pyaudiowpatch as pyaudio

        self._pa = pyaudio.PyAudio()
        pa = self._pa
        if self.device_index is not None:
            info = pa.get_device_info_by_index(self.device_index)
            if not info.get("isLoopbackDevice"):
                raise ValueError("selected device is not a WASAPI loopback render endpoint")
        else:
            try:
                info = pa.get_default_wasapi_loopback()
            except AttributeError:
                devices = list(pa.get_loopback_device_info_generator())
                if not devices:
                    raise RuntimeError("no WASAPI loopback render endpoint found") from None
                info = devices[0]
        channels = max(1, int(info.get("maxInputChannels") or 1))
        rate = int(info.get("defaultSampleRate") or TARGET_SAMPLE_RATE)
        frames_per_buffer = max(1, int(rate * self.chunk_ms / 1000))
        self._stream = pa.open(
            format=pyaudio.paInt16,
            channels=channels,
            rate=rate,
            frames_per_buffer=frames_per_buffer,
            input=True,
            input_device_index=int(info["index"]),
        )
        return rate, channels, frames_per_buffer

    def frames(self) -> Iterator[AudioFrame]:
        # PortAudio stream operations are confined to this thread. Closing a
        # stream from another thread while it is blocked inside read() is
        # undefined behavior in PortAudio and kills the process instantly and
        # silently on Windows (reproduced empirically). Instead of a deep
        # blocking read, poll get_read_available so the loop notices the close
        # flag within milliseconds, and let the generator's finally — running
        # in this same thread — perform the actual stream close.
        rate, channels, frames_per_buffer = self._open()
        monotonic_ms = 0
        discontinuity = False
        try:
            while not self._closed:
                if self._stream.get_read_available() < frames_per_buffer:
                    time.sleep(0.01)
                    continue
                try:
                    raw = self._stream.read(frames_per_buffer, exception_on_overflow=False)
                except OSError:
                    discontinuity = True
                    raise
                samples = pcm16le_bytes_to_float32(raw)
                mono = mix_interleaved_to_mono(samples, channels)
                duration_ms = round(len(mono) * 1000 / rate)
                yield AudioFrame(
                    samples=mono,
                    sample_rate=rate,
                    monotonic_ms=monotonic_ms,
                    discontinuity=discontinuity,
                )
                discontinuity = False
                monotonic_ms += duration_ms
        finally:
            try:
                if self._stream is not None:
                    self._stream.close()
            finally:
                if self._pa is not None:
                    self._pa.terminate()

    def close(self) -> None:
        # Only ever sets the flag: the owning capture thread performs every
        # PortAudio operation itself (see frames()), typically within one
        # 10 ms poll cycle. Cross-thread stream teardown crashes the process.
        self._closed = True
