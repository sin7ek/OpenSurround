"""Experimental relative timing using repeated matched-filter probes."""
import csv
import io
import json
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from uuid import uuid4

import numpy as np
from opensurround.sync_signal import RATE, CHANNELS, NAMES, SLOT, CYCLE, VERSION, probe, PEAK_LEVELS, MAX_CYCLES, LEVEL_SLOT, LEVEL_CYCLE, level_noise
from acoustic_lab import detect, unpack_pcm
from engine_client import engine_request
from system_energy import read_live, test_energy

def correlate(signal, template):
    n = len(signal)+len(template)-1
    fft_size = 1 << (n-1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(signal,fft_size)*np.conj(np.fft.rfft(template,fft_size)),fft_size)
    count = len(signal)-len(template)+1
    energy = np.concatenate(([0.],np.cumsum(signal*signal)))
    window_energy = np.maximum(energy[len(template):]-energy[:-len(template)],1e-20)
    return np.abs(corr[:count])/np.sqrt(window_energy*np.sum(template*template))

def analyse(samples, cycles, mic_channel):
    signal = samples if samples.ndim == 1 else samples[:,mic_channel]
    signal = signal.astype(np.float64,copy=False)
    if np.max(np.abs(signal)) >= .999999:
        raise ValueError("Microphone clipped; lower playback level")
    # Normalize each matched-filter window. Anchor the first FL probe in
    # a bounded initial window; later cycles cannot be mistaken for cycle 1.
    anchor_signal = signal[:6*RATE]
    template = probe(0).astype(float)/32768
    scores = correlate(anchor_signal,template)
    anchor = int(np.argmax(scores))
    if scores[anchor] < .15:
        raise ValueError("FL reference not detected with sufficient correlation")
    observations = []
    background_power = float(np.mean(signal[:RATE]**2))
    background_power = max(background_power,1e-20)
    radius = int(.35*RATE)
    for cycle in range(cycles):
        for slot, channel in enumerate(CHANNELS):
            expected = anchor + cycle*CYCLE + slot*SLOT
            x = probe(channel).astype(float)/32768
            lo = max(0,expected-radius)
            hi = min(len(signal),expected+radius+len(x))
            row = {"cycle":cycle+1,"channel":NAMES[channel],"sample":None,
                   "correlation":None,"relative_ms":None,"probe_rms_dbfs":None,"probe_peak_dbfs":None,"estimated_snr_db":None,"signal_rms_dbfs":None,"peak_margin_db":None,"quality": "missing"}
            if hi-lo >= len(x):
                c = correlate(signal[lo:hi],x)
                k = int(np.argmax(c))
                score = float(c[k])
                row["correlation"] = round(score,4)
                # Exclude the main correlation lobe when searching for competing arrivals.
                guard = int(.003*RATE)
                competitor = max(float(np.max(c[:max(0,k-guard)],initial=0)),float(np.max(c[k+guard:],initial=0)),1e-12)
                margin = 20*np.log10(max(score,1e-12)/competitor)
                row["peak_margin_db"] = round(float(margin),2)
                if score >= .15 and k not in (0,len(c)-1):
                    row["sample"] = lo+k
                    window = signal[lo+k:lo+k+len(x)]
                    row["probe_rms_dbfs"] = round(float(20*np.log10(max(np.sqrt(np.mean(window*window)),1e-12))),2)
                    row["probe_peak_dbfs"] = round(float(20*np.log10(max(np.max(np.abs(window)),1e-12))),2)
                    power = float(np.mean(window**2)) - background_power
                    snr = 10*np.log10(power/background_power) if power > 0 else None
                    row["signal_rms_dbfs"] = round(float(10*np.log10(power)),2) if power > 0 else None
                    row["estimated_snr_db"] = round(float(snr),2) if snr is not None else None
                    row["quality"] = "good" if score >= .25 and margin >= 3 and snr is not None and snr >= 6 else "low_confidence"
            observations.append(row)
    for cycle in range(1,cycles+1):
        rows = [r for r in observations if r["cycle"]==cycle]
        ref = rows[0]["sample"]
        for slot,row in enumerate(rows):
            if ref is not None and row["sample"] is not None:
                row["relative_ms"] = round((row["sample"]-ref-slot*SLOT)*1000/RATE,4)
    summary = []
    for channel in CHANNELS:
        rows = [r for r in observations if r["channel"]==NAMES[channel]]
        values = [r["relative_ms"] for r in rows if r["relative_ms"] is not None]
        rms = [r["probe_rms_dbfs"] for r in rows if r["probe_rms_dbfs"] is not None]
        valid_rows = [r for r in rows if r["relative_ms"] is not None]
        drift = float(np.polyfit([(r["cycle"]-1)*CYCLE/RATE/60 for r in valid_rows],values,1)[0]) if len(values)>=3 else None
        snrs = [r["estimated_snr_db"] for r in rows if r["estimated_snr_db"] is not None]
        summary.append({"drift_ms_per_min":round(drift,4) if drift is not None else None,"good":sum(r["quality"]=="good" for r in valid_rows),"estimated_snr_db":round(float(np.median(snrs)),2) if snrs else None,"probe_rms_dbfs":round(float(np.median(rms)),2) if rms else None,"channel":NAMES[channel],"valid":len(values),"expected":cycles,
            "median_ms":round(float(np.median(values)),4) if values else None,
            "jitter_ms":round(float(np.std(values,ddof=1)),4) if len(values)>1 else None,
            "range_ms":round(max(values)-min(values),4) if values else None})
    pairwise = []
    for i,a in enumerate(CHANNELS):
        for b in CHANNELS[i+1:]:
            values = []
            for cycle in range(1,cycles+1):
                rows = {r["channel"]:r for r in observations if r["cycle"]==cycle}
                x,y = rows[NAMES[a]],rows[NAMES[b]]
                if x["sample"] is not None and y["sample"] is not None:
                    values.append((y["sample"]-x["sample"]-(CHANNELS.index(b)-i)*SLOT)*1000/RATE)
            pairwise.append({"reference":NAMES[a],"channel":NAMES[b],"valid":len(values),"median_ms":round(float(np.median(values)),4) if values else None,"sd_ms":round(float(np.std(values,ddof=1)),4) if len(values)>1 else None})
    return {"observations":observations,"summary":summary,"pairwise":pairwise,
            "quality_pass":all(r["good"]==cycles for r in summary),
            "complete":all(r["valid"]==cycles for r in summary),
            "reference":"FL within each cycle",
            "method":"strongest normalized correlation; not guaranteed direct arrival"}

