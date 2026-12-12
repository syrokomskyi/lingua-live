# G13 latency scope — decision-support draft

Status: **draft for owner decision — not a specification change**. The v1.1 scope
remains frozen; this document only organizes the evidence and options for the
latency gate G13 (p50 end-to-end ≤ 2 s on the reference hardware profile).

## Measured facts (see acceptance-evidence.md for full data)

Reference machine: i7-1165G7-class mobile CPU, faster-whisper int8, 4 threads.

- Whisper-family encoders always process a fixed 30 s mel window. Inference cost
  is therefore **constant per segment regardless of speech duration**:
  ~2.3–3.1 s per segment on the reference CPU (quiet machine), measured across
  1–16 s inputs with a flat curve.
- Non-ASR floor (endpointing tail + segmentation + pipeline overhead) is ~1.0 s,
  of which endpointing trailing silence dominates.
- Budget arithmetic for p50 ≤ 2 s: ASR may cost at most ~1.0 s — a 2.3–3x
  speedup of the fixed cost is required.
- Threads do not scale it (4→8 threads: +9%). CPU upgrades help only through
  per-core performance on a constant; even a ~2x per-core CPU lands at ~1.2–1.5 s
  ASR — still over budget before endpointing.
- Observed end-to-end mean latency in the 10-minute benchmark: ~3.3 s.

Conclusion already recorded in evidence: within the frozen model scope, G13 is
unreachable on any near-term CPU by hardware alone. The decision is a scope
decision.

## Options

### Option A — accept degraded performance (status quo)

Document reality honestly (already done in README): archive-capable, not
real-time on mobile CPUs; real-time-ish on fast desktops. Cost: nothing.
Benefit: no scope risk. The product remains useful for archive/delayed-caption
workflows but does not meet its own latency gate.

### Option B — distilled whisper models (small scope delta)

distil-whisper (e.g. `distil-large-v3`) keeps the whisper architecture — same
30 s window — but with a 2-layer decoder instead of 32, cutting total inference
roughly in half in published benchmarks. faster-whisper loads it as a drop-in.

- Expected effect here: fixed cost perhaps ~1.2–1.8 s on the reference CPU —
  closer, but likely still short of the ~1.0 s budget once the non-ASR floor is
  added. Would need measurement, not assumption.
- **Critical constraint**: the small/medium distil variants are English-only;
  `distil-large-v3` is the multilingual option and its quality on de/ru at int8
  on CPU is unverified. This product's core audience is explicitly multilingual.
- Risk: quality regression on exactly the languages that matter most.

Cost: days. Uncertainty: high on both latency and quality — must be resolved by
a spike before any spec change.

### Option C — streaming/chunked ASR architecture (large scope delta)

Architectures without a fixed 30 s window: streaming zipformer/NeMo transducers
via sherpa-onnx, or whisper in streaming mode (SimulWhisper/whisper-streaming
with local agreement). Cost scales with audio actually processed; sub-second
latency is the design point of these systems.

- Effect: the fixed-cost problem disappears structurally; p50 ≤ 2 s becomes
  realistic even on mobile CPUs.
- Cost: recognition layer redesign — new model artifacts, new latency/VAD
  interaction tuning, new quality validation for de/en/ru, new calibration.
  This is a version-level change (v1.2+), not a patch.
- Risk: integration complexity; on-device streaming quality for ru/de needs
  validation; smaller ecosystem than whisper.

### Option D — hardware target change

Raise the reference hardware profile (e.g. recent desktop CPU). Even then the
arithmetic above lands near but not comfortably under 2 s — and it abandons the
mobile-laptop audience. Not recommended as the primary lever; can complement B.

### Option E — endpointing tuning alone

Trimming trailing silence (~250 ms available) lowers the non-ASR floor toward
~0.6 s but cannot touch the 2.3 s+ fixed ASR cost. Dead end as a primary
strategy; useful as a complement to B/C.

## Spike results (measured 2026-12-12, idle reference machine)

Full data: `benchmarks/spike-whisper-family-latency.json`, reproducible via
`scripts/spike_distil_whisper.py`. Fixed per-segment cost in seconds by
nominal slice length (the flatness itself re-confirms fixed-cost dominance):

