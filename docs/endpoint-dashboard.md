# Endpoint dashboard

Run from the reference platform checkout as the normal OpenSurround user.

Read-only: `python3 tools/endpoint_dashboard.py --config configs/8ch-local.toml --log opensurround-resilience-v2.log`.

Test mode: set OWS_DASHBOARD_PASSWORD to a unique password of at least 16 characters, then add `--enable-tests`. Test mode binds to loopback only. Forward port 8098 over SSH (e.g. `ssh -L 8098:127.0.0.1:8098 opensurround@192.168.1.158`) and browse http://127.0.0.1:8098, user ows. Do not expose the HTTP control interface publicly.

Audio tests generate the existing eight-channel identification WAV (1–20 cycles) and launch the current OpenSurround CLI in the repository virtual environment. Stop sends SIGINT to the owned process. Tests still use the existing endpoint wait timeout; a failed test does not shut down the dashboard. DeviceFit uses its existing 60-second sampler and may require privileges for iw; failure is reported in the test log. The dashboard itself must not run as root. No sudo configuration is changed. Each job has a separate log; generated WAVs and logs are retained under dashboard-runs and currently need manual cleanup. The browser displays the last 32 KiB of the current/last job log. A dashboard restart does not recover process ownership or historical job state. External CLI processes are not managed by the dashboard.

Endpoint status is inferred from socket snapshots and log excerpts, not physical playback. Individual speaker tests, persistent audio server, managed OTA and calibration remain future work.
