# Channel Calibration (experimental)

This standalone OpenAcoustic Lab module uses the existing UMIK-1 capture,
DLNA test-WAV playback, level check, and local measurement library. It does
not depend on OpenSurround Android nodes, change device volume or install DSP.

## Operator workflow

1. Keep the approved full-range R700 stereo/sub configuration unchanged.
   For isolated speaker sweeps, physically mute the subwoofer; the R700
   outputs must remain full-range. Ungroup all DLNA renderers. Position
   the UMIK-1 at the main listening position; import the appropriate
   calibration in Settings and select the active microphone channel.
2. Open **Channel Calibration**. Enter a unique session name and position.
   Select **Before**, scan DLNA on the LAN interface, and map FL/FR/C/SL/SR
   to discovered renderers and outputs. A renderer may drive independent
   left and right speakers; mono sends identical stereo samples and is
   valid only if exactly one physical speaker plays. Check actual wiring.
   The browser remembers mapped endpoints, not automatic audio routing.
3. Enter current gain and EQ/RoomFit settings for each speaker. Confirm
   safe volume and isolation. Start quietly; the pink-noise selector
   defaults to -12 dBFS and allows up to -6 dBFS. These are digital peaks,
   not an SPL target. The sweep remains capped at -12 dBFS; a valid
   same-channel, same-settings level check is required for every sweep.
   Do not raise a too-quiet channel simply to match other level-check
   readings; first reduce the noise floor or select a suitable common
   test peak. Repeat the full series if the common peak changes.
4. For each of five channels, run Pink noise then Measure sweep. The
   response is saved as a new ordinary library record with a capture
   snapshot: observed renderer identity/name/IP/model, channel/output,
   stated session/stage/position/gain/EQ/notes, microphone orientation
   and calibration fingerprint, digital signal and level-check statistics.
   Reported amplifier settings are not read from the hardware. Existing
   measurements are not migrated or rewritten. Descriptive library
   edits cannot change the channel capture snapshot.
5. Select all five Before measurements and Analyze levels and response.
   Each level is the arithmetic mean of the relative transfer dB on
   101 logarithmically spaced samples between 500 and 2000 Hz. The
   fixed reference is the mean of the original FL and FR levels.
   Trim = reference minus measured level (positive raises a channel).
   This is a relative, not absolute SPL, calibration; preserve headroom.
6. Suggest individual PEQ. The target shape is the average of both
   original front responses normalized to their midband level. Defaults
   100–4000 Hz, up to three cut-only peaking filters per channel,
   individual cuts up to 4 dB, bounded cumulative attenuation within
   the fit band. Existing EQ is part of the measured baseline: proposals
   are incremental, not replacement profiles. Verify manually; do not
   boost nulls. Trim after PEQ includes the predicted midband change.
7. Apply chosen trims/PEQ manually with sufficient headroom. Set **After**
   and update current gain/EQ fields. Repeat all five sweeps with the same
   microphone, calibration, position, renderers, outputs and test level.
   Select the original Before series and new After series for verification.
   Results compare to the original front reference, not a renormalized
   post-correction reference. Export report JSON; private measurements
   and renderer addresses stay local.
8. Check repeatability at the same position, then measure additional
   positions separately before applying narrow or large corrections.
   Channel timing, propagation delay, phase and absolute SPL remain
   outside this module; a shared-clock timing method is a future task.

## Installation and validation

Update the existing **acoustic-lab** checkout, not the native transport
checkout. Ensure the running service points to that checkout and uses its
existing virtual environment and data directory. Do not initialize a new
data directory, reset the branch, or replace the measurement library.

```sh
git status --short --branch
git pull --ff-only origin feature/acoustic-lab
# Use the same Python interpreter as the existing OpenAcoustic service:
python -m unittest discover -s tests -p 'test_acoustic_channel*.py' -v
python -m compileall -q tools
# Restart the existing OpenAcoustic Lab service and refresh the browser.
```

The tests use synthetic signals and a mock microphone/renderer on loopback.
They never play audio. If the existing pytest suite is installed, also run
`python -m pytest -q tests/test_acoustic*.py`.

Physical acceptance checklist:
- [ ] Existing stereo/sub measurement and library still work after update.
- [ ] Tab opens, discovers the actual WiiM devices and maintains a mapping.
- [ ] At low volume, verify the correct physical speaker individually for
  FL, FR, C, SL, SR: no adjacent speaker or sub output.
- [ ] All before measurements saved at the same test level and position.
- [ ] Repeat isolated FL and compare relative 500–2000 Hz level.
- [ ] Analyze trims and export report; cross-check against the raw curves.
- [ ] Apply modest manual correction and remeasure all five; compare against
  the original front reference; save raw and after reports.
- [ ] Confirm stop/cancel and rejected stale level checks.
- [ ] Record exact source SHA, service version, renderer mapping,
  calibration and pass/fail evidence locally.

Do not describe synthetic tests as physical DLNA/UMIK-1 validation.
