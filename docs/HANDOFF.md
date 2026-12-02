# OpenSurround development handoff

Updated 2026-12-02 — Development: `feature/reference-platform-512`.

## Validated reference platform

Intel NUC5CPYH, Debian 13, four virtual stereo endpoints, 48 kHz 16-bit eight-channel deterministic PCM over authenticated Sendspin localhost. No physical Wi-Fi or DAC-clock qualification yet.

| Source duration | Live | Prerender | Buffered |
| --- | --- | --- | --- |
| 10 s | FAIL (8 timestamp errors; exact PCM) | PASS | PASS |
| 60 s | PASS | PASS | PASS |
| 300 s | PASS | PASS | PASS |

Five-minute run: 172,800,000 stereo frames total; 691.2 MB PCM; all 12 reference hashes match; zero timestamp/format errors. Maximum pacing slip live 70.130 ms, prerender 133.208 ms, buffered 245.015 ms. Buffered: 0 producer underruns, 1668 catchups, 25-chunk capacity. These are single runs, not comparative performance certification.

## Current implementation

- WebUI navigation, appearance choices, width control and compact hardware tables installed by operator; backend thermal and SMART telemetry validated on NUC.
- Hardware Health II: additive SQLite history, thermal/CPU/RAM/frequency/throttle/free-space metrics, SMART snapshots and increasing-counter trends, benchmark window overlays and JSON summaries. Regression tests written; execution and UI validation pending.
- No audio-engine changes in Hardware Health II.
- Root sampler code lives in /usr/local/lib/opensurround; refresh via reviewed installer after updating checkout. Existing storage timer continues to work; trigger once to refresh identity metadata. See endpoint-dashboard.md.
- Historical SMART counters on reference SSD are nonzero and were unchanged across two short observations; not proof of current integrity. Avoid publishing raw serials.

## Roadmap / next gates

1. Validate Hardware Health II finalisation: service accounting, disk rates, threshold warnings, low-load estimate, migration, service restart, data accumulation, missing-sensor behavior, browser charts, and benchmark JSON; run pytest.
2. Audio Engine Diagnostics: exact timestamp discrepancy records, p50/p95/p99/p99.9 timing, separate producer/scheduler/SDK instrumentation and bounded peak traces. Preserve strict PCM and timestamp qualification. Re-test 10 s, 60 s, 300 s, then 15/60 min live and buffered.
3. Endpoint resilience: real SDK disconnect/reconnect, uninterrupted unaffected endpoints, clock/buffer telemetry, CPU stress and CI protocol coverage.
4. Physical reference: Wi-Fi endpoints, acoustic timing, long-running stability and measured output synchronization.
5. Media integration: Jellyfin/Plex/FFmpeg; HDMI/eARC and decoding as separate gates.
6. Public alpha: installation, docs, security and hardware portability.

## Open issues

No claim of bit-perfect physical playback. No formal ranking of pipeline performance. Hardware II finalisation adds cgroup-v2 service CPU/memory, block-device throughput and completed-request latency, browser-local threshold alerts, throttle counter increases, and a low-load RAPL estimate. Protocol Lab shares the dashboard cgroup; a separate per-benchmark process breakdown is not available. Low-load estimate is not verified idle. SMART trend history remains separate from live overview alerts. Tests written; full runtime validation pending. Old hardware history cannot be reconstructed. Optional monitors must fail gracefully. Do not weaken timestamp validation to hide the intermittent failure.

## Endurance comparison memory budget

All-mode protocol comparisons run Live and Buffered even if Prerender is ineligible; skipped modes are explicitly exported and displayed. PCM budgets: 256 MiB default, 768 MiB, 1 GiB, 3 GiB. Prerender is guarded by source byte size and Linux MemAvailable with 25% extra PCM headroom plus 512 MiB reserve; this is not an OOM guarantee or a cgroup memory check. 15-minute PCM needs ~659 MiB and 60-minute PCM ~2637 MiB. Engine default for non-protocol callers remains 256 MiB. Regression tests written; extended runs not yet validated. Raw trace cap remains 60,000 chunks, but timing aggregates now continue for the full run. Five compact metric arrays retain up to 180,000 samples each for exact interpolated percentiles (60 minutes at 20 ms); beyond that, percentiles are explicitly unavailable while count/mean/max continue. Top 20 scheduled pacing spikes are kept independently of the raw trace. CPU samples continue beyond the trace cap. Existing running benchmarks retain old code until service restart. Regression tests written but not executed; timestamp error inspector is now implemented; separate SDK/producer instrumentation remains next.

