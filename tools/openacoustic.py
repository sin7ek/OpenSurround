#!/usr/bin/env python3
"""OpenAcoustic Lab standalone local measurement server."""
import argparse
import threading
import time
import hmac
import secrets
import base64
import os
import json
import subprocess
import traceback
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from acoustic_lab import AcousticLab
from acoustic_ha import HASettings
from acoustic_channels import (analyze_channels, channel_context, library_metadata,
                               renderer_identity, profile_identity)

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8099)
    p.add_argument("--password-file", type=Path)
    p.add_argument("--data-dir", type=Path, default=Path.home()/".local/share/opensurround/acoustic")
    p.add_argument("--ha-url", default=os.environ.get("OPENACOUSTIC_HA_URL", ""))
    p.add_argument("--ha-token-file", type=Path, default=os.environ.get("OPENACOUSTIC_HA_TOKEN_FILE"))
    p.add_argument("--ha-config-file", type=Path, default=os.environ.get(
        "OPENACOUSTIC_HA_CONFIG_FILE", str(Path.home()/".config/opensurround/acoustic-ha.json")))
    a = p.parse_args()
    ha_settings = HASettings(a.ha_config_file, a.ha_url, a.ha_token_file)
    a.enable_tests = True
    acoustic = AcousticLab(a.data_dir)
    dlna_devices = {}
    dlna_lock = threading.RLock()
    level_pass = {}
    password = os.environ.get("OWS_DASHBOARD_PASSWORD", "")
    if a.password_file:
        try:
            with a.password_file.open("r", encoding="utf-8") as secret:
                if os.fstat(secret.fileno()).st_mode & 0o077:
                    p.error("Password file must not be accessible to group or other users")
                password = secret.read(4097).rstrip("\n")
                if len(password) > 4096:
                    p.error("Password file too large")
        except OSError as exc:
            p.error(f"Cannot read password file: {exc}")
    import ipaddress
    if a.enable_tests and a.host != "localhost":
        try:
            address = ipaddress.IPv4Address(a.host)
        except ValueError:
            p.error("Test controls require an explicit local IPv4 bind address")
        if not (address.is_loopback or any(address in ipaddress.IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))):
            p.error("Test controls require loopback or a private LAN address")
    allowed_hosts = {f"{a.host}:{a.port}"}
    if a.host in ("127.0.0.1", "localhost"):
        allowed_hosts.update((f"127.0.0.1:{a.port}", f"localhost:{a.port}"))
    allowed_origins = {"http://" + host for host in allowed_hosts}
    if a.enable_tests and len(password) < 16:
        p.error("Set a dashboard password of at least 16 characters")
    expected = "Basic " + base64.b64encode(("ows:" + password).encode()).decode()
    token = secrets.token_urlsafe(32)
    HTML = Path(__file__).with_name("openacoustic.html").read_bytes()
    CHANNEL_JS = Path(__file__).with_name("channel-calibration.js").read_bytes()
    HA_SETTINGS_JS = Path(__file__).with_name("ha-settings.js").read_bytes()
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(40)

        def authorized(self):
            if a.enable_tests and self.headers.get("Host") not in allowed_hosts:
                self.send_error(403)
                return False
            if not a.enable_tests or hmac.compare_digest(self.headers.get("Authorization", "").encode(), expected.encode()):
                return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="OpenAcoustic Lab"')
            self.end_headers()
            return False

        def reply_json(self, data, status=200):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self.authorized():
                return
            if self.headers.get("Origin") not in allowed_origins:
                self.reply_json({"error": "Invalid origin"}, 403)
                return
            if not a.enable_tests or not hmac.compare_digest(self.headers.get("X-OWS-Token", "").encode(), token.encode()):
                self.reply_json({"error": "Test controls disabled or invalid token"}, 403)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= (150000 if self.path == "/api/acoustic/import" else 8192):
                    raise ValueError("Invalid request length")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Invalid request")
                if self.path in ("/api/acoustic/ha/settings", "/api/acoustic/ha/test",
                                 "/api/acoustic/ha/disable", "/api/acoustic/ha/players"):
                    with dlna_lock:
                        if acoustic.active:
                            raise RuntimeError("Wait until capture completes")
                        if self.path.endswith("/settings"):
                            if set(data)!={"url","token"}:
                                raise ValueError("Enter the HA URL and optional replacement token")
                            result=ha_settings.save(data["url"],data["token"])
                            level_pass.clear()
                        elif self.path.endswith("/disable"):
                            result=ha_settings.disable()
                            level_pass.clear()
                        elif self.path.endswith("/test"):
                            result=ha_settings.test()
                        else:
                            if ha_settings.client is None:
                                raise ValueError("Home Assistant is not configured on this server")
                            result={"players":ha_settings.client.players()}
                        self.reply_json(result)
                    return
                if self.path == "/api/acoustic/channels":
                    before, after = data.get("before"), data.get("after", [])
                    if not isinstance(before, list) or len(before) != 5 or not isinstance(after, list) or len(after) not in (0,5):
                        raise ValueError("Select five before and optionally five after measurements")
                    self.reply_json(analyze_channels([acoustic.library.read(i) for i in before],
                                                    [acoustic.library.read(i) for i in after],
                                                    data.get("low", 100), data.get("high", 4000),
                                                    data.get("optimize", True) is True))
                    return
                if self.path == "/api/acoustic/spatial":
                    from acoustic_stereo import spatial_analysis
                    ids = data.get("ids")
                    if not isinstance(ids, list) or not 2 <= len(ids) <= 6:
                        raise ValueError("Select two to six position measurements")
                    self.reply_json(spatial_analysis([acoustic.library.read(i) for i in ids], data.get("low"), data.get("high"), data.get("lift"), data.get("optimize") is True, strategy=data.get("strategy","strict"), mlp_id=data.get("mlp_id"), mlp_weight=data.get("mlp_weight",60), tolerance=data.get("tolerance",.5), profiles=data.get("profiles")))
                    return
                if self.path == "/api/acoustic/stereo":
                    from acoustic_stereo import stereo_diagnostics
                    ids = data.get("ids")
                    if not isinstance(ids, list) or not 2 <= len(ids) <= 3:
                        raise ValueError("Select two or three stereo measurements")
                    self.reply_json(stereo_diagnostics([acoustic.library.read(i) for i in ids], data.get("low"), data.get("high"), data.get("lift"), data.get("optimize") is True))
                    return
                if self.path == "/api/acoustic/optimize":
                    from acoustic_stereo import analyze_candidates
                    ids = data.get("ids")
                    if not isinstance(ids, list) or not 1 <= len(ids) <= 6:
                        raise ValueError("Select one to six measurements")
                    self.reply_json(analyze_candidates([acoustic.library.read(i) for i in ids], data.get("reference"), data.get("low"), data.get("high"), data.get("lift"), data.get("optimize") is True))
                    return
                if self.path in ("/api/acoustic/trash", "/api/acoustic/restore"):
                    with dlna_lock:
                        if acoustic.active:
                            raise RuntimeError("Wait until capture completes")
                        if self.path.endswith("/trash"):
                            acoustic.library.trash(data.get("id"))
                            with acoustic.lock:
                                if (acoustic.result or {}).get("response", {}).get("id") == data.get("id"):
                                    acoustic.result = None
                        else:
                            acoustic.library.restore(data.get("id"))
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/metadata":
                    with dlna_lock:
                        result = acoustic.library.set_metadata(data.get("id"), data.get("metadata"))
                    self.reply_json(result)
                    return
                if self.path == "/api/acoustic/protect":
                    with dlna_lock:
                        result = acoustic.library.protect(data.get("id"), data.get("protected"))
                    self.reply_json(result)
                    return
                if self.path == "/api/acoustic/rename":
                    with dlna_lock:
                        result = acoustic.library.rename(data.get("id"), data.get("label"))
                    self.reply_json(result)
                    return
                if self.path == "/api/acoustic/import":
                    with dlna_lock:
                        level_pass.clear()
                        self.reply_json(acoustic.import_profile(data.get("text"), data.get("orientation")))
                    return
                if self.path == "/api/acoustic/stop":
                    acoustic.stop_monitor()
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/monitor":
                    with dlna_lock:
                        level_pass.clear()
                        acoustic.start_monitor()
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/discover":
                    from acoustic_dlna import discover, interfaces
                    import secrets
                    with dlna_lock:
                        if acoustic.active:
                            raise RuntimeError("Stop capture first")
                        if data.get("ip") not in {i["ip"] for i in interfaces()}:
                            raise ValueError("Select an active local network interface")
                        devices = discover(data["ip"])
                        dlna_devices.clear()
                        level_pass.clear()
                        for device in devices:
                            key = secrets.token_hex(12)
                            dlna_devices[key] = (data["ip"],device)
                        self.reply_json({"devices":[{"id":k,"name":v[1]["name"],"peer":v[1]["peer"],"identity":renderer_identity(v[1])} for k,v in dlna_devices.items()]})
                    return
                if self.path == "/api/acoustic/cancel":
                    with dlna_lock:
                        level_pass.clear()
                        acoustic.stop_capture()
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/level":
                    from acoustic_playback import Playback
                    with dlna_lock:
                        key = data.get("renderer")
                        channel = data.get("channel")
                        kind = data.get("kind")
                        if key not in dlna_devices or type(channel) is not int or channel not in (0,1) or data.get("volume_ack") is not True:
                            raise ValueError("Select renderer, microphone channel and confirm safe volume")
                        ip, device = dlna_devices[key]
                        peak = data.get("peak_dbfs", -12)
                        raw_context = data.get("channel_calibration")
                        ctx = None
                        if raw_context is not None:
                            ctx = channel_context(raw_context, device, kind, peak)
                            profile = next((p for p in acoustic.profiles() if p["orientation"] == ctx["orientation"]), None)
                            if profile is None:
                                raise ValueError("Import the selected microphone calibration first")
                            ctx["level_profile_sha256"] = profile_identity(profile)
                        playback = Playback(ip,device,kind,level=True,peak_dbfs=peak)
                        level_pass.clear()
                        acoustic.start(20,playback=playback,level_channel=channel,channel_calibration=ctx)
                        level_pass.update(key=key,channel=channel,kind=kind,context=ctx)
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/sweep":
                    with dlna_lock:
                        playback = None
                        ctx = None
                        metadata = data.get("metadata")
                        key = data.get("renderer")
                        raw_context = data.get("channel_calibration")
                        if raw_context is not None and not key:
                            raise ValueError("Channel calibration requires discovered DLNA renderer")
                        if key:
                            from acoustic_playback import Playback
                            if key not in dlna_devices:
                                raise ValueError("Scan and select renderer again")
                            ip,device = dlna_devices[key]
                            if raw_context is not None:
                                ctx = channel_context(raw_context, device, data.get("kind"), data.get("peak_dbfs"))
                                if ctx["orientation"] != data.get("orientation"):
                                    raise ValueError("Calibration orientation changed")
                                profile = next((p for p in acoustic.profiles() if p["orientation"] == ctx["orientation"]), None)
                                if profile is None:
                                    raise ValueError("Import the selected microphone calibration first")
                                ctx["level_profile_sha256"] = profile_identity(profile)
                            result = acoustic.result or {}
                            if acoustic.active:
                                raise RuntimeError("Capture already running")
                            if result.get("state") == "failed":
                                level_pass.clear()
                            identity = {"key":key,"channel":data.get("channel"),"kind":data.get("kind"),"context":ctx}
                            matching = all(level_pass.get(k)==v for k,v in identity.items())
                            if (result.get("level",{}).get("state") in ("ready","acceptable")
                                    and matching and result.get("channel_calibration") == ctx):
                                level_pass["validated"] = result
                            verified = level_pass.get("validated", {})
                            if (not matching or verified.get("level",{}).get("state") not in ("ready","acceptable")
                                    or time.time()-verified.get("finished",0)>300
                                    or (level_pass.get("used") and (ctx is not None or data.get("reuse_level") is not True))):
                                raise ValueError("Complete a new acceptable or green level check for this exact channel and settings first")
                            peak = verified["level"]["signal"]["requested_peak_dbfs"]
                            # Sweep peak remains capped at -12 dBFS, at least 6 dB below noise.
                            sweep_peak = max(-30, min(-12, peak-6))
                            if sweep_peak not in (-30,-24,-21,-18,-15,-12):
                                sweep_peak = -30
                            playback = Playback(ip,device,data.get("kind"),peak_dbfs=sweep_peak)
                            if ctx is not None:
                                ctx = dict(ctx, level_check={k:verified["level"][k] for k in
                                           ("state","rms_dbfs","peak_dbfs","estimated_snr_db",
                                            "noise_corrected_rms_dbfs","background_dbfs","stability_db")},
                                           level_check_finished=verified["finished"])
                                # HA is optional; failed reads are recorded but never block
                                # an otherwise valid measurement. No device writes.
                                if ctx.get("ha_entity"):
                                    try:
                                        ctx["home_assistant"] = (ha_settings.client.snapshot(ctx["ha_entity"]) if ha_settings.client else
                                            {"status":"not_configured","entity_id":ctx["ha_entity"],"retrieved_at":time.time()})
                                    except RuntimeError:
                                        ctx["home_assistant"] = {"status":"read_failed","entity_id":ctx["ha_entity"],
                                                                    "retrieved_at":time.time()}
                                if ctx.get("home_assistant", {}).get("status") == "reported":
                                    ctx["settings_source"] = ("operator-and-home-assistant-reported" if
                                        ctx["settings_source"] == "operator-reported" else "home-assistant-reported")
                                metadata = library_metadata(ctx)
                        acoustic.start_sweep(data.get("kind"), data.get("channel"),
                                             data.get("orientation"), data.get("volume_ack"), data.get("label",""),
                                             playback,metadata,channel_calibration=ctx)
                        if key and ctx is None and data.get("reuse_level") is True:
                            level_pass["used"] = True
                        else:
                            level_pass.clear()
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/spl":
                    with dlna_lock:
                        acoustic.start_spl(data.get("seconds"), data.get("channel"),
                                           data.get("orientation"), data.get("offset_db"),
                                           data.get("provenance"))
                        level_pass.clear()
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/capture":
                    with dlna_lock:
                        level_pass.clear()
                        acoustic.start(data.get("seconds",10))
                    self.reply_json({"accepted":True})
                    return
                self.reply_json({"error":"Unknown action"},404)
            except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
                self.reply_json({"error":str(exc)},409)
            except Exception as exc:
                traceback.print_exc()
                self.reply_json({"error":f"Backend error ({type(exc).__name__}): {exc}"},500)

        def do_GET(self):
            if not self.authorized():
                return
            if self.path == "/":
                body, mime = HTML, "text/html; charset=utf-8"
            elif self.path == "/channel-calibration.js":
                body, mime = CHANNEL_JS, "text/javascript; charset=utf-8"
            elif self.path == "/ha-settings.js":
                body, mime = HA_SETTINGS_JS, "text/javascript; charset=utf-8"
            elif self.path == "/api/acoustic/ha/settings":
                with dlna_lock:
                    self.reply_json(ha_settings.status())
                return
            elif self.path == "/api/acoustic/trash":
                self.reply_json(acoustic.library.trashed())
                return
            elif self.path in tuple("/api/acoustic/sweep/"+k+".wav" for k in ("left","right","sub","combined")):
                from acoustic_session import sweep_wav
                body, mime = sweep_wav(self.path.rsplit("/",1)[1][:-4]), "audio/wav"
            elif self.path == "/api/acoustic/library":
                self.reply_json(acoustic.library.list())
                return
            elif self.path.startswith("/api/acoustic/library/"):
                try:
                    parts = self.path.split("/")
                    if len(parts) == 5:
                        self.reply_json(acoustic.library.read(parts[4]))
                        return
                    if len(parts) != 6 or parts[5] != "text":
                        raise ValueError("Invalid export")
                    body, mime = acoustic.library.text_export(parts[4]).encode(), "text/plain; charset=utf-8"
                except (ValueError, OSError):
                    self.send_error(404)
                    return
            elif self.path == "/api/acoustic/meter":
                self.reply_json(acoustic.meter_status())
                return
            elif self.path == "/api/status":
                from acoustic_dlna import interfaces
                data = acoustic.status()
                ha_status=ha_settings.status()
                data["ha_enabled"] = ha_status["enabled"]
                data["ha_origin"] = ha_status["url"]
                data["ha_revision"] = ha_status["revision"]
                try:
                    data["interfaces"] = interfaces()
                except (OSError, ValueError, subprocess.SubprocessError):
                    data["interfaces"] = []
                self.reply_json({"token":token,"acoustic":data,"count":len(acoustic.library.list())})
                return
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    print(f"OpenAcoustic Lab: http://{a.host}:{a.port}", flush=True)
    with ThreadingHTTPServer((a.host,a.port),Handler) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            acoustic.stop_capture()
            acoustic.stop_monitor()

if __name__ == "__main__":
    main()

