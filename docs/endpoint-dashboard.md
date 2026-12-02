# Endpoint dashboard

Run from the reference platform checkout as the normal OpenSurround user.

Read-only: `python3 tools/endpoint_dashboard.py --config configs/8ch-local.toml --log opensurround-resilience-v2.log`.

Test mode: set OWS_DASHBOARD_PASSWORD to a unique password of at least 16 characters, then add `--enable-tests`. Test mode supports loopback or an explicit private IPv4 LAN address. HTTP is not encrypted; use only a trusted LAN without port forwarding. Forward port 8098 over SSH (e.g. `ssh -L 8098:127.0.0.1:8098 opensurround@192.168.1.158`) and browse http://127.0.0.1:8098, user ows. Do not expose the HTTP control interface publicly.

Audio tests generate the existing eight-channel identification WAV (1–20 cycles) and launch the current OpenSurround CLI in the repository virtual environment. Stop sends SIGINT to the owned process. Tests still use the existing endpoint wait timeout; a failed test does not shut down the dashboard. DeviceFit uses its existing 60-second sampler and may require privileges for iw; failure is reported in the test log. The dashboard itself must not run as root. No sudo configuration is changed. Each job has a separate log; generated WAVs and logs are retained under dashboard-runs and currently need manual cleanup. The browser displays the last 32 KiB of the current/last job log. A dashboard restart does not recover historical job state. Under the installed systemd service, child processes are stopped with the service. External CLI processes are not managed by the dashboard.

Endpoint status is inferred from socket snapshots and log excerpts, not physical playback. Individual speaker tests, persistent audio server, managed OTA and calibration remain future work.

## Persistent LAN service

Stop any manually launched dashboard before installation. Run as the normal user:

```bash
bash tools/install_dashboard_service.sh 192.168.1.158
```

The installer creates a private password file at ~/.config/opensurround/dashboard.password (mode 0600), enables user lingering via sudo loginctl, and installs an enabled systemd user unit. Existing passwords are retained on reinstall. The dashboard starts at boot, survives logout, and restarts after failure. The chosen LAN IP must remain assigned to the NUC. To upgrade after git pull: systemctl --user restart opensurround-dashboard.service. To inspect: journalctl --user -u opensurround-dashboard.service -n 50. To disable: systemctl --user disable --now opensurround-dashboard.service. To change the password, stop the unit, edit the private file without exposing it in shell history, and restart. No broad sudo rights are added. Wi-Fi monitoring and DeviceFit can use an optional exact-command sudoers rule for iw dev wlp2s0 station dump.


## Hardware Health and appearance (December 2026)

The dashboard has separate hash-navigation views and browser-local appearance settings (four navigation positions, two UI fonts, two mono fonts, four CSS backgrounds, density and content width). Optional fonts are installed with `bash tools/install_dashboard_fonts.sh`.

The optional root-owned energy sampler writes live telemetry every five seconds and hardware history approximately every 15 seconds. The SMART timer samples every five minutes; no self-tests or privileged SMART commands are exposed via HTTP. Install or refresh the root-owned sampler after reviewing the branch:

```sh
bash tools/install_energy_service.sh
sudo systemctl start opensurround-storage.service
systemctl --user restart opensurround-dashboard.service
```

For first-time SMART installation, install smartmontools and run `bash tools/install_storage_service.sh` instead of starting the existing service. Stop audio first. The dashboard updater does not replace the root-owned sampler.

Hardware Health history uses the existing SQLite database with additive tables, 30-day hardware/SMART retention and unchanged eight-day energy retention. History begins at installation; no backfill. SMART trends compare stable hashed disk identities, not device paths. Missing identities are not trended. Historical counters are not proof of current data loss. Throttle counters are cumulative and may be absent. Benchmark overlays use recorded run windows, and JSON exports include sampled host minimum/mean/maximum/count per metric. These are not realtime audio-thread measurements.

