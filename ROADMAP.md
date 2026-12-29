# Development roadmap
2026-12-23 — ordered by dependencies; version numbers for future features are provisional.

Native Android acceptance remains the first transport gate. Standalone acoustic work may progress in parallel on a separate feature branch, without merging or changing the native acceptance criteria.

1. **Native Android acceptance:** pin artifact and matching server revision, install on one spare phone, Native Lab transport only first, export JSON, then low-level audible output, then two physical nodes; verify recovery, drift and routing. Gate: recorded evidence, not just CI.
2. **OpenAcoustic v0.7 Validation:** repeatability, reference comparison, measured vs predicted PEQ, profile overlays; tests using saved JSON; investigate clock drift/high-frequency rolloff; establish local reference capture. Gate: reproducible metrics and A/B/A.
   - **Immediate acoustic milestone: Absolute SPL & Cinema Reference.** Begin with explicit calibration provenance, verified gain/format, RMS-normalized band-limited reference noise, A/C/Z equivalent levels and measured reference offsets. Validate against REW or a known calibrator at safe levels. Add live LAeq, defined maxima, clipping/dropout and bounded history; no automatic volume increases. Preserve relative calibration. Development branch: `feature/acoustic-spl-reference` (offline numerical core first).
   - **Reliability and channel validation:** ambient noise floor and transient detection, reject compromised captures, repeatability score, A/B/A and per-channel multi-position validation. Retain the established stereo/sub profile, support locking reference channels, optional dialogue preference and measured versus predicted PEQ. Do not equate SNR or simulation with calibration accuracy.
3. **Acoustic synchronization:** same microphone clock, identifiable test signals, distance correction, offset/drift and dropout logs. Establish timing reference before absolute latency/phase claims. After SPL foundation, prioritize channel timing, including independent renderer clocks, repeatability and relative acoustic arrival time; validate delays before automatic correction.
4. **Remote Capture Linux PoC:** Pi 3B/Zero 2 W, ALSA raw capture, authenticated session, ready ACK, lossless upload/checksum, explicit format and timeout. Compare local vs remote with identical position and settings. See docs/architecture/remote-capture.md.
5. **Android Capture:** USB host capability and actual 48k/24-bit data validation, no AGC/noise suppression/resampling; battery-powered stativ node, guided spatial labels/countdown. ESP32 optional after USB compatibility proven.
6. **Physical 5.1.2:** FL/FR, C/LFE, RL/RR, HL/HR; safe channel tests, acoustic timing, long-run stability. Do not equate transport with decoder or bass management. Physically validate 5.1 LFE routing, subwoofer level, crossover/phase/delay and bass management before adding independent HL/HR channels.
7. **Device control and preference:** WiiM/SVS/HA read-only discovery first, opt-in safe writes and rollback, blind A/B, personal target, independent fronts/sub optimization. Plan a calibrated master volume controller preserving measured relative channel trims and per-device ceilings, comfortable cinema/night/dialogue presets, fail-safe behavior on partial updates and optional HA/Button+ integration. No automatic move to cinema reference.
8. **OpenAcoustic — device profiling and constrained EQ optimization (backlog):** after the current surround/channel-calibration work and repeatable measured-vs-predicted validation, add reusable capability profiles for parametric EQ, fixed-band graphic EQ, bass/treble controls, discrete presets and measurement-only devices. First reference device: SMSL A50 Pro with Wharfedale Diamond 12.0 nearfield speakers on a PC. Use a neutral reference and repeatable, fixed-position measurements of individual control settings to characterize actual differential responses; verify intermediate steps, interactions and relevant input/firmware differences before fitting or sharing a profile. Separate versioned/importable/exportable device response profiles from room/speaker measurements; optimize only available discrete settings against the selected target, with conservative headroom limits and multi-position weighting. Compare native tone-control recommendations with software PEQ (e.g. Equalizer APO); verify predicted vs measured responses and validate profile reuse on a second A50 Pro in another setup. Manual settings and before/after validation first; optional IR/HA control and remote microphone capture later, with explicit state confirmation and safe rollback. No hardware writes or development started yet.
9. **Media sources and advanced acoustics:** Plex/Jellyfin, HDMI/eARC feasibility, decoding, lip sync, impulse/decay after timing validation.
10. **Distribution:** signed Android releases, Docker, HA app, hardware compatibility, security and setup docs.
 
OpenAcoustic remains standalone. Shared node capabilities and protocol boundaries, not forced coupling. Update PROJECT_STATUS.md after each gate.

