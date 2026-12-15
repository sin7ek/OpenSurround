# Native Android acceptance
Artifact: https://github.com/sin7ek/sendspinlite-ows/actions/runs/47314882088/artifacts/15830132903
Commit df0d61c6bd5cc4c0803752a1bfbf9f67e69eb456. Debug signature; verify included APK checksum. Do not uninstall a managed or daily-use app to resolve signing mismatch without explicit approval; use spare device. Record model, Android version, ABI, app version, server SHA, IP/interface, transport configuration.

- [ ] Verify matching server binary/source and APK checksum; install and launch.
- [ ] Existing Sendspin regression check.
- [ ] Native Lab with experimental AudioTrack output OFF. Historical command (verify against current source/--help before running): rust/target/release/session_lab server NUC_AP_IP:5005 PHONE_IP:5006 60 5000 40
- [ ] Export Copy JSON; check packet/frame counts, timestamp errors, deadline statistics, underruns, dropouts, clock offset/drift.
- [ ] Enable experimental audio output at safe low volume only after transport pass; verify correct tone/channel and no clipping.
- [ ] Two nodes: identifiable signals, one microphone recording, account for acoustic travel distance; measure startup, 10 min and extended run.
- [ ] Reconnect after WiFi interruption, reboot autoconnect, managed update/restart only on designated test device.
- [ ] Record explicit pass/fail, raw logs, versions and unresolved issues. No physical acceptance recorded as of 2026-12-15.

Do not expose experimental server to untrusted networks. No Bluetooth for timing baseline. Do not infer audible sync from packet timestamps.
