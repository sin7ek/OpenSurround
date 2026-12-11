# Acoustic Lab: stereo and subwoofer

Development branch. The existing AcousticLab ALSA capture and dashboard remain unchanged.

## Current implementation

tools/acoustic_stereo.py provides offline 48 kHz sweep generation, regularized
relative magnitude estimation, additive microphone calibration and cut-only
peaking EQ prediction. Synthetic regression tests are included. No live playback,
hardware control, absolute SPL, synchronized phase or delay claims are made.

## Next integration

Reuse AcousticLab's native UMIK-1 capture, profile storage and exclusive capture
guard. Add explicit sweep sessions retaining only opt-in derived measurements.
Verify reference signal routing through the actual playback device, check
clipping and signal-to-noise, clock mismatch and sweep completeness. Preserve
common acoustic timing reference for separate L/R/sub measurements; never
independently align responses used for coherent summation.

## Device-aware optimization

Define signal graph and capability profiles separately from control adapters.
Initial targets: WiiM Ultra (GEQ/PEQ and bass management), SVS SB-1000 Pro
(PEQ, LPF, phase, polarity, level and room gain), Audiolab 9000A (DAC filters
only on digital input). Verify actual firmware capabilities and parameter
quantization before enabling device-specific optimization. Home Assistant is
an optional adapter, not an assumed capability. Manual settings are supported.

Use measured complex responses for crossover optimization only after timing
validation; optimize across multiple microphone positions. Preserve headroom,
penalize unnecessary filters and avoid correcting deep nulls with boost.
Store baseline, proposed changes, predicted response and measured validation.
No automatic device writes until snapshot and rollback are implemented.

## Acceptance

Compare synthetic transfer estimates with known filters and then compare real
measurements against REW. Validate sweep repeatability, acoustic reference
timing, calibration sign and sample-clock mismatch on the reference NUC.
Compare uncorrected, RoomFit, EQ-only and full-system profiles at matched levels.