class SyncLab:
    def __init__(self, acoustic, socket, directory):
        self.acoustic = acoustic
        self.socket = socket
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700,parents=True,exist_ok=True)
        self.lock = threading.RLock()
        self.active = False
        self.stage = "idle"
        self.result = None
        self.cancel = threading.Event()

    def status(self):
        with self.lock:
            history = sorted(self.directory.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)[:20]
            return {"active":self.active,"stage":self.stage,"result":self.result,
                    "history":[p.stem for p in history]}

    def start(self, cycles, mic_channel, level="legacy", purpose="timing", fit_channel=None, fit_phase="unlabelled", fit_endpoint=None, fit_mode="left", broadband_ack=False, render_mode="prerender", pacing="legacy"):
        if render_mode not in ("prerender","live","buffered") or pacing not in ("legacy","anchored"):
            raise ValueError("Invalid timing experiment")
        if render_mode=="buffered" and pacing!="anchored":
            raise ValueError("Buffered pipeline requires fixed timeline")
        if fit_phase not in ("unlabelled","before_reboot","after_reboot"):
            raise ValueError("Invalid reboot phase")
        if purpose=="fit" and (type(fit_channel) is not int or fit_channel not in CHANNELS or type(cycles) is not int or not 5<=cycles<=MAX_CYCLES):
            raise ValueError("Select non-LFE channel and 5–20 cycles")
        if purpose not in ("timing","level","fit","stereo_fit"):
            raise ValueError("Invalid measurement purpose")
        if purpose == "level":
            cycles = 3
        if not isinstance(level,str) or level not in PEAK_LEVELS:
            raise ValueError("Invalid probe level")
        if type(cycles) is not int or not 2 <= cycles <= MAX_CYCLES:
            raise ValueError("Choose 2–20 cycles")
        if type(mic_channel) is not int or mic_channel not in (0,1):
            raise ValueError("Choose microphone capture channel 1 or 2")
        with self.lock, self.acoustic.lock:
            if self.active or self.acoustic.active:
                raise RuntimeError("Stop existing acoustic capture first")
            devices = detect()
            if len(devices)!=1:
                raise RuntimeError("Connect one supported microphone")
            engine = engine_request(self.socket)
            if engine.get("active"):
                raise RuntimeError("Stop playback first")
            mapped = [ch for ep in engine["endpoints"] if ep["connected"] for ch in ep["channels"]]
            pair=None
            if purpose=="stereo_fit":
                from opensurround.sync_signal import stereo_schedule
                selected=[ep for ep in engine["endpoints"] if ep["client_id"]==fit_endpoint and ep["connected"]]
                if len(selected)!=1 or len(selected[0]["channels"])!=2 or cycles<5:
                    raise ValueError("Select an online stereo endpoint and 5–20 cycles")
                pair=selected[0]["channels"]
                required=tuple(ch for ch,_ in stereo_schedule(pair,fit_mode))
                if 3 in required and broadband_ack is not True:
                    raise ValueError("Disconnect LFE subwoofer and confirm full-range output")
            else:
                required = (fit_channel,) if purpose=="fit" else CHANNELS
            if any(mapped.count(ch)!=1 for ch in required):
                raise RuntimeError("All seven non-LFE channels must be uniquely routed and online")
            self.active = self.acoustic.active = True
            self.acoustic.mode = "sync"
            self.acoustic.meter = self.acoustic.hold = None
            self.cancel.clear()
            self.stage = "preparing"
            self.result = None
            threading.Thread(target=self.run,args=(devices[0]["device"],cycles,mic_channel,engine,level,purpose,fit_channel,fit_phase,fit_endpoint,fit_mode,pair,broadband_ack,render_mode,pacing),daemon=True).start()

    def stop(self):
        self.cancel.set()

    def run(self, device, cycles, mic_channel, before, level, purpose, fit_channel, fit_phase, fit_endpoint, fit_mode, pair, broadband_ack, render_mode, pacing):
        run_id = uuid4().hex
        energy_before = read_live()
        result = {"id":run_id,"started":time.time(),"cycles":cycles,"mic_channel":mic_channel+1,
                  "analysis_version":3,"purpose":purpose,"probe_level":level,"probe_peak_dbfs":round(20*np.log10(PEAK_LEVELS[level]/32767),2),"probe_version":VERSION,"rate":RATE,"engine_before":before,
                  "state":"failed","render_mode":render_mode,"pacing":pacing}
        if purpose=="fit":
            result.update(fit_channel=fit_channel,fit_phase=fit_phase,fit_client_id=next(ep["client_id"] for ep in before["endpoints"] if fit_channel in ep["channels"] and ep["connected"]))
        if purpose=="stereo_fit":
            result.update(analysis_version=4,fit_client_id=fit_endpoint,fit_pair=pair,fit_mode=fit_mode,fit_phase=fit_phase)
        owned = None
        p = None
        timer = None
        try:
            duration = cycles*(21 if purpose == 'level' else 3 if purpose in ('fit','stereo_fit') else 7)+12
            with tempfile.TemporaryFile() as err:
                p = subprocess.Popen(["arecord","-q","-D",device,"-f","S24_3LE","-r","48000",
                    "-c","2","-d",str(duration),"-t","raw"],stdout=subprocess.PIPE,stderr=err)
                timer = threading.Timer(duration+5,p.kill)
                timer.start()
                # Keep only the selected microphone channel, bounded by duration.
                samples = np.empty(duration*RATE,dtype=np.float32)
                frames = 0
                self.stage = "recording background"
                while True:
                    if self.cancel.is_set():
                        raise RuntimeError("Measurement cancelled")
                    raw = p.stdout.read(4800*6)
                    if not raw:
                        break
                    block = unpack_pcm(raw)[:,mic_channel]
                    if frames+len(block)>len(samples):
                        raise RuntimeError("Capture exceeded expected length")
                    samples[frames:frames+len(block)] = block
                    frames += len(block)
                    with self.acoustic.lock:
                        self.acoustic.update_meter(raw)
                    if owned is None and frames >= RATE:
                        mode = "level" if purpose == "level" else "stereo_fit" if purpose=="stereo_fit" else "fit" if purpose=="fit" else "sync"
                        response = engine_request(self.socket,"start",cycles=cycles,mode=mode,level=level,channel=fit_channel if purpose=="fit" else None,endpoint=fit_endpoint,fit_mode=fit_mode,broadband_ack=broadband_ack,render_mode=render_mode,pacing=pacing)
                        owned = response["started"]
                        if response.get("test",{}).get("mode")!=mode or response.get("test",{}).get("level")!=level:
                            raise RuntimeError("Engine update required")
                        result["engine_start"] = response
                        self.stage = "recording probes"
                code = p.wait(timeout=3)
                err.seek(0)
                diagnostic = err.read(4096).decode("utf-8","replace").strip()
                if code or diagnostic:
                    raise RuntimeError(diagnostic or f"arecord exit {code}")
            if frames != duration*RATE or owned is None:
                raise RuntimeError("Incomplete recording")
            after = engine_request(self.socket)
            result["engine_after"] = after
            if after["started"]!=owned or after["active"] or (after.get("result") or {}).get("state")!="completed":
                raise RuntimeError("Engine did not complete the matching playback")
            try:
                trace=engine_request(self.socket,"timing",started=owned,offset=0)
                total=trace["total"]
                if type(total) is not int or not 0<=total<=60000:
                    raise ValueError("Invalid trace length")
                while len(trace["chunks"])<total:
                    part=engine_request(self.socket,"timing",started=owned,offset=len(trace["chunks"]))
                    if part["total"]!=total or not part["chunks"]:
                        raise ValueError("Trace changed during retrieval")
                    trace["chunks"].extend(part["chunks"])
                result["server_timing"]=trace
            except (OSError,ValueError,RuntimeError,KeyError) as exc:
                result["server_timing_error"]=str(exc)
            prior = {ep["client_id"]:ep for ep in before["endpoints"]}
            finished = after["result"]["finished"]
            changes = []
            for ep in after["endpoints"]:
                if purpose in ("fit","stereo_fit") and ep["client_id"]!=result["fit_client_id"]:
                    continue
                old = prior[ep["client_id"]]
                dc = ep["disconnects"]-old["disconnects"]
                cc = ep["connects"]-old["connects"]
                if dc or cc:
                    post = (dc in (0,1) and cc in (0,1)
                            and (not dc or (ep.get("last_disconnected") or 0)>finished)
                            and (not cc or (ep.get("last_connected") or 0)>finished))
                    changes.append({"player":ep["player"],"disconnects":dc,"connects":cc,
                                    "post_playback":post})
            result["connection_changes"] = changes
            if any(not c["post_playback"] for c in changes):
                raise RuntimeError("Endpoint connection changed during playback")
            if changes:
                result["warning"] = "Endpoint connection changes after playback; inspect stream shutdown"
            self.stage = "analysing"
            result["background_dbfs"] = round(float(20*np.log10(max(np.sqrt(np.mean(samples[:RATE]**2)),1e-12))),2)
            if purpose=="stereo_fit":
                from devicefit_acoustic import analyse_stereo
                result.update(analyse_stereo(samples,cycles,pair,fit_mode,level))
            elif purpose=="fit":
                result["analysis_version"]=4
                from devicefit_acoustic import analyse_fit
                result.update(analyse_fit(samples,cycles,fit_channel,level))
            else:
                result.update(analyse_levels(samples,cycles,level) if purpose == "level" else analyse(samples,cycles,mic_channel))
            if "server_timing" in result:
                from opensurround.timing_monitor import correlate_acoustic
                result["server_acoustic"]=correlate_acoustic(result)
            result["state"] = "completed" if result["complete"] else "incomplete"
            if purpose == "level":
                result["balance"] = level_balance(result)
        except Exception as exc:
            result["error"] = str(exc)
            if self.cancel.is_set():
                result["state"] = "cancelled"
        finally:
            if timer:
                timer.cancel()
            if p is not None:
                if p.poll() is None:
                    p.kill()
                    p.wait()
                p.stdout.close()
            if owned is not None:
                try:
                    current = engine_request(self.socket)
                    if current["started"]==owned and current["active"]:
                        engine_request(self.socket,"stop")
                except Exception:
                    result["cleanup_warning"] = "Could not verify playback stopped"
            result["finished"] = time.time()
            result["system_energy"] = test_energy(energy_before, read_live())
            try:
                fd,tmp = tempfile.mkstemp(dir=self.directory)
                try:
                    with os.fdopen(fd,"w") as f:
                        json.dump(result,f,allow_nan=False)
                    os.replace(tmp,self.directory/(run_id+".json"))
                finally:
                    Path(tmp).unlink(missing_ok=True)
            except Exception as exc:
                result["storage_error"] = str(exc)
            with self.lock, self.acoustic.lock:
                self.result = result
                self.active = self.acoustic.active = False
                self.acoustic.mode = None
                self.stage = "idle"

    def apply_balance(self, run_id):
        with self.lock:
            if self.active or self.acoustic.active:
                raise RuntimeError("Stop measurements first")
            result = self.read(run_id)
            if result.get("purpose")!="level" or result.get("state")!="completed" or not result.get("balance",{}).get("eligible"):
                raise ValueError("No reliable level calibration available")
            if time.time()-result["finished"]>600:
                raise ValueError("Level calibration expired; measure again")
            expected = {ep["client_id"]:[ep["channels"],ep["gain_db"],ep["delay_ms"]] for ep in result["engine_start"]["endpoints"]}
            gains = {ep["client_id"]:ep["gain_db"] for ep in result["balance"]["endpoints"]}
            return engine_request(self.socket,"balance",expected=expected,gains=gains)

    def read(self, run_id):
        if len(run_id)!=32 or any(c not in "0123456789abcdef" for c in run_id):
            raise ValueError("Invalid run ID")
        return json.loads((self.directory/(run_id+".json")).read_text())

    def csv(self, run_id):
        data = self.read(run_id)
        out = io.StringIO()
        writer = csv.DictWriter(out,fieldnames=["cycle","channel","sample","correlation","relative_ms","probe_rms_dbfs","probe_peak_dbfs","signal_rms_dbfs","estimated_snr_db","peak_margin_db","quality","local_noise_dbfs"])
        writer.writeheader()
        writer.writerows(data.get("observations",[]))
        return out.getvalue()

