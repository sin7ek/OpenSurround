# Native RTP reference qualification

The Rust benchmark is an isolated Linux UDP loopback experiment, not a production player. Python Sendspin and RTP remain unchanged.

## Build on the reference NUC

After existing Python measurements have finished:

```sh
cd ~/opensurround-dev
git pull --ff-only origin feature/reference-platform-512
sudo apt install cargo rustc build-essential
cargo test --manifest-path rust/Cargo.toml --release
cargo build --manifest-path rust/Cargo.toml --release
```

Cargo dependencies must be available from crates.io or the local cache. Commit the generated Cargo.lock after dependency resolution for repeatability.

## First run

```sh
.venv/bin/python tools/rtp_rust_benchmark.py --seconds 60 --endpoints 4 --packet-us 1000 --lead-ms 20 --output benchmarks/rust/rtp-8ch-20ms-1000us.json
```

The wrapper uses the same optional RAPL service and host telemetry as Python. Missing telemetry is reported as unavailable. CPU time is native process time, not wrapper time. RSS is Linux lifetime peak. Energy is whole processor sampled energy, includes setup and drain and is not isolated process power. The native implementation has one receiver thread per endpoint and an absolute paced sender; this is a comparison of implementations, not a controlled language-only comparison.

## Qualification

Exact PCM hashes, zero missing packets, zero invalid/reordered packets and zero late packets are mandatory. Same deterministic sample formula, 48 kHz, stereo L16, 1–6 endpoints. Supported packet durations: 1000, 2500, 3000, 5000, 7500 microseconds. Leads: 5, 10, 15, 20, 30, 40, 50, 75, 100, 150, 200 ms. Durations must contain whole packets. The capture model requires the whole packet before transmission. Leads at or below packet duration are intentionally infeasible. Shared monotonic clock, no actual playback, no independent endpoint clocks or network jitter buffer.

## Known Python reference results

60 s, 4 stereo endpoints, lead 20 ms:

| Packet ms | Result | Process CPU s | Minimum arrival reserve ms |
|---|---|---:|---:|
| 1 | FAIL | 81.325 | -22198.062 |
| 2.5 | PASS | 43.529 | 2.650 |
| 3 | FAIL | 38.834 | -1.048 |
| 5 | PASS | 28.341 | 6.275 |
| 7.5 | PASS | 19.165 | 4.019 |

All PCM hashes matched, including failures. At 3 ms two packets arrived late; at 1 ms 239821 of 240000 arrived late. These are individual runs, not robust qualification thresholds. The Rust implementation has not yet been compiled or measured on the reference NUC.

Next: validate build and hash fixtures, compare matrix, add playback jitter buffer and clock synchronisation, then physical network qualification.