## Hardware Health II finalisation

The sampler additionally reads cgroup-v2 service CPU and memory accounting, whole-block-device I/O counters, and thermal throttle counter changes. Service CPU is expressed as percent of one logical CPU; service memory includes cgroup-accounted memory, not just process RSS. Protocol Lab shares dashboard accounting. Disk latency is mean completed-request latency over each sample. No I/O stress is generated. Browser-local configurable thresholds provide live warnings, not unattended alerts or shutdown protection. SMART trend increases are shown in history. Low-load RAPL baseline uses at least 20 samples from the last 24 hours with CPU <=10%; it is not verified idle or wall power. Refresh the installed energy sampler after pulling, using the existing installer. Missing measurements remain unavailable.

## Pipeline instrumentation (Audio Engine Diagnostics III)

Independent full-run distributions for source acquisition, buffered consumer take and residence, channel routing, reconciliation, feeder/SDK preparation, SDK commit, requested scheduler sleep and wake-up overrun. Buffered producer reports generation and enqueue wait from its worker thread after it stops. Stage samples are bounded to 180,000 per metric for exact percentiles, with full-run count/mean/max and top 20 stage records. Browser shows stage tables and top three per-stage delays; JSON retains all recorded peaks. Stage times may overlap and are not additive. Buffered source acquisition now excludes downstream commit/prepare time; previous generator timings are not directly comparable. Commit measures SDK handoff, not network transmission or physical playback. Instrumentation is not yet validated on the reference NUC. Next: configurable buffer/lead and dashboard polling overhead experiment, then repeated qualification runs. Do not restart or update while a benchmark is active.

## Pipeline tuning (Audio Engine Diagnostics IV)

Protocol Lab exposes producer buffer (40–4000 ms in backend, 20 ms steps), prefill (20 ms to capacity), send-ahead (100–3000 ms, 20 ms steps), and catch-up burst (1–16 chunks). Defaults retain 500/250/1000/4; prefill is rounded up to 260 ms at 20 ms chunk size. Producer buffer, prefill and burst apply to Buffered only; lead applies to all modes. Isolated loopback settings do not modify production configuration. JSON records requested tuning and effective prefill. Backend rejects invalid combinations. UI provides selected presets and reset. Regression tests written, not executed; verify actual SDK timing and qualification on NUC. Next: dashboard polling overhead analysis and controlled A/B comparisons. Change one parameter at a time; compare exact PCM, timestamp errors, pacing percentiles, underruns, power, and CPU under identical durations. Do not update during active tests.

## Dashboard performance (Audio Engine Diagnostics V)

Benchmark mode is an opt-in browser-local checkbox. While a stress run is active, Overview, Hardware Health and Protocol Lab use a lightweight status endpoint (stress progress, live energy and SMART only) every 10 seconds, with a full refresh on completion. Other views use full status at the slower interval. Normal full status remains every 3 seconds, background tabs every 30 seconds; refresh calls are serialized. Acoustic meter polling only occurs on relevant views and is suppressed in Benchmark mode. Automatic history graphs refresh only on the visible Hardware Health page outside Benchmark mode; manual refresh remains available. Completed-test history is cached for 30 seconds unless completion IDs change. No change to audio scheduling or existing energy sampler. Tests written, not executed. Next: measure normal versus benchmark-mode versus closed-browser load using repeated identical runs; monitor CPU, RAPL energy, exact PCM, timestamp errors and timing percentiles. Actual CPU savings are not established. Full-status subprocess caching and broader page-specific rendering remain future optimizations if measured overhead warrants them.

## Master Timeline (2026-12-02)

