"""Explicit, bounded acoustic capture. No microphone audio is retained."""
import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
from acoustic_mic_lock import MicrophoneLease

RATE = 48000
MAX_PROFILE = 65536
HEADER = re.compile(r'Sens Factor\s*=\s*([+-]?\d+(?:\.\d+)?)\s*dB\s*,\s*SERNO:\s*([0-9]+)', re.I)


def parse_profile(text, orientation):
    if orientation not in (0, 90) or type(orientation) is not int:
        raise ValueError("Select 0 or 90 degrees")
    if not isinstance(text, str) or len(text.encode("utf-8")) > MAX_PROFILE:
        raise ValueError("Calibration file too large")
    sensitivity = serial = None
    points = []
    marked_90 = False
    for line in text.lstrip("\ufeff").splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith('"'):
            match = HEADER.search(line)
            if match:
                if serial is not None:
                    raise ValueError("Duplicate sensitivity header")
                sensitivity, serial = float(match[1]), match[2]
            marked_90 |= "90-degree" in line.lower()
            continue
        fields = line.split()
        if len(fields) != 2:
            raise ValueError("Expected frequency and correction in dB")
        f, db = map(float, fields)
        if not math.isfinite(f) or not math.isfinite(db) or not 0 < f <= 100000 or abs(db) > 60:
            raise ValueError("Invalid calibration point")
        if points and f <= points[-1][0]:
            raise ValueError("Frequencies must increase")
        points.append([f, db])
    if len(points) < 10 or len(points) > 5000:
        raise ValueError("Expected 10–5000 calibration points")
    if serial is None or not math.isfinite(sensitivity) or abs(sensitivity) > 60:
        raise ValueError("Missing or invalid miniDSP sensitivity header")
    if marked_90 and orientation != 90:
        raise ValueError("This file is marked 90 degrees")
    return {"serial": serial, "orientation": orientation,
            "sensitivity_factor_db": sensitivity, "points": points,
            "marked_90": marked_90}


def detect():
    devices = []
    for card in Path("/proc/asound").glob("card[0-9]*"):
        try:
            if (card/"usbid").read_text().strip().lower() != "2752:0007":
                continue
            name = (card/"id").read_text().strip()
            if not re.fullmatch(r"[A-Za-z0-9_]+", name):
                continue
            devices.append({"device": "hw:CARD="+name+",DEV=0", "card":name,
                            "model":"UMIK-1", "rate":RATE, "format":"S24_3LE", "channels":2})
        except OSError:
            continue
    return devices


def unpack_pcm(raw):
    if len(raw) % 6:
        raise ValueError("Incomplete stereo PCM frame")
    b = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 2, 3).astype(np.int32)
    v = b[:,:,0] | (b[:,:,1]<<8) | (b[:,:,2]<<16)
    return ((v ^ 0x800000)-0x800000).astype(np.float64)/8388608.0


def dbfs(v):
    return round(20*math.log10(max(float(v), 1e-12)), 2)


def levels(samples):
    if not len(samples):
        raise ValueError("Empty recording")
    peak = np.max(np.abs(samples),axis=0)
    rms = np.sqrt(np.mean(samples*samples,axis=0))
    return [{"peak_dbfs":dbfs(p), "rms_dbfs":dbfs(r),
             "clipped_samples":int(np.count_nonzero(np.abs(samples[:,i])>=0.999999))}
            for i,(p,r) in enumerate(zip(peak,rms))]