| candidate | 2 s slice | 8 s slice | 16 s slice | de quality | ru quality | verdict |
|---|---|---|---|---|---|---|
| base (frozen) | 1.49 | 1.88 | 2.08 | correct | correct | status quo |
| distil-large-v3 | 22.08 | 21.59 | 25.17 | translated to English (!) | hallucination collapse | **dead** |
| tiny | 0.91 | 0.94 | 1.16 | correct | correct | marginal candidate |

Decisive findings:

1. **Option B as originally written (distil-whisper) is dead.** distil-large-v3
   is 10–13x *slower* than base on CPU, not 2x faster — its published speedups
   are relative to large-v3, whose 32-layer encoder is dozens of times heavier
   than base's, and the encoder is exactly what the fixed 30 s window pays for.
   distil-large-v3 is a GPU-class model. It also showed multilingual
   reliability failure: German input produced an English *translation*, and
   Russian collapsed into hallucination. The English-only distil-small/medium
   variants were never admissible for this product's multilingual audience.
2. **tiny is the only whisper-family candidate that fits the latency budget —
   and only barely.** ~0.9–1.2 s fixed cost versus the ~1.0 s ASR budget means
   end-to-end p50 lands at ~1.9–2.2 s: borderline at best, before jitter. On
   the three short clean TTS fixtures tiny matched base on de/ru but was
   noticeably worse on en. tiny's known weakness is hallucination on noisy or
   long real speech — exactly what these fixtures do not test. Whether tiny
   can meet the spec's quality gates is an open measurement question, not a
   judgment call.
3. The streaming-architecture option (C) is unaffected and remains the only
   path that satisfies the latency target with margin rather than by a
   borderline margin.

## Recommended path

1. ~~distil spike~~ — **done, see above: dead on both latency and multilingual
   quality.**
2. ~~tiny quality validation~~ — **done, see part-2 results below: dead.**
3. The choice is now binary: Option A (accept degraded, close G13 as not-met
   with documented rationale — note the spec itself anticipates exactly this
   terminal state: "if fails, mark DEGRADED archive-capable, not real-time
   accepted") or scoping streaming ASR (Option C) into v1.2, the only path
   that meets the target with margin.

## Spike results, part 2 — tiny quality screening (2026-12-12)

Full data: `benchmarks/spike-tiny-quality.json`, reproducible via
`scripts/spike_tiny_quality.py`. Screening method: WER/CER against cyclic TTS
ground truth on 1-minute de/en/ru dialogues, clean and at 20/10 dB added white
noise, plus speech-free hallucination probes. Method limitations: TTS is
cleaner than real speech, white noise is not room noise, samples are small and
variance is high (individual cells sometimes improve with noise, which is
measurement noise, not physics). The verdict does not rest on any single cell.

Decisive findings:

1. **Hallucination on silence — the spec's explicitly named review criterion —
   fails structurally.** On 10 s of pure silence tiny fabricated **149 words**
   of Welsh-sounding garbage (`Mae'n i'n i'n i'n ...`); base fabricated
   nothing on any probe. In live captioning, pauses and silence dominate many
   real sessions; tiny would fill the caption stream with invented text.
2. **WER degradation is uniform, not marginal.** Clean-condition WER, tiny vs
   base: de 0.429 vs 0.155, en 0.149 vs 0.035, ru 0.435 vs 0.275 — 2-4x worse
   in every language. The relative pattern is consistent across noise
   conditions even where absolute values are noisy.
3. **Even the latency case was only borderline** (~0.9-1.2 s fixed cost versus
   a ~1.0 s budget, end-to-end p50 ~1.9-2.2 s best case with zero margin).

Conclusion: **the whisper family is exhausted for G13 on CPU** — distil is
GPU-class and multilingual-unreliable, tiny fails quality structurally while
barely brushing latency. The owner's decision reduces to Option A versus
Option C, with Option A explicitly anticipated by the frozen specification
itself as a legitimate documented outcome.

No option is implemented or implied by this draft. The decision and any spec
amendment belong to the owner.