## Audio Engine Diagnostics — receiver timestamp inspector

Receiver callback diagnostics preserve the existing absolute 2 ms discontinuity threshold and strict PCM qualification. Per endpoint: comparison count, maximum absolute delta, gap/overlap counts, first 32 error events, omitted-event count and worst event. Each event records expected/actual SDK timestamps, signed delta, cumulative source frame offset, callback/chunk number and local monotonic receive time. These are SDK timestamp observations, not proof of missing PCM or physical playback timing. Dashboard displays expandable per-pipeline percentile tables, top pacing spikes and receiver diagnostics; older exports lack these fields. Regression tests written, not yet executed. Next: isolate producer/scheduler/SDK handoff timing and measure WebUI polling overhead; validate on NUC after current endurance run completes.

## Pipeline instrumentation (Audio Engine Diagnostics III)

Independent full-run distributions for source acquisition, buffered consumer take and residence, channel routing, reconciliation, feeder/SDK preparation, SDK commit, requested scheduler sleep and wake-up overrun. Buffered producer reports generation and enqueue wait from its worker thread after it stops. Stage samples are bounded to 180,000 per metric for exact percentiles, with full-run count/mean/max and top 20 stage records. Browser shows stage tables and top three per-stage delays; JSON retains all recorded peaks. Stage times may overlap and are not additive. Buffered source acquisition now excludes downstream commit/prepare time; previous generator timings are not directly comparable. Commit measures SDK handoff, not network transmission or physical playback. Instrumentation is not yet validated on the reference NUC. Next: configurable buffer/lead and dashboard polling overhead experiment, then repeated qualification runs. Do not restart or update while a benchmark is active.

## Pipeline tuning (Audio Engine Diagnostics IV)

Protocol Lab exposes producer buffer (40–4000 ms in backend, 20 ms steps), prefill (20 ms to capacity), send-ahead (100–3000 ms, 20 ms steps), and catch-up burst (1–16 chunks). Defaults retain 500/250/1000/4; prefill is rounded up to 260 ms at 20 ms chunk size. Producer buffer, prefill and burst apply to Buffered only; lead applies to all modes. Isolated loopback settings do not modify production configuration. JSON records requested tuning and effective prefill. Backend rejects invalid combinations. UI provides selected presets and reset. Regression tests written, not executed; verify actual SDK timing and qualification on NUC. Next: dashboard polling overhead analysis and controlled A/B comparisons. Change one parameter at a time; compare exact PCM, timestamp errors, pacing percentiles, underruns, power, and CPU under identical durations. Do not update during active tests.

## Dashboard performance (Audio Engine Diagnostics V)

Benchmark mode is an opt-in browser-local checkbox. While a stress run is active, Overview, Hardware Health and Protocol Lab use a lightweight status endpoint (stress progress, live energy and SMART only) every 10 seconds, with a full refresh on completion. Other views use full status at the slower interval. Normal full status remains every 3 seconds, background tabs every 30 seconds; refresh calls are serialized. Acoustic meter polling only occurs on relevant views and is suppressed in Benchmark mode. Automatic history graphs refresh only on the visible Hardware Health page outside Benchmark mode; manual refresh remains available. Completed-test history is cached for 30 seconds unless completion IDs change. No change to audio scheduling or existing energy sampler. Tests written, not executed. Next: measure normal versus benchmark-mode versus closed-browser load using repeated identical runs; monitor CPU, RAPL energy, exact PCM, timestamp errors and timing percentiles. Actual CPU savings are not established. Full-status subprocess caching and broader page-specific rendering remain future optimizations if measured overhead warrants them.

## 15-minute endurance result and Buffered startup investigation (2026-12-02)

Operator export 4618c76869154bcb9c8ed4fa911d5b5c: Live and Prerender PASS, each four matching PCM hashes, 43.2 million frames per endpoint and zero receiver timestamp/format errors. Buffered FAIL near startup with sender TimestampGuard discontinuity, zero producer underruns. Exact sender delta unavailable in old export. Do not equate receiver callback counts with sender chunks. Sender guard still requires exact 20,000 us step for 20 ms chunks; now exports first 64 observations and exact failure context (zero-based chunk, phase, previous/expected/actual/delta, commit duration), also visible in Protocol Lab. No change to scheduling or validation policy. Regression cases cover ±1 us, ±20 ms, missing timestamps, and failure beyond trace cap. Next validation: run regression suite, then repeat 10-second Buffered tests with unchanged defaults and record failures; if none occur, repeat with 60 seconds. Compare exact sender delta and preroll phase before proposing a correction. Only after resolving startup failure repeat 15-minute Buffered qualification and proceed to Endpoint Resilience. Tests not yet executed.

