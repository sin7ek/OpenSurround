# Channel Calibration (experimental)

This standalone OpenAcoustic Lab module uses the existing UMIK-1 capture,
DLNA test-WAV playback, level check, and local measurement library. It does
not depend on OpenSurround Android nodes, change device volume or install DSP.

## Operator workflow

1. Keep the approved full-range R700 stereo/sub configuration unchanged.
   For isolated speaker sweeps, physically mute the subwoofer; the R700
   outputs must remain full-range. Ungroup all DLNA renderers. Position
   the UMIK-1 at the main listening position; import the appropriate
   calibration in Settings and select the active microphone channel.
2. Open **Channel Calibration**. An automatic session name and MLP position are supplied; edit them when needed or choose New session.
   Select **Before**, scan DLNA on the LAN interface, and map FL/FR/C/SL/SR
   to discovered renderers and outputs. A renderer may drive independent
   left and right speakers; mono sends identical stereo samples and is
   valid only if exactly one physical speaker plays. Check actual wiring.
   The browser remembers mapped endpoints, not automatic audio routing.
3. Optionally enter current gain and EQ/RoomFit settings under the speaker’s collapsed manual metadata section, or map a Home Assistant player (see below). Missing notes, gain and EQ never prevent a level check or sweep and are recorded as unknown/not recorded. Confirm
   safe volume and isolation. Start quietly; the pink-noise selector
   defaults to -12 dBFS and allows up to -6 dBFS. These are digital peaks,
   not an SPL target. The sweep remains capped at -12 dBFS; a valid
   same-channel, same-settings level check is required for every sweep.
   Do not raise a too-quiet channel simply to match other level-check
   readings; first reduce the noise floor or select a suitable common
   test peak. Repeat the full series if the common peak changes.
4. For each of five channels, run Pink noise then Measure sweep. The
   response is saved as a new ordinary library record with a capture
   snapshot: observed renderer identity/name/IP/model, channel/output,
   stated session/stage/position and any optional gain/EQ/notes, HA-reported device metadata if mapped, microphone orientation
   and calibration fingerprint, digital signal and level-check statistics.
   Reported amplifier settings are not read from the hardware. Existing
   measurements are not migrated or rewritten. Descriptive library
   edits cannot change the channel capture snapshot.
5. Select all five Before measurements and Analyze levels and response.
   Each level is the arithmetic mean of the relative transfer dB on
   101 logarithmically spaced samples between 500 and 2000 Hz. The
   fixed reference is the mean of the original FL and FR levels.
   Trim = reference minus measured level (positive raises a channel).
   This is a relative, not absolute SPL, calibration; preserve headroom.
6. Suggest individual PEQ. The target shape is the average of both
   original front responses normalized to their midband level. Defaults
   100–4000 Hz, up to three cut-only peaking filters per channel,
   individual cuts up to 4 dB, bounded cumulative attenuation within
   the fit band. Existing EQ is part of the measured baseline: proposals
   are incremental, not replacement profiles. Verify manually; do not
   boost nulls. Trim after PEQ includes the predicted midband change.
7. Apply chosen trims/PEQ manually with sufficient headroom. Set **After**
   and optionally update current gain/EQ fields (HA metadata is refreshed automatically if mapped). Repeat all five sweeps with the same
   microphone, calibration, position, renderers, outputs and test level.
   Select the original Before series and new After series for verification.
   Results compare to the original front reference, not a renormalized
   post-correction reference. Export report JSON; private measurements
   and renderer addresses stay local.
8. Check repeatability at the same position, then measure additional
   positions separately before applying narrow or large corrections.
   Channel timing, propagation delay, phase and absolute SPL remain
   outside this module; a shared-clock timing method is a future task.


## Optional Home Assistant metadata