class AcousticLab:
    def __init__(self, directory, mic_lock_path=None):
        self.mic_lock_path = mic_lock_path
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        from acoustic_library import MeasurementLibrary
        self.library = MeasurementLibrary(self.directory / 'stereo-runs')
        self.lock = threading.RLock()
        self.active = False
        self.result = None
        self.meter = None
        self.mode = None
        self.stop_event = threading.Event()
        self.process = None
        self.meter_time = None
        self.hold = None

    def profiles(self):
        profiles = []
        for angle in (0,90):
            path = self.directory / f"calibration-{angle}.json"
            if path.exists():
                try:
                    profiles.append(json.loads(path.read_text()))
                except (OSError, ValueError):
                    continue
        return profiles

    def import_profile(self, text, orientation):
        profile = parse_profile(text, orientation)
        with self.lock:
            if self.active:
                raise RuntimeError("Capture in progress")
            if any(p["serial"] != profile["serial"] for p in self.profiles() if p["orientation"] != orientation):
                raise ValueError("Calibration profiles belong to different microphones")
            fd, temp = tempfile.mkstemp(dir=self.directory)
            try:
                with os.fdopen(fd,"w") as f:
                    json.dump(profile,f,allow_nan=False)
                os.replace(temp,self.directory/f"calibration-{orientation}.json")
            finally:
                Path(temp).unlink(missing_ok=True)
        return profile

    def status(self):
        with self.lock:
            return {"devices":detect(), "profiles":self.profiles(), "active":self.active,
                    "meter":self.meter,"result":self.result,"mode":self.mode,
                    "meter_time":self.meter_time}

    def _launch_capture(self, lease, target, args):
        # The worker owns the lease until capture cleanup (including arecord
        # termination and wait) has completed, even when a capture fails.
        def run():
            try:
                target(*args)
            finally:
                with self.lock:
                    lease.close()
                    self.active = False
                    self.mode = None
        try:
            threading.Thread(target=run, daemon=True).start()
        except BaseException:
            lease.close()
            self.active = False
            self.mode = None
            raise

    def start(self, seconds=10, sweep_request=None, playback=None, level_channel=None, channel_calibration=None, spl_request=None):
        if type(seconds) is not int or not 1 <= seconds <= 30:
            raise ValueError("Capture duration must be 1–30 seconds")
        with self.lock:
            if self.active:
                raise RuntimeError("Capture already running")
            devices = detect()
            if len(devices)!=1:
                raise RuntimeError("Connect exactly one supported USB measurement microphone")
            lease = MicrophoneLease(self.mic_lock_path)
            self.active, self.result, self.meter = True, None, None
            self.mode = "level" if level_channel is not None else ("sweep" if sweep_request else ("spl" if spl_request else "capture"))
            self.stop_event.clear()
            self.hold = None
            self.meter_time = None
            self._launch_capture(lease, self.capture, (devices[0]["device"],seconds,sweep_request,playback,level_channel,channel_calibration,spl_request))

    def start_spl(self, seconds, channel, orientation, offset_db, provenance):
        """Passive, finite estimate; never starts audio playback."""
        if type(channel) is not int or channel not in (0, 1):
            raise ValueError("Select microphone hardware channel")
        if type(orientation) is not int or orientation not in (0, 90):
            raise ValueError("Select calibration orientation")
        if type(offset_db) not in (float, int) or not math.isfinite(offset_db) or not 60 <= offset_db <= 180:
            raise ValueError("Enter an explicit SPL offset (60–180 dB)")
        if not isinstance(provenance, str) or not provenance.strip() or len(provenance) > 160:
            raise ValueError("Describe the calibration anchor and capture gain")
        with self.lock:
            profile = next((p for p in self.profiles() if p["orientation"] == orientation), None)
            if profile is None:
                raise ValueError("Import the selected microphone calibration first")
            self.start(seconds, spl_request=(channel, profile, offset_db, provenance.strip()))

    def start_sweep(self, kind, channel, orientation, volume_ack, label='', playback=None, metadata=None, channel_calibration=None):
        from acoustic_library import validate_metadata
        metadata = validate_metadata(metadata)
        from acoustic_session import reference
        reference(kind)
        if not isinstance(label, str) or len(label) > 120:
            raise ValueError('Invalid measurement label')
        if type(channel) is not int or channel not in (0, 1):
            raise ValueError("Select microphone hardware channel")
        if type(orientation) is not int or orientation not in (0, 90):
            raise ValueError("Select calibration orientation")
        if volume_ack is not True:
            raise ValueError("Confirm safe listening volume")
        with self.lock:
            profile = next((p for p in self.profiles() if p["orientation"] == orientation), None)
            if profile is None:
                raise ValueError("Import the selected microphone calibration first")
            self.start(20, (kind, channel, profile, label, metadata), playback,
                       channel_calibration=channel_calibration)

    def capture(self, device, seconds, sweep_request=None, playback=None, level_channel=None, channel_calibration=None, spl_request=None):
        playback_thread = None
        playback_errors = []
        def play_after_capture():
            try:
                playback.play()
            except Exception as exc:
                playback_errors.append(str(exc))
                self.stop_capture()

        # Fixed native format. No browser-controlled command or output path.
        try:
            with tempfile.TemporaryFile() as err:
                p = subprocess.Popen(["arecord","-q","-D",device,"-f","S24_3LE","-r","48000",
                                      "-c","2","-d",str(seconds),"-t","raw"],
                                     stdout=subprocess.PIPE,stderr=err)
                with self.lock:
                    self.process = p
                    if self.stop_event.is_set():
                        p.terminate()
                timer = threading.Timer(seconds+5,p.kill)
                timer.start()
                chunks = []
                try:
                    while True:
                        raw = p.stdout.read(4800*6)
                        if not raw:
                            break
                        chunks.append(raw)
                        if playback and playback_thread is None and len(chunks) >= 20 and not self.stop_event.is_set():
                            playback_thread = threading.Thread(target=play_after_capture, daemon=True)
                            playback_thread.start()
                        with self.lock:
                            self.update_meter(raw)
                    code = p.wait(timeout=2)
                finally:
                    timer.cancel()
                    if p.poll() is None:
                        p.kill()
                        p.wait()
                    p.stdout.close()
                err.seek(0)
                diagnostics = err.read(4096).decode("utf-8","replace")
                if code or diagnostics.strip():
                    raise RuntimeError(diagnostics.strip() or f"arecord exit {code}")
            if playback_thread:
                playback_thread.join(timeout=5)
                if playback_thread.is_alive():
                    raise RuntimeError("Renderer command timed out")
            if playback_errors:
                raise RuntimeError(playback_errors[0])
            if self.stop_event.is_set():
                raise RuntimeError("Capture cancelled")
            samples = unpack_pcm(b"".join(chunks))
            if len(samples) != seconds*RATE:
                raise RuntimeError("Unexpected capture length")
            result = {"state":"completed","seconds":seconds,"frames":len(samples),
                      "channels":levels(samples),"finished":time.time(),
                      "units":"dBFS (not calibrated SPL)"}
            if spl_request is not None:
                from acoustic_spl import measure_spl
                from acoustic_channels import profile_identity
                channel, profile, offset_db, provenance = spl_request
                result["spl"] = measure_spl(samples[:, channel], profile, offset_db)
                result["spl"].update({"calibration_sha256": profile_identity(profile),
                                      "orientation": profile["orientation"],
                                      "channel": channel, "provenance": provenance,
                                      "capture_device": {"alsa": device, "rate": RATE, "format": "S24_3LE"},
                                      "validation": "operator-supplied offset; not independently validated"})
            if channel_calibration is not None:
                result["channel_calibration"] = channel_calibration
            if level_channel is not None:
                from acoustic_playback import evaluate_level
                result["level"] = evaluate_level(samples[:,level_channel])
                result["level"]["microphone_channels"] = [evaluate_level(samples[:,i]) for i in range(samples.shape[1])]
                if playback:
                    result["level"]["signal"] = playback.signal_stats
            if sweep_request:
                from acoustic_session import analyze_capture
                kind, channel, profile, label, metadata = sweep_request
                response = analyze_capture(samples, kind, channel, profile, playback.peak_dbfs if playback else -30)
                if playback:
                    response["signal"] = playback.signal_stats
                if channel_calibration is not None:
                    from acoustic_channels import profile_identity
                    response["channel_calibration"] = channel_calibration
                    response["calibration_sha256"] = profile_identity(profile)
                    response["capture_device"] = {"alsa":device,"rate":RATE,"format":"S24_3LE"}
                result["response"] = self.library.save(response, label, metadata)
        except Exception as exc:
            result = {"state":"failed","error":str(exc),"finished":time.time()}
        finally:
            if playback:
                try:
                    playback.close()
                except Exception as exc:
                    result = {"state":"failed","error":str(exc),"finished":time.time()}
            with self.lock:
                self.process = None
                self.result = result

    def stop_capture(self):
        with self.lock:
            self.stop_event.set()
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()

    def update_meter(self, raw):
        reading = levels(unpack_pcm(raw))
        now = time.monotonic()
        if self.hold is None:
            self.hold = [(m["peak_dbfs"],now) for m in reading]
        for i,m in enumerate(reading):
            old, stamp = self.hold[i]
            if m["peak_dbfs"] >= old or now-stamp >= 1.5:
                self.hold[i] = (m["peak_dbfs"],now)
            m["hold_dbfs"] = self.hold[i][0]
        self.meter = reading
        self.meter_time = time.time()

    def meter_status(self):
        with self.lock:
            return {"active":self.active,"mode":self.mode,"meter":self.meter,
                    "meter_time":self.meter_time,"result":self.result}

    def start_monitor(self):
        with self.lock:
            if self.active:
                raise RuntimeError("Capture already running")
            devices = detect()
            if len(devices)!=1:
                raise RuntimeError("Connect exactly one supported USB measurement microphone")
            lease = MicrophoneLease(self.mic_lock_path)
            self.active, self.mode, self.meter = True, "monitor", None
            self.hold = self.meter_time = None
            self.stop_event.clear()
            self._launch_capture(lease, self.monitor_capture, (devices[0]["device"],))

    def stop_monitor(self):
        with self.lock:
            if self.mode != "monitor":
                return
            self.stop_event.set()
            if self.process is not None and self.process.poll() is None:
                self.process.terminate()

    def monitor_capture(self, device):
        # Hard five-minute limit even if the browser disappears.
        error = None
        try:
            with tempfile.TemporaryFile() as err:
                p = subprocess.Popen(["arecord","-q","-D",device,"-f","S24_3LE",
                     "-r","48000","-c","2","-d","300","-t","raw"],
                     stdout=subprocess.PIPE,stderr=err)
                with self.lock:
                    self.process = p
                    if self.stop_event.is_set():
                        p.terminate()
                timer = threading.Timer(305,p.kill)
                timer.start()
                try:
                    while not self.stop_event.is_set():
                        raw = p.stdout.read(4800*6)
                        if not raw:
                            break
                        with self.lock:
                            self.update_meter(raw)
                    code = p.wait(timeout=3)
                    err.seek(0)
                    diagnostic = err.read(4096).decode("utf-8","replace").strip()
                    if not self.stop_event.is_set() and (code or diagnostic):
                        raise RuntimeError(diagnostic or f"arecord exit {code}")
                finally:
                    timer.cancel()
                    if p.poll() is None:
                        p.kill()
                        p.wait()
                    p.stdout.close()
        except Exception as exc:
            error = str(exc)
        finally:
            with self.lock:
                self.process = None
                if error:
                    self.result = {"state":"failed","error":error,"finished":time.time()}