Two 10-second Buffered runs reproduced the intermittent startup issue: one PASS, one FAIL at sender chunk 3 with +13,322 us and identical receiver gap on all four endpoints. No producer underrun. SDK pinned at 611ca195f4ef965c7451cc10b54c150caca12f9c: PushStream._resolve_channel_play_start auto mode rebases all active channels if earliest timing falls below now + SDK floor. Explicit commit_audio(play_start_us=...) bypasses that rebase. New MasterTimeline uses public server.clock.now_us(), immutable sample-derived origin and explicit timestamps, enabled for isolated Protocol Lab only (all three pipelines). Production playback unchanged. Target lead is actual server timestamp horizon, paced using SDK clock differences; legacy preroll/catch-up burst is inactive in this mode. Fixed 50 ms before/after commit reserve is a conservative lab threshold, not a measured physical client requirement. No timestamp tolerance changes. Unexpected partial PCM tail fails explicitly. Deadline or SDK timestamp disagreement fails instead of silently shifting. JSON/UI expose origin, accepted frames, minimum lead and failure. Tests cover simulated 33.322 ms commit stall, exhausted reserve, mismatched SDK return and sample arithmetic. Actual SDK delay injection, automatic-versus-explicit A/B selector and physical client buffer/deadline validation remain open. Next run full regression suite, five 10-second Buffered tests, then 60 seconds and 15 minutes; compare all pipelines again since pacing changed. Existing pacing-slip summaries use legacy reference and are not directly comparable; use master lead minima first.


## Master Timeline II — qualification and experiments

Five 10-second Buffered runs passed (IDs 75283e4a, a3ea8b24, ab112701, 9317b6d0, ab1e28f8), 20/20 matching endpoint PCM hashes, zero sender/receiver timestamp discontinuities; lowest post-commit lead 974.879 ms at 1000 ms target. This is localhost qualification, not physical playback. New experiment controls: one asynchronous delay immediately before a selected SDK commit (zero-based chunk, default 3, 0/20/50/100/250/500/1000 ms), 1–5 sequential repetitions with at most 60 source minutes per pipeline. Delay is not CPU stress or network jitter. Defaults unchanged. Lead metrics include full-run percentiles and one-second min/max envelopes; pacing slip now references target lead at SDK handoff rather than legacy preroll origin. Virtual client advertised byte capacity and theoretical PCM duration exported, not measured occupancy. Result read/history size limit raised to 32 MB for repeated runs. Test code added, execution pending. Next: baseline 1-minute all-mode run; then Buffered 10-second trials with one delay per run, including a deliberately exhausted reserve (1000 ms at 1000 ms target, expected failure); compare lead settings manually. Automated parameter sweep, actual negotiated physical client buffer detection and A/B SDK automatic timeline selector remain open. No production playback changes.


## Master Timeline III (2026-12-02)

Operator tests: one-minute all pipelines PASS; 250 ms and 500 ms injection each 5/5 PASS; 1000 ms injection at 1000 ms lead 5/5 expected pre-commit aborts at frame 2880, zero sender discontinuities before abort. Lowest reported 500 ms-series post-commit lead 412.299 ms; localhost only. Five-minute baseline requested with injection disabled. New sweep checkbox: 10 s multichannel, selected single pipeline, 1–3 repetitions, lead 100/200/300/500/1000 ms x delay 0/50/100/250/500/1000 ms. Overrides individual lead and delay; uses selected injection chunk, e.g. 250 for midstream. Expected negative case only when delay >= lead; require pre-commit deadline failure at injected frame and no guard discontinuities; preserve per-run qualified=false. Near-boundary cases may legitimately fail and are marked CHECK rather than certified. Suite qualified means experiment expectations met, not all streams passed. Recovery measured from end of injected sleep to fifth consecutive post-commit lead >=95% target (at least safety floor); null if never reached. P1/P5 added; separate SDK call time, injection and dispatch duration. Existing commit metric semantics change for injected tests. Result size cap 64 MB. Tests added, not executed. No production playback change. Next validate sweep, then low-latency endurance and endpoint resilience. Physical client buffer detection and SDK automatic/explicit A/B remain open.
