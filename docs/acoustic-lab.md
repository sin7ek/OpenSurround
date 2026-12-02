# Acoustic Lab 0.1

Reference capture device: miniDSP UMIK-1 USB 2752:0007, native ALSA S24_3LE,
48000 Hz, two interleaved hardware channels. Detection currently supports this
USB identifier only. Other device profiles are future work.

## Setup

Install alsa-utils if arecord is missing. Run the existing dashboard service
using the OpenSurround virtual environment (NumPy is an existing dependency).
Connect exactly one supported microphone. Restart the dashboard after pulling
the branch. No engine restart is needed for this module.

In Acoustic Lab, import the regular calibration file with orientation 0 and
the 90-degree file with orientation 90. The two serial numbers must agree.
Profiles are private local JSON files under
~/.local/share/opensurround/acoustic, not repository files. A profile serial
is not yet checked against the physical USB device serial.

Start a 10-second capture with playback stopped. Observe both hardware
channels independently, then repeat while making a quiet sound near the
microphone. Verify that levels respond and the recording completes with
480000 frames. Choose the active channel based on observation.

Capture is limited to 1–30 seconds and native PCM is discarded after analysis.
The dashboard polls levels every three seconds, not at audio rate.
Reported RMS and peak are dBFS, not calibrated dB SPL; background noise is
unweighted full-band digital RMS. Calibration curves are displayed but not
yet applied. Sensitivity conversion and hardware gain must be verified before
absolute SPL can be reported.

## Next measurement phase

Dedicated band-limited coded test signals, continuous shared capture,
correlation confidence and repeated relative timing measurements.
Separate acoustic propagation from transport delay; do not treat microphone
sample indices as absolute server-clock timestamps. Validate subwoofer
timing separately because its bandpass changes the impulse shape.
Per-speaker delay rather than endpoint-pair delay is required before
automatic correction can be applied.
