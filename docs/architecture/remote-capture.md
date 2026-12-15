# Remote Capture Node — proposal, not implemented
Goal: battery powered portable UMIK-1, local or remote source selectable in OpenAcoustic Lab. Reuse OpenSurround node identity/capability concepts without requiring realtime RTP for measurement.
 
Linux first: Pi 3B or Zero 2 W + known-good USB cable and power bank. Record actual ALSA hardware format (current reference 48000 Hz S24_3LE two channels). No implicit resampling, gain adjustment, noise suppression or compression. Preserve raw PCM/WAV during transfer; server applies calibration once. 20 s stereo = 5.76 MB.
 
Protocol: authenticated/pairable LAN node; advertise capture capabilities and format; create bounded session ID; arm capture and ACK actual recording before playback; include pre/post roll; upload bytes with size/hash, sample count, actual format, capture timestamps, device identity and errors; validate completeness, reject truncation, timeout/cancel and clean temporary data. No unauthenticated arbitrary recording; visible recording indicator and explicit authorization. Retain raw data only by opt-in. No secrets in exports.
 
Server uses same local/remote analysis path. Test local vs remote at unchanged position, orientation, gain, routing, sweep and calibration. Compare repeated raw response, SNR, correlation, clipping and dropped frames. Network arrival time is not acoustic time; independent source/capture clocks require separate drift validation. Absolute latency needs shared timing reference.
 
Android next: verify USB host power, actual device routing and bit depth, unprocessed capture, no AGC/NS/AEC, permissions/lifecycle; do not assume AudioRecord is bit-exact. Guided multi-position screen with countdown and accurate position metadata. ESP32-S3 only after UMIK-specific format compatibility demonstrated.
