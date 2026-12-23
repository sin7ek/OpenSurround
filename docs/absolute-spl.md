# Absolute SPL and Cinema Reference — experimental foundation

This feature branch adds an offline numerical core only. It is not yet
connected to the existing capture worker, web UI, DLNA or measurement
library. It never changes hardware volume, plays sounds or claims a
certified level meter. The existing relative calibration remains unchanged.

## Core

- Explicit SPL anchor: measured calibration pressure and raw normalized
  PCM RMS. A factory-derived candidate requires an explicit sensitivity
  convention, calibration-to-capture digital gain difference and anchor
  level. Do not silently assume a particular UMIK generation, 24 dB gain
  difference, or 94 dB anchor when the convention is unknown.
- Existing additive microphone correction points; single-channel 48 kHz
  PCM; finite-block A/C/Z-weighted equivalent levels using Parseval
  energy. Band limited to the intersection of 20 Hz–20 kHz and available
  calibration coverage, reported explicitly. No IEC meter certification,
  Fast/Slow time weighting, true peak, dose, or realtime processing yet.
- Separate deterministic, eight-second 500–2000 Hz RMS-normalized pink
  reference WAV with explicit isolation and actual PCM RMS/peak stats;
  -40/-35/-30 dBFS only, with -12 dBFS digital peak cap. The existing
  peak-normalized quality-check generator is unchanged.
- Main-channel cinema offset computed from measured C-weighted SPL
  normalized to the conventional 75 dBC at -30 dBFS reference. Not an LFE
  calibration, movie loudness estimate, or target to reach by increasing
  volume. A mono route must drive only one physical speaker.

## Software check

On this branch, using the existing Python environment with NumPy:

```sh
python -m unittest discover -s tests -p test_acoustic_spl.py -v
python -m compileall -q tools tests
```

All tests are synthetic and make no audio or hardware connections.

## Next implementation gates

1. Bind calibration to observed ALSA device identity, capture format and
   gain provenance; compare with REW or a known calibrator at unchanged
   gain and orientation. Explicitly label the result unverified until
   validation; invalidate on mismatches and never rewrite old exports.
2. Integrate finite capture and the isolated reference WAV into the
   existing microphone lease, manual safety confirmation, authenticated
   DLNA path and stop/cancel lifecycle. Start at -40 dBFS; reject clipped
   or low-reliability measurements; never automatically increase device
   volume. Record actual signal RMS, calibration identity and capture gain.
3. Add live streaming A/C/Z weighting, energy-based LAeq and defined
   Fast/Slow maxima, clipping/dropout detection, and bounded time history.
   Validate streaming against offline signals and REW. Do not equate
   digital peak with acoustic peak or LAeq with hearing safety.
4. UI and export: absolute vs relative status, explicit calibration source,
   per-channel offsets, neutral and dialogue profiles, local logs (no
   raw microphone recording retained). Preserve independently calibrated
   stereo/sub profiles; validate the LFE routing and gain separately.
5. Physical acceptance: same microphone and gain, reference comparison
   at several safe levels, A/B/A repeatability, no change to stereo/5.1
   settings, and safe stop/recovery. No physical acceptance yet.

Reference conventions: THX FAQ (internal 75 dB test tones),
https://www.thx.com/faq/ ; REW microphone calibration help,
https://www.roomeqwizard.com/help/help_en-GB/html/calfiles.html .

## Passive capture preview

The existing microphone page now has an experimental SPL section. Import the
matching orientation profile, select the actual hardware capture channel,
choose 1–30 seconds, and enter an independently established PCM RMS-to-SPL
offset plus its provenance (including capture gain). No offset is prefilled.
A passive capture uses the same exclusive microphone lease and ALSA format as
existing measurement captures. No playback is triggered and no renderer
settings or volume are changed. The in-memory result contains finite-block
LAeq, LCeq and LZeq, selected channel, calibration fingerprint, band, duration,
capture format and operator-reported offset provenance. Invalid or clipped
captures fail; the result is not a certified sound level or hearing safety
assessment. The live dBFS monitor and relative measurement library are
unchanged. No persistent SPL export, live SPL or reference playback yet.
