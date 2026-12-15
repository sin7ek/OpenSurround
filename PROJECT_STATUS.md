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

## Native physical acceptance and diagnostic iteration — 2026-12-15
- Android native entry point ran on Android 11; clock estimation failed before session offer/PCM. NUC-side capture contains 31 request/response pairs (20/36-byte UDP payloads), temporary AP-only approved-MAC UDP 5005 rule counted 95 packets cumulatively. Android receive/estimator rejection reason remains unknown. No physical audio or sync pass. Installed signing identity/installation route not independently confirmed.
- Server development commits: a933eb6 clock diagnostics with raw four timestamps and selected sample counts (qualification unchanged); 7f303e6/a645bf8/1f01042 opt-in native AP policy and UI; 99d1f62/3e86d60 dashboard managed finite native test, start/stop and server report; 606c5b4 existing OTA server accepts signed native artifact; 4aaa606 regression test added. Tests not executed here. Root helper reinstall and Rust build required; preserve untracked benchmarks. Android receiver JSON remains separate.
- Android development head 01189380fc19a43e63bcea9afaf7de5d4c082847: pinned shared Rust a933eb6, version 1.7-ows.4 (20), permanent signing workflow using existing environment, regular settings entry for Native Lab. CI run 49565065825 in progress at review. Signed artifact and signer match not yet verified. Existing OTA mechanism is node polling (60 seconds when service running/disconnected, owner and opted in), not direct push; existing local update server can stage native signed APK plus update.json. WebUI OTA management and remote receiver start/results not implemented. No branch merges.

## Node Management OTA iteration — 2026-12-15
- Native v1.7-ows.4 (20) run 49565065825 succeeded; signed artifact 16892764225. Installation not verified.
- Server development head 21d1eb4 adds fixed-repository GitHub prerelease discovery and bounded download, SHA/package/manifest validation, selected approved AP IP distribution over existing OTA port, per-IP transfer status and optional node-reported version/status, and dashboard controls. Tests written but not executed here. Node reports are AP/IP-scoped, not cryptographic device attestation. Legacy nodes do not report installed version. Selection uses observed approved AP stations; requires managed opt-in and disconnected audio service. Staged versions are preserved locally. No direct push or remote restart guarantee.
- Android development head 6973366 version 1.7-ows.5 (21) adds managed update status reporting and signed per-commit native prerelease publishing; run 49644043860 in progress at review. Release publication, certificate match and physical install remain unverified. Stable/Beta use existing release tags; Development uses native-dev-<commit> prereleases. Remote native receiver start and automatic capture of receiver JSON remain pending. No merges.

## Independent managed maintenance — 2026-12-15
- Operator reports v1.7-ows.5 OTA installed on Nokia1 with manual interaction and Nokia2 without button presses. The latter is physical evidence of silent managed installation; exact reason for difference and post-install owner status not independently logged. CI run 49644043860 passed and published signed development release.
- Android development head a9a0b0b17f8fa7c440443f58eeadcfe14c3c8e4b, v1.7-ows.6 (22): independent opt-in foreground ManagedNodeService, start/stop on settings and app launch, restart attempt on boot/package replacement, 10-second polling, status reports while connected, install guard for Sendspin and active native/RTP lab, existing signer/checksum/PackageInstaller path retained. No server update needed for this iteration. Persistent general heartbeat outside selected OTA distribution, remote receiver control and automatic receiver JSON collection remain open. No build/test or physical validation of v22 confirmed at commit time. No branch merges.
