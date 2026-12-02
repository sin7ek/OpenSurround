# Reference platform 01 — 30 November 2026

## Measured baseline (stock Sendspin server, not OpenSurround routing)
NUC5CPYH / Celeron N3050 / 8 GB / Debian 13.8 headless. AP Intel AC3165,
2.4 GHz channel 1, 20 MHz; WPA2-CCMP, PMF disabled during troubleshooting.
Ethernet administration separate from 10.77.0.0/24 AP address space; NetworkManager
shared mode is not full isolation. Four Android nodes running SendspinLite:
two Nokia 7.2, OnePlus X (LineageOS exact build unverified), Xiaomi Mi A1.
Four concurrent stereo PCM 48 kHz/16-bit streams, nominal payload 6.144 Mbit/s.
Identical content only; independent physical channels not yet demonstrated.

Latest cumulative Wi-Fi snapshot (different association durations):
| Device | RSSI dBm | TX packets | retries | failed | TCP RTT/variation ms |
| --- | ---: | ---: | ---: | ---: | --- |
| Nokia A (provisional mapping) | -67 | 148493 | 8015 | 30 | 10.4/3.3 |
| Nokia B (provisional mapping) | -62 | 147073 | 10363 | 44 | 23.0/12.5 |
| OnePlus X | -62 | 150714 | 12584 | 10 | 57.1/15.3 |
| Mi A1 | -76 | 67371 | 6777 | 228 | 52.2/46.7 |

Mi A1 authenticated and obtained DHCP before disconnecting; later stayed connected.
Weak signal is supported by measurements; antenna defect not established.
Three-client snapshot showed about 21% of one core for the Sendspin process.
Stock server versions sendspin 9.1.0 / aiosendspin 10.2.2; logs report 25 ms
chunks and buf_ms ~5007; exact semantics require source inspection.
Client diagnostics reported sub-ms clock uncertainty and ~376–529 ms audio
latency estimates, neither proof of physical synchronization nor end-to-end delay.

## Install on the existing NUC
Do not overwrite the stock demo venv or change networking. Stop demo with Ctrl+C.
Use a fresh checkout and venv:
```sh
git clone -b feature/reference-platform-512 https://github.com/sin7ek/OpenSurround.git ~/opensurround-dev
cd ~/opensurround-dev
python3 -m venv .venv
source .venv/bin/activate
pip install -e . pytest
python -m pytest
python tests/loopback_e2e_8ch.py
python tools/make_test_wav_8ch.py --cycles 10
cp configs/8ch-demo.toml configs/8ch-local.toml
```
Edit local config with unique advertised client names (case-insensitive substring
matching; do not use overlapping names). Do not commit local identities or
pairing stores. Existing pin intentionally retained; use separate venv for
any 10.2.2 port. Verify install and all loopbacks before a dependency change.
If needed inspect connected names from timeout log.
Connect clients explicitly to 10.77.0.1:8927 if supported.
Auto-trust/unencrypted playback is trusted-lab only.
```sh
opensurround test_8ch.wav -c configs/8ch-local.toml -v
```
Order: FL FR C LFE SL SR HL HR, mapped to four stereo pairs; this is explicit
PCM routing, not Atmos decoding. Begin at low analog volume, disable mono
audio and effects. Verify L/R separately with stereo headphones or amps.
The 73 Hz LFE identification tone may not be audible from phone speakers.

## DeviceFit and latency
```sh
sudo .venv/bin/python tools/devicefit_snapshot.py --seconds 60
```
Compare same-duration deltas at fixed positions, screen on/off, one vs four nodes.
This is a read-only network snapshot, not an audio-quality score.
Baseline existing config lead 1000 ms, chunk 20 ms. Then change one variable at
a time: 500, 250, 150, 100, 75, 50 ms lead; only proceed when stable. Existing
buffer_lead_ms controls preroll/pacing, not guaranteed protocol presentation
lead or end-to-end latency; inspect commit_audio timing separately. Respect
client negotiated minimum. Record disconnects, late chunks, underruns, acoustic
offset and actual input-to-output delay. Use a single shared-clock recorder;
compare outputs at equal distances and repeat after 10 minutes.
No Cinema or Gaming latency claims until measured.

## Remaining engineering gates
- Verify four-client loopback and real hardware before merging.
- Port to aiosendspin 10.2.2 independently, compare API/negotiation and run
  all regression tests; preserve known-good pin until then.
- Stable client IDs, unique endpoint matching and reconnect handling.
- Per-channel gain/delay/polarity, safe bass management, live ALSA/PipeWire input.
- Client telemetry, actual latency calibration and adaptive profiles.
- Evaluate SendspinLite ARM32/ARM64 before considering a fork.
- Atmos renderer benchmarks and eARC capture proof of concept separately;
  hardware pinout, electrical levels, formats and sustained capture unverified.
- Explicit firewall/isolation policy before deployment; no automatic change to
  existing network or SSH. Web UI and service installation after routing works.