def level_balance(result):
    """Match median noise-subtracted probe levels by attenuation only."""
    rows = result["observations"]
    endpoints = result["engine_start"]["endpoints"]
    proposed = []
    issues = []
    for ep in endpoints:
        names = [NAMES[ch] for ch in ep["channels"] if ch in CHANNELS]
        channel_levels = []
        for name in names:
            values = [r["signal_rms_dbfs"] for r in rows if r["channel"]==name
                      and r.get("signal_rms_dbfs") is not None
                      and r.get("quality")=="good"
                      and (r.get("estimated_snr_db") or 0)>=10]
            if len(values)<3 or max(values)-min(values)>3:
                issues.append(f"{name}: {len(values)}/3 reliable probes; require SNR >= 10 dB and spread <= 3 dB")
                continue
            channel_levels.append(float(np.median(values)))
        if not channel_levels or len(channel_levels)!=len(names):
            continue
        proposed.append({"client_id":ep["client_id"],"player":ep["player"],"channels":names,
                         "channel_levels_dbfs":channel_levels,"level_dbfs":round(float(np.mean(channel_levels)),2),
                         "old_gain_db":ep["gain_db"]})
    if issues or len(proposed)!=len(endpoints):
        return {"eligible":False,"reason":"; ".join(issues) or "Unsupported endpoint","issues":issues,"endpoints":proposed}
    target = min(row["level_dbfs"] for row in proposed)
    for row in proposed:
        row["gain_db"] = round(row["old_gain_db"]+target-row["level_dbfs"],2)
        if row["gain_db"] < -30:
            return {"eligible":False,"reason":"Required attenuation exceeds 30 dB","endpoints":proposed}
    return {"eligible":True,"target_dbfs":target,"endpoints":proposed}

