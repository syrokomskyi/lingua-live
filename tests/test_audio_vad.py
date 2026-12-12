from __future__ import annotations

import numpy as np

from lingualive.audio import float32_to_pcm16le, mix_interleaved_to_mono, pcm16le_bytes_to_float32
from lingualive.contracts import AudioFrame
from lingualive.vad import VAD_FRAME_SAMPLES, EnergyVad, SpeechSegmenter


def frame(samples, rate=16000):
    return AudioFrame(
        samples=np.asarray(samples, dtype=np.float32), sample_rate=rate, monotonic_ms=0
    )


def test_pcm16_roundtrip_and_mixdown():
    original = np.array([-1.0, -0.5, 0.0, 0.5, 1.0], dtype=np.float32)
    restored = pcm16le_bytes_to_float32(float32_to_pcm16le(original))
    assert restored.shape == original.shape
    assert np.max(np.abs(restored - original)) < 0.0001

    stereo = np.array([1.0, -1.0, 0.5, 0.5, 0.25, -0.25], dtype=np.float32)
    mono = mix_interleaved_to_mono(stereo, 2)
    assert np.allclose(mono, [0.0, 0.5, 0.0])


def test_segmenter_emits_after_end_silence_and_preserves_bytes():
    segmenter = SpeechSegmenter(session_id="s", vad=EnergyVad(), end_silence_ms=450)
    rng = np.random.default_rng(1)
    voiced = (rng.normal(0, 0.2, VAD_FRAME_SAMPLES)).astype(np.float32)
    silence = np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)
    emitted = []
    for _ in range(10):
        emitted.extend(segmenter.process(frame(voiced)))
    assert emitted == []
    for _ in range(15):
        emitted.extend(segmenter.process(frame(silence)))
    assert len(emitted) == 1
    segment = emitted[0]
    assert segment.sequence == 0
    assert segment.start_ms == 0
    assert segment.end_ms == (10 + 15) * 32
    assert len(segment.pcm16le) >= 10 * VAD_FRAME_SAMPLES * 2


def test_flush_keeps_short_reply_at_capture_boundary():
    segmenter = SpeechSegmenter(session_id="s", vad=EnergyVad())
    voiced = np.full(VAD_FRAME_SAMPLES, 0.2, dtype=np.float32)
    for _ in range(3):  # 96 ms short reply
        assert segmenter.process(frame(voiced)) == []
    emitted = segmenter.flush(final=False)
    assert len(emitted) == 1
    assert emitted[0].end_ms - emitted[0].start_ms >= 96


def test_segmenter_statefully_resamples_48k_input():
    segmenter = SpeechSegmenter(session_id="s", vad=EnergyVad())
    t = np.arange(480) / 48000.0
    tone48 = (0.2 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
    # 30 x 10 ms chunks at 48 kHz become 160 output samples each at 16 kHz.
    for _ in range(30):
        segmenter.process(frame(tone48, rate=48000))
    emitted = segmenter.flush(final=True)
    assert emitted
    assert emitted[0].end_ms > 250


def test_frame_must_be_512_for_energy_vad_contract():
    vad = EnergyVad()
    assert vad.probability(np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)) < 0.5


def test_preroll_retains_configured_samples_before_voice():
    voiced = np.full(VAD_FRAME_SAMPLES, 0.2, dtype=np.float32)
    silence = np.zeros(VAD_FRAME_SAMPLES, dtype=np.float32)

    def run(silence_prefix: int) -> int:
        segmenter = SpeechSegmenter(session_id="s", vad=EnergyVad())
        for _ in range(silence_prefix):
            segmenter.process(frame(silence))
        for _ in range(10):
            segmenter.process(frame(voiced))
        emitted = []
        for _ in range(15):
            emitted.extend(segmenter.process(frame(silence)))
        return len(emitted[0].pcm16le)

    without_context = run(0)
    with_context = run(20)
    # 300 ms at 16 kHz is 4800 samples = 9600 PCM16 bytes.
    assert with_context - without_context == 9600
