# Development roadmap
2026-12-15 — ordered by dependencies; version numbers for future features are provisional.

1. **Native Android acceptance:** pin artifact and matching server revision, install on one spare phone, Native Lab transport only first, export JSON, then low-level audible output, then two physical nodes; verify recovery, drift and routing. Gate: recorded evidence, not just CI.
2. **OpenAcoustic v0.7 Validation:** repeatability, reference comparison, measured vs predicted PEQ, profile overlays; tests using saved JSON; investigate clock drift/high-frequency rolloff; establish local reference capture. Gate: reproducible metrics and A/B/A.
3. **Acoustic synchronization:** same microphone clock, identifiable test signals, distance correction, offset/drift and dropout logs. Establish timing reference before absolute latency/phase claims.
4. **Remote Capture Linux PoC:** Pi 3B/Zero 2 W, ALSA raw capture, authenticated session, ready ACK, lossless upload/checksum, explicit format and timeout. Compare local vs remote with identical position and settings. See docs/architecture/remote-capture.md.
5. **Android Capture:** USB host capability and actual 48k/24-bit data validation, no AGC/noise suppression/resampling; battery-powered stativ node, guided spatial labels/countdown. ESP32 optional after USB compatibility proven.
6. **Physical 5.1.2:** FL/FR, C/LFE, RL/RR, HL/HR; safe channel tests, acoustic timing, long-run stability. Do not equate transport with decoder or bass management.
7. **Device control and preference:** WiiM/SVS/HA read-only discovery first, opt-in safe writes and rollback, blind A/B, personal target, independent fronts/sub optimization.
8. **Media sources and advanced acoustics:** Plex/Jellyfin, HDMI/eARC feasibility, decoding, lip sync, impulse/decay after timing validation.
9. **Distribution:** signed Android releases, Docker, HA app, hardware compatibility, security and setup docs.
 
OpenAcoustic remains standalone. Shared node capabilities and protocol boundaries, not forced coupling. Update PROJECT_STATUS.md after each gate.