## Parallel research track — DLNA and native Linkplay (2026-12-26)

This does not replace the Native Android acceptance gate. OpenWiiM Lab owns
experimental protocol research; only verified capabilities enter OpenSurround.

- [ ] **Transport adapter interface:** separate source/decode, role routing,
  per-output DSP, common presentation timeline, transport and device clocks.
  Keep Sendspin/RTP paths intact; introduce adapters without assuming that
  all receivers support timed playback or feedback.
- [ ] **DLNA/UPnP DMR PoC (CLI implemented, hardware validation pending):** discover and explicitly select two standalone
  receivers; read ConnectionManager protocol info, AVTransport and
  RenderingControl descriptions; serve separately routed, immutable
  PCM/FLAC test streams via a bounded LAN HTTP server. Test SetAVTransportURI,
  readiness, parallel Play, Stop, state/events, range/length compatibility
  and restore user state with consent. Use [async-upnp-client](https://github.com/StevenLooman/async_upnp_client)
  rather than writing another UPnP stack. Initial prototype: `tools/dlna_probe.py` (SSDP, capabilities, separate synthetic WAV, opt-in Play/Stop, HTTP Range and timing logs; existing URI not restored). Start on spare players with low
  volume and no automatic group modifications.
- [ ] **DLNA timing acceptance:** measure 10 repeat starts, offset variance,
  dropouts and relative drift for at least 10 minutes with an independent
  microphone/recording reference. Test wired and wireless, fixed lead
  compensation, then adaptive clock correction only if observable and
  controllable. A simultaneous HTTP/SOAP start or GetPositionInfo is not
  sample synchronization; do not promise cinema latency or lip-sync.
- [ ] **Native Linkplay adapter:** use OpenWiiM Lab's observed WMRM sessions
  and codec evidence. Implement an offline independent mono-frame encoder
  with synthetic vectors first (offline encoder and capture diagnostic implemented in OpenWiiM Lab); establish TCP session negotiation, clock,
  UDP metadata and receiver acceptance on one spare device before any
  live multi-node sender. No packet replay, firmware modification or
  speculative session writes. Compare against DLNA and existing Sendspin
  timing; evaluate codec licensing separately before distribution.
- [ ] **Flexible layouts:** generalize role routing to 5.1.2, 7.1.4 and
  up to 9.4.6 as a design target (19 physical outputs, 16 input channels
  with shared LFE). Independent per-sub EQ, gain, delay and polarity,
  optional bass management, endpoint capability and ceiling checks. Layout
  support is not decoding, Atmos support or proof of hardware capacity.

Prior art / references:
- [Music Assistant DLNA provider](https://www.music-assistant.io/player-support/dlna/)
  for renderer quirks, queue vs continuous stream and discovery.
- [LMS UPnP bridge](https://github.com/philippe44/LMS-uPnP) for adapting
  commodity DMRs to another playback system; do not assume precise sync.
- [upmpdcli](https://www.lesbonscomptes.com/upmpdcli/) adds synchronized
  Songcast using a separate receiver protocol, not generic DLNA sync.
- [UPnP AVTransport specification](https://upnp.org/specs/av/UPnP-av-AVTransport-v2-Service-20060531.pdf)
  for control/action semantics.
- [OpenWiiM Lab transport research](https://github.com/sin7ek/openwiim-lab/blob/main/docs/TRANSPORT_RESEARCH.md).

## Home-theater transport priority — 2026-12-29

- Prioritize the existing native Rust receiver/transport research for Android and potential Linux nodes. Sendspin remains optional for music and as a comparison baseline, not the primary cinema transport. Retain the native Android acceptance gate and existing management workflow.
- OpenWiiM Master V6 has passed a 120-second four-physical-receiver generated-PCM smoke test: full digital payload verification and matching 48 kHz renderer logs, without logged underruns/XRUN/sync loss. Paced external FIFO, real input and acoustic synchronization remain separate gates.
- Define a transport-neutral presentation sample index and relate it to each transport's monotonic clock. For the Rust receiver, evaluate bounded jitter buffering, drift correction, timestamped native output and Android audio latency/underrun telemetry. Measure capture-to-output latency and relative acoustic timing with one recorder. Do not equate transport timestamp alignment with DAC sync or lip sync.
- Use the existing transport research first; do not create a replacement Android stack simply to switch protocols. Independent native WMRM receiver compatibility and WiiM Home discovery are optional later experiments.

Tracking: [hybrid Rust/WiiM receiver issue #4](https://github.com/sin7ek/OpenSurround/issues/4).
