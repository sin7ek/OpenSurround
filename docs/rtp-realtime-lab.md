# Native realtime RTP lab

This lab combines the existing RTP L16 parser, bounded jitter buffer and sample timeline with actual UDP sockets. The sink is a SHA256 hash, not an audio device. The existing transport benchmark remains unchanged.

## Build and qualify

```sh
cargo test --manifest-path rust/Cargo.toml --release
cargo build --manifest-path rust/Cargo.toml --release --bins
.venv/bin/python tools/rtp_realtime_suite.py --endpoints 6 --seconds 60 --packet-us 2500 --lead-ms 20 --output benchmarks/realtime/12ch-2500us-20ms.json
```

Use a dedicated idle host and avoid overlapping benchmark sessions. Default localhost ports 25100–25106 must be free. The runner uses a shared monotonic origin three seconds in the future, starts independent receive processes, then starts the sender. A failed qualification is recorded and exits nonzero. A process timeout aborts the run and cleans up children.

Qualification requires exact original PCM, no concealment, no observed late/invalid/overflow packets, and at most 1 ms userspace playout scheduler slip. Reordering and duplicates are counted separately. Late packets after the last deadline are not observed. Receive timestamps are userspace timestamps, not NIC timestamps. A missed scheduler wakeup can therefore make otherwise timely network traffic appear late. No actual DAC playback or clock drift compensation is measured.

## Manual sender and receiver

The binary accepts:
```text
realtime_lab now
realtime_lab send BIND ORIGIN_NS SECONDS PACKET_US TARGET [TARGET ...]
realtime_lab receive BIND ORIGIN_NS SECONDS PACKET_US PEER LEAD_MS SSRC
```

Use explicit private IPv4 addresses and ports >=1024. The sender source port must match PEER. SSRCs are target indices starting at one. Each receiver uses an origin in its own CLOCK_MONOTONIC domain. For a common-host test, use identical origins. For different devices, do NOT reuse raw monotonic timestamps: the clock mapping must be applied first. This manual lab does not yet integrate the clock estimator or continuously correct drift.

The protocol is unauthenticated and synthetic, and must only be used on a trusted isolated network. No production discovery, session negotiation, hardware output, or Android JNI integration yet.

## Next stages

- Shared native session receiver API with clock mapping and bounded mapping age.
- Android JNI integration preserving existing SendspinLite-OWS application identity.
- Hardware output timestamps, audio-clock drift compensation and acoustic measurement.
- Dashboard UI and native energy/RSS measurements across all processes.
- Profile before considering C++/Oboe audio-interface optimizations.