## Master Timeline (2026-12-02)

Two 10-second Buffered runs reproduced the intermittent startup issue: one PASS, one FAIL at sender chunk 3 with +13,322 us and identical receiver gap on all four endpoints. No producer underrun. SDK pinned at 611ca195f4ef965c7451cc10b54c150caca12f9c: PushStream._resolve_channel_play_start auto mode rebases all active channels if earliest timing falls below now + SDK floor. Explicit commit_audio(play_start_us=...) bypasses that rebase. New MasterTimeline uses public server.clock.now_us(), immutable sample-derived origin and explicit timestamps, enabled for isolated Protocol Lab only (all three pipelines). Production playback unchanged. Target lead is actual server timestamp horizon, paced using SDK clock differences; legacy preroll/catch-up burst is inactive in this mode. Fixed 50 ms before/after commit reserve is a conservative lab threshold, not a measured physical client requirement. No timestamp tolerance changes. Unexpected partial PCM tail fails explicitly. Deadline or SDK timestamp disagreement fails instead of silently shifting. JSON/UI expose origin, accepted frames, minimum lead and failure. Tests cover simulated 33.322 ms commit stall, exhausted reserve, mismatched SDK return and sample arithmetic. Actual SDK delay injection, automatic-versus-explicit A/B selector and physical client buffer/deadline validation remain open. Next run full regression suite, five 10-second Buffered tests, then 60 seconds and 15 minutes; compare all pipelines again since pacing changed. Existing pacing-slip summaries use legacy reference and are not directly comparable; use master lead minima first.


## Master Timeline II — qualification and experiments

Five 10-second Buffered runs passed (IDs 75283e4a, a3ea8b24, ab112701, 9317b6d0, ab1e28f8), 20/20 matching endpoint PCM hashes, zero sender/receiver timestamp discontinuities; lowest post-commit lead 974.879 ms at 1000 ms target. This is localhost qualification, not physical playback. New experiment controls: one asynchronous delay immediately before a selected SDK commit (zero-based chunk, default 3, 0/20/50/100/250/500/1000 ms), 1–5 sequential repetitions with at most 60 source minutes per pipeline. Delay is not CPU stress or network jitter. Defaults unchanged. Lead metrics include full-run percentiles and one-second min/max envelopes; pacing slip now references target lead at SDK handoff rather than legacy preroll origin. Virtual client advertised byte capacity and theoretical PCM duration exported, not measured occupancy. Result read/history size limit raised to 32 MB for repeated runs. Test code added, execution pending. Next: baseline 1-minute all-mode run; then Buffered 10-second trials with one delay per run, including a deliberately exhausted reserve (1000 ms at 1000 ms target, expected failure); compare lead settings manually. Automated parameter sweep, actual negotiated physical client buffer detection and A/B SDK automatic timeline selector remain open. No production playback changes.


## Master Timeline III (2026-12-02)

Operator tests: one-minute all pipelines PASS; 250 ms and 500 ms injection each 5/5 PASS; 1000 ms injection at 1000 ms lead 5/5 expected pre-commit aborts at frame 2880, zero sender discontinuities before abort. Lowest reported 500 ms-series post-commit lead 412.299 ms; localhost only. Five-minute baseline requested with injection disabled. New sweep checkbox: 10 s multichannel, selected single pipeline, 1–3 repetitions, lead 100/200/300/500/1000 ms x delay 0/50/100/250/500/1000 ms. Overrides individual lead and delay; uses selected injection chunk, e.g. 250 for midstream. Expected negative case only when delay >= lead; require pre-commit deadline failure at injected frame and no guard discontinuities; preserve per-run qualified=false. Near-boundary cases may legitimately fail and are marked CHECK rather than certified. Suite qualified means experiment expectations met, not all streams passed. Recovery measured from end of injected sleep to fifth consecutive post-commit lead >=95% target (at least safety floor); null if never reached. P1/P5 added; separate SDK call time, injection and dispatch duration. Existing commit metric semantics change for injected tests. Result size cap 64 MB. Tests added, not executed. No production playback change. Next validate sweep, then low-latency endurance and endpoint resilience. Physical client buffer detection and SDK automatic/explicit A/B remain open.