Works with the ordinary HA REST API and integrations including
[mjcumming/wiim](https://github.com/mjcumming/wiim). No HA installation, token,
or integration is required for basic measurements.

### Recommended: configure in OpenAcoustic Lab Settings

1. In Home Assistant, open your user profile, go to **Security**,
   and find **Long-Lived Access Tokens**. Create a token named
   `OpenAcoustic Lab` and copy it while it is displayed. Use a dedicated
   non-admin HA user where feasible; the token inherits its account's
   permissions.
2. Open **OpenAcoustic Lab → Settings → Home Assistant**. Enter the local
   Home Assistant origin (for example `http://homeassistant.local:8123`)
   in **Home Assistant URL** and paste the token into **Access token**.
   The password field hides the value. Do not copy the token into a chat,
   source repository, or report.
3. Click **Save & test**. The server verifies that the HA state endpoint
   is readable before replacing existing settings. If authentication or
   connectivity fails, check the URL/token and try again. A failed
   update leaves the previous saved connection unchanged.
4. The credentials are stored in the server user's
   `~/.config/opensurround/acoustic-ha.json` (mode 0600, atomic writes).
   The token is not returned by the settings API, stored in the browser,
   or written in measurement JSON. On the existing HTTP-only dashboard,
   token submission and password authentication are not encrypted; use
   only a trusted LAN or a secure tunnel. The HA connection itself
   supports HTTPS with normal certificate validation. HTTP sends the
   bearer token in cleartext.
5. The ordinary OpenAcoustic Lab startup command now loads the saved
   configuration, without any HA flags. Use **Test saved connection**
   to check it, or **Disable & forget saved token** to disable HA and
   remove its saved token. This does not revoke the access token in HA
   or delete any separately created legacy token file. Revoke the token
   in HA if it is no longer needed.

If you already launched using the HA flags below, Settings displays the
configured URL and a blank password field. Click Save & test with the
token blank to persist the existing connection. A new token is
required if the origin changes, so an old secret is never silently sent
to a different server. Stored UI settings (including an explicitly
disabled state) take precedence over CLI/environment HA flags on restart.
Use `--ha-config-file` or `OPENACOUSTIC_HA_CONFIG_FILE` for a different
private config file.

### Advanced: legacy command-line configuration

For headless setups, the earlier token-file method remains supported if
there is no saved UI configuration. In the NUC SSH terminal:

```sh
install -d -m 700 ~/.config/opensurround
umask 077
read -rsp 'HA access token: ' HA_TOKEN
```

At the **HA access token:** prompt, paste the token copied from HA and
press Enter. Nothing appears on the screen. Then run:

```sh
echo
printf '%s\n' "$HA_TOKEN" > ~/.config/opensurround/acoustic-ha.token
unset HA_TOKEN
chmod 600 ~/.config/opensurround/acoustic-ha.token
```

Append both options to the **existing** OpenAcoustic startup command,
using your own local HA origin:

```sh
--ha-url http://homeassistant.local:8123 \
--ha-token-file ~/.config/opensurround/acoustic-ha.token
```

Alternatively use the server-side environment variables
`OPENACOUSTIC_HA_URL` and `OPENACOUSTIC_HA_TOKEN_FILE`.
The actual token is never a command-line argument.

### Map speakers and capture metadata

1. Open Channel Calibration and scan DLNA as usual.
2. Select **Find HA players**; explicitly map the relevant WiiM
   `media_player.*` to each DLNA renderer. FL/FR or SL/SR using the same
   renderer share the mapping. Group-master entities are excluded.
3. On every valid sweep the server reads a fresh HA state response before
   starting capture. It stores only the mapped player's audio attributes
   (e.g. volume, mute, sound mode, source) and related audio entities
   matched by the exact entity-ID prefix plus known suffixes (e.g. EQ/PEQ
   preset, RoomFit, channel balance, output mode and pre-gain if exposed).
   Custom renamed entities may not match. Related prefix matches are not
   verified device-registry relationships. Raw HA state timestamps and
   the read time accompany the snapshot, which is HA-reported cached state,
   not necessarily the actual real-time WiiM DSP. It cannot determine
   the physical amplifier knob position. Missing entities remain absent.
4. A HA read failure is recorded as such; it does not prevent an otherwise
   valid sweep. A manual safety confirmation and exact-channel, unchanged
   settings level-check gate still apply. No HA service calls or device
   changes are made, and no unrelated states or credentials are retained.
   Keep the lab and HA endpoint on a trusted network.

## Installation and validation

Update the existing **acoustic-lab** checkout, not the native transport
checkout. Ensure the running service points to that checkout and uses its
existing virtual environment and data directory. Do not initialize a new
data directory, reset the branch, or replace the measurement library.

```sh
git status --short --branch
git pull --ff-only origin feature/acoustic-lab
# Use the same Python interpreter as the existing OpenAcoustic service:
python -m unittest discover -s tests -p 'test_acoustic_channel*.py' -v
python -m compileall -q tools
# Optional UI DOM-contract test (no real browser required):
node tests/test_ha_settings_ui.js
# Restart the existing OpenAcoustic Lab service and refresh the browser.
```

The tests use synthetic signals, a mock microphone/renderer and a mock read-only HA endpoint on loopback.
They never play audio. If the existing pytest suite is installed, also run
`python -m pytest -q tests/test_acoustic*.py`.

Physical acceptance checklist:
- [ ] Existing stereo/sub measurement and library still work after update.
- [ ] Tab opens, discovers the actual WiiM devices and maintains a mapping.
- [ ] At low volume, verify the correct physical speaker individually for
  FL, FR, C, SL, SR: no adjacent speaker or sub output.
- [ ] All before measurements saved at the same test level and position.
- [ ] Repeat isolated FL and compare relative 500–2000 Hz level.
- [ ] Analyze trims and export report; cross-check against the raw curves.
- [ ] Apply modest manual correction and remeasure all five; compare against
  the original front reference; save raw and after reports.
- [ ] Confirm stop/cancel and rejected stale level checks.
- [ ] Record exact source SHA, service version, renderer mapping,
  calibration and pass/fail evidence locally.

Do not describe synthetic tests as physical DLNA/UMIK-1 validation.

## Independent service installation

See [Running alongside OpenSurround](openacoustic-service.md) for a persistent user service and shared microphone ownership.
