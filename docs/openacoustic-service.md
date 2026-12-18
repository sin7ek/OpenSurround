# Running OpenAcoustic Lab alongside OpenSurround

OpenAcoustic Lab has an independent HTTP listener (default port 8099) and
systemd user unit. It requires neither the Android transport nor the
OpenSurround dashboard/engine to be running. Do not start a second listener
on a port already occupied by a manually started copy.

## Installation on Debian/Linux

Use the same normal Linux account for both applications. Update the existing
acoustic checkout to the current `feature/acoustic-lab` commit; do not merge
that branch into the native transport branch. Stop a foreground instance with
Ctrl+C before starting the service; finish any active measurements first.

From the acoustic checkout, invoke the installer with the **existing Python
virtual environment** (adjust the example paths and address for your machine):

```sh
~/opensurround-dev/.venv/bin/python tools/install_openacoustic_service.py \
  --host 192.168.1.10 --enable-now
```

The bind address defaults to loopback; a private LAN address permits browser
access from that LAN only (HTTP Basic over HTTP is not encrypted, so use a
trusted network or secure tunnel). A private password file with at least
16 characters is required. Defaults reuse the existing locations:

- Password: `~/.config/opensurround/dashboard.password`.
- Measurements and microphone profiles: `~/.local/share/opensurround/acoustic`.
- Saved Home Assistant settings: `~/.config/opensurround/acoustic-ha.json`.

If a previous manual launch used different paths, supply `--password-file`,
`--data-dir`, or `--ha-config-file` with those exact paths. If legacy HA
environment variables were used, first save and test the connection in
Settings; an interactive shell's environment is not automatically inherited
by a systemd user unit. See [Channel Calibration](channel-calibration.md).
No measurement data or HA settings are copied, migrated, or overwritten.

Without `--enable-now`, the installer only writes its managed unit (normally
`~/.config/systemd/user/openacoustic-lab.service`) and prints the start command.
Unmanaged units are never overwritten. The managed unit restarts on failure
(including a LAN address not yet assigned at boot); the native services are
not changed. For a changed unit on an already running instance, reload and
restart after completing measurements.

```sh
systemctl --user status openacoustic-lab.service
journalctl --user -u openacoustic-lab.service -n 50 --no-pager
loginctl show-user "$USER" -p Linger
```

If Linger is no and the service should run after boot without an interactive
login, explicitly enable lingering: `sudo loginctl enable-linger "$USER"`.
This applies to the whole user manager (including previously enabled units).

## Cooperative microphone ownership

Both the updated acoustic and native branches use the same per-user advisory
lock at `~/.cache/opensurround/microphone.lock`, independent of their checkout
and measurement data directory. Idle dashboards do not hold it. A pink-noise
level check, sweep, capture or live meter acquires the lease before opening
ALSA. A second capture receives a clear busy error rather than competing for
the device. Stop the owning meter/capture, or let the bounded recording
complete, and retry. The worker releases the lease after capture cleanup;
the kernel also releases it if the owning process exits. Never delete the
lock file while either application runs. The lock protects only participating
processes running as the same Linux account. External recording tools or older
builds may still occupy the device; ALSA reports their device-busy errors.
The service uses control-group termination so a stopped service does not leave
its own arecord child running.

Update the existing native checkout on its own
`feature/reference-platform-512` branch to receive the same lock helper and
capture integration. Restart the native dashboard at a safe time (no active
test); the streaming engine, Android firmware, privileged network helper, and
native transport protocol are unchanged. Do not start concurrent calibration
playback and surround playback: microphone exclusivity does not arbitrate
audio output, stop playback independently.

## Updates and rollback

After updating the existing acoustic checkout, finish recordings and run
`systemctl --user restart openacoustic-lab.service`. Check the status/log and
open the normal browser URL. No reinstallation is required unless changing
service arguments or the checkout/interpreter location. To revert to manual
startup, run `systemctl --user disable --now openacoustic-lab.service`; the
measurement library, saved HA configuration, and native units remain intact.

## Physical acceptance (operator on the target)

1. Verify both application dashboards are reachable simultaneously and the
   native service status remains healthy.
2. Start a microphone meter in one dashboard; attempt a capture in the other.
   Expect a microphone-busy error; no competing recording or playback begins.
3. Stop the first meter. Verify a level check/sweep can now run normally in
   OpenAcoustic Lab, then repeat in the opposite order.
4. Verify the existing library and saved HA settings remain available. When
   convenient, reboot and verify both enabled user units start without login.

The test suite exercises lock contention across real processes, process exit,
capture-worker handoff, failed worker launch and installer safety without
microphone access. Physical coexistence, ALSA and DLNA acceptance require a
target NUC test.
