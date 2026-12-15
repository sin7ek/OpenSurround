# OpenSurround ecosystem — project status
Last reviewed: 2026-12-15. This document is the central handoff, not a release certification.

## Repositories
- Server: https://github.com/sin7ek/OpenSurround — main is the early Sendspin PoC, not a production release; feature/reference-platform-512 is the experimental surround track; feature/acoustic-lab is the standalone acoustic track.
- Android: https://github.com/sin7ek/sendspinlite-ows — native experiment feature/opensurround-rtp-node.
- Keep feature branches separate until acceptance tests pass. No code merge is authorized by this handoff.

## First task: native Android validation
Latest known native artifact, verified available 2026-12-15: https://github.com/sin7ek/sendspinlite-ows/actions/runs/47314882088/artifacts/15830132903
Run 47314882088; artifact 15830132903; head df0d61c6bd5cc4c0803752a1bfbf9f67e69eb456; ZIP OpenSurround-Node-native-debug, 15548806 bytes; expires 2027-03-04. ZIP digest sha256:1489efcffecf66686d5652dec45b4fbf28a9bc524f57ba6819c5b14d0316de8e. Debug build, not a signed production upgrade. Physical validation not established. See docs/validation/android-node.md.

## Evidence and status
- Main README confirms byte-exact simulated Sendspin 4ch and 6ch routing, shared timestamps; two physical clients not yet demonstrated there.
- Prior experimental reports describe Rust/RTP, hybrid RX, barriers, timing benchmarks and native Android lab. Reported 5/6 timing receivers and maximum v3 playout deviation 2.502 ms are historical lab results, not physical acoustic sync. Retrieve original JSON before treating figures as acceptance evidence.
- OpenAcoustic v0.6.3 hybrid optimizer has been used on physical stereo/sub system. Library, DLNA sweeps, stereo diagnostics, spatial analysis and simulated profile comparison used. Absolute calibration, clock mismatch, high-frequency rolloff and prediction accuracy remain unresolved.
- Acoustic code: tools/openacoustic.py, openacoustic.html, acoustic_lab.py, acoustic_stereo.py, acoustic_session.py, acoustic_playback.py, acoustic_dlna.py, acoustic_library.py. Last known hybrid commits fd914adb3bcb25dc8da59687a5778e894f9fb0f9, 09703d160ce7881cb2d50e8c37f76d0d26187aa9, 27a5583df2754d49404f2681b9dd6bc1b11d64d3, 3eaa24af85b17210e14fb8669ab7da18e8a56222, c8a01e8dd9daee731c89cadbdb75d60ccce7b66f. Installed SHA and latest test output not confirmed.
- Five-position 25–200 Hz +6 dB target: EQ off weighted RMS 5.235, v1 4.888, v2 5.028, v3 4.556 predicted. v3 pooled 4.834 vs baseline 5.475. v1 subjectively slightly preferred; not superseded by simulation. v1 PK 30.6/-2/Q4, 42.8/-4/Q4, 89.4/-6/Q4; v2 94.8/-5/Q4; v3 40.4/-6/Q5,94.8/-6/Q6. Never stack profiles.
- UMIK-1 fall: new cable caused capture problems; old cable restored operation. Three repeat sweeps 2026-12-12 22:52:34,22:53:03,22:53:33 show closely matching responses, SNR 28.29–28.70 dB. Prior reported RMS ~0.12 dB needs reproducible calculation; no absolute recalibration.
- Remote Capture, validation UI, automated device control and guided measurement are proposals, not implemented.

## Operating rules
Read this file and ROADMAP.md at start of each session. Verify actual branch/commit and relevant source files before editing. Record tests as not run / pass / fail with evidence, distinguish synthetic from physical. Never claim background work or hardware testing without evidence. Preserve measurements, credentials and pairing state locally; no secrets or private LAN configuration in public git. Update status after each milestone. No implicit merges or destructive changes.

## Native Android signing blocker — 2026-12-15
- Original APK SHA-256 verified locally against artifact manifest: b49af40dc9b04785020d48a71f8ec6eda6dcc15c6c5f56261186ba73b991b233.
- Physical device Android 11/API 30, installed package com.sendspinlite.ows version 1.7-ows.3 (19), active non-test Device Owner. Debug APK update failed with INSTALL_FAILED_UPDATE_INCOMPATIBLE; uninstall blocked by device policy. Preserve existing app and ownership.
- Manual pinned-artifact re-sign workflow added on Android main at f8d22a957e457ae5d7e2b9bb56bfa8e2178381e9 (.github/workflows/opensurround-sign-existing.yml), reusing ows-release environment. Workflow execution, certificate match and installation pending. No native recompilation or branch merge. Future native signing automation and package rename/ownership migration remain separate pending tasks.
