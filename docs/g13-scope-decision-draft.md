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

## Recommended path

1. **Cheap spike first (hours, not days)**: measure `distil-large-v3` int8 on
   the reference hardware with the existing benchmark harness — fixed cost per
   segment and RTF for de/en/ru fixtures, plus a quality check on the same
   fixtures. The harness and fixtures already exist; the spike does not touch
   the frozen product.
2. If distil lands ASR ≤ ~1.2 s with acceptable quality → Option B becomes a
   credible minimal spec amendment (model list change only).
3. If not → the honest choice is between Option A (accept degraded, close G13
   as not-met with documented rationale) and scoping Option C into v1.2.

No option is implemented or implied by this draft. The decision and any spec
amendment belong to the owner.