def analyse_levels(samples, cycles, level):
    """Measure sustained noise, not relative timing; estimate local silence noise."""
    signal = np.asarray(samples,dtype=np.float64)
    if np.max(np.abs(signal))>=.999999:
        raise ValueError("Microphone clipped")
    template = level_noise(level).astype(float)/32768
    scores = correlate(signal[:8*RATE],template)
    anchor = int(np.argmax(scores))
    if scores[anchor]<.08:
        raise ValueError("Level reference not detected")
    observations = []
    summary = []
    for cycle in range(cycles):
        for slot,ch in enumerate(CHANNELS):
            expected=anchor+cycle*LEVEL_CYCLE+slot*LEVEL_SLOT
            lo=max(0,expected-RATE//2)
            hi=min(len(signal),expected+RATE//2+len(template))
            scores=correlate(signal[lo:hi],template)
            k=int(np.argmax(scores))
            start=lo+k
            score=float(scores[k])
            # Central second avoids onset and fade; final quarter second of slot
            # is quiet for delays inside the search window.
            window=signal[start+RATE//2:start+3*RATE//2]
            silence=signal[expected+int(2.6*RATE):expected+int(2.9*RATE)]
            noise=max(float(np.mean(silence**2)),1e-20)
            total=float(np.mean(window**2))
            power=total-noise
            snr=10*np.log10(power/noise) if power>0 else None
            good=score>=.08 and k not in (0,len(scores)-1) and snr is not None and snr>=10
            observations.append({"cycle":cycle+1,"channel":NAMES[ch],"sample":start if score>=.08 else None,
                "correlation":round(score,4),"relative_ms":None,"probe_rms_dbfs":round(float(10*np.log10(max(total,1e-20))),2),
                "probe_peak_dbfs":round(float(20*np.log10(max(np.max(np.abs(window)),1e-12))),2),
                "signal_rms_dbfs":round(float(10*np.log10(power)),2) if power>0 else None,
                "estimated_snr_db":round(float(snr),2) if snr is not None else None,
                "local_noise_dbfs":round(float(10*np.log10(noise)),2),"peak_margin_db":None,
                "quality":"good" if good else "low_confidence"})
    for ch in CHANNELS:
        rows=[r for r in observations if r["channel"]==NAMES[ch]]
        snrs=[r["estimated_snr_db"] for r in rows if r["estimated_snr_db"] is not None]
        summary.append({"channel":NAMES[ch],"valid":sum(r["sample"] is not None for r in rows),"expected":cycles,
            "good":sum(r["quality"]=="good" for r in rows),"median_ms":None,"jitter_ms":None,"range_ms":None,
            "estimated_snr_db":round(float(np.median(snrs)),2) if snrs else None,
            "probe_rms_dbfs":round(float(np.median([r["probe_rms_dbfs"] for r in rows])),2)})
    return {"observations":observations,"summary":summary,"complete":all(r["valid"]==cycles for r in summary),
        "quality_pass":all(r["good"]==cycles for r in summary),"method":"sustained band-limited noise; local background subtraction"}
