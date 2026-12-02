"""Experimental acoustic qualification; never a hardware certification."""
import math
import json
from statistics import median, stdev
import numpy as np
from opensurround.sync_signal import RATE, CHANNELS, NAMES, FIT_SLOT, fit_probe

THRESHOLDS = {"minimum_cycles":10,"minimum_detection":.95,"minimum_good":.8,
              "jitter_ms":1.0,"drift_ms_per_min":1.0,"range_ms":5.0,
              "severe_drift_ms_per_min":10.0,"severe_range_ms":20.0}

def analyse_fit(samples,cycles,channel,level):
    from synchronisation_lab import correlate
    signal=np.asarray(samples,dtype=np.float64)
    if np.max(np.abs(signal))>=.999999:
        raise ValueError("Microphone clipped")
    noise=max(float(np.mean(signal[:RATE]**2)),1e-20)
    rows=[]
    anchor=None
    for i in range(cycles):
        x=fit_probe(channel,i,level).astype(float)/32768
        # Wide bounded search; unique codes allow up to ~2 seconds of drift.
        expected=(anchor if anchor is not None else 2*RATE)+i*FIT_SLOT
        lo=max(0,expected-2*RATE)
        hi=min(len(signal),expected+ (6*RATE if anchor is None else 2*RATE)+len(x))
        scores=correlate(signal[lo:hi],x)
        k=int(np.argmax(scores))
        score=float(scores[k])
        guard=RATE//200
        other=max(float(np.max(scores[:max(0,k-guard)],initial=0)),
                  float(np.max(scores[k+guard:],initial=0)),1e-12)
        margin=20*np.log10(max(score,1e-12)/other)
        sample=lo+k if score>=.15 and margin>=3 and k not in (0,len(scores)-1) else None
        row={"cycle":i+1,"channel":NAMES[channel],"sample":sample,
             "correlation":round(score,4),"peak_margin_db":round(float(margin),2),
             "relative_ms":None,"estimated_snr_db":None,"quality":"missing"}
        if sample is not None:
            if anchor is None:anchor=sample-i*FIT_SLOT
            window=signal[sample:sample+len(x)]
            total=float(np.mean(window**2))
            power=total-noise
            snr=10*np.log10(power/noise) if power>0 else None
            row.update(relative_ms=round((sample-anchor-i*FIT_SLOT)*1000/RATE,4),
                       probe_rms_dbfs=round(float(10*np.log10(max(total,1e-20))),2),
                       probe_peak_dbfs=round(float(20*np.log10(max(np.max(np.abs(window)),1e-12))),2),
                       estimated_snr_db=round(float(snr),2) if snr is not None else None,
                       quality="good" if score>=.25 and snr is not None and snr>=6 else "low_confidence")
        rows.append(row)
    summary=channel_metrics(rows,cycles,3)
    summary["channel"]=NAMES[channel]
    return {"observations":rows,"summary":[summary],"complete":summary["valid"]==cycles,
            "quality_pass":summary["good"]==cycles,"reference":"first detected pulse; microphone sample clock",
            "method":"unique coded probes; elapsed acoustic timing, not absolute latency"}

def channel_metrics(rows,cycles,period):
    valid=[r for r in rows if isinstance(r.get("relative_ms"),(int,float)) and math.isfinite(r["relative_ms"])]
    good=[r for r in valid if r.get("quality")=="good"]
    values=[r["relative_ms"] for r in valid]
    # Fit slope to detected points only; missing observations are never zero.
    drift=float(np.polyfit([(r["cycle"]-1)*period/60 for r in valid],values,1)[0]) if len(valid)>=3 else None
    snrs=[r["estimated_snr_db"] for r in valid if r.get("estimated_snr_db") is not None]
    rms=[r["probe_rms_dbfs"] for r in valid if r.get("probe_rms_dbfs") is not None]
    return {"valid":len(valid),"expected":cycles,"good":len(good),
            "median_ms":round(median(values),4) if values else None,
            "jitter_ms":round(stdev(values),4) if len(values)>1 else None,
            "range_ms":round(max(values)-min(values),4) if values else None,
            "drift_ms_per_min":round(drift,4) if drift is not None else None,
            "estimated_snr_db":round(median(snrs),2) if snrs else None,
            "probe_rms_dbfs":round(median(rms),2) if rms else None}

def qualify(m, reference=False):
    t=THRESHOLDS
    if reference:return "reference_only"
    if m["expected"]<t["minimum_cycles"]:return "short_test"
    if m["valid"]/m["expected"]<t["minimum_detection"]:return "review_detection"
    if m.get("good",0)/m["expected"]<t["minimum_good"]:return "review_quality"
    if any(m.get(k) is None for k in ("jitter_ms","drift_ms_per_min","range_ms")):return "insufficient"
    if abs(m["drift_ms_per_min"])>t["severe_drift_ms_per_min"] or m["range_ms"]>t["severe_range_ms"]:return "unstable"
    if m["jitter_ms"]>t["jitter_ms"] or abs(m["drift_ms_per_min"])>t["drift_ms_per_min"] or m["range_ms"]>t["range_ms"]:return "review_timing"
    return "promising"

def profile(directory):
    devices={}
    files=sorted(directory.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)[:100]
    for path in files:
        try:
            if path.stat().st_size>2_000_000:continue
            r=json.loads(path.read_text())
            purpose=r.get("purpose","timing")
            if purpose not in ("timing","fit") or r.get("state") not in ("completed","incomplete"):continue
            endpoints=r.get("engine_start",{}).get("endpoints",[])
            for ep in endpoints:
                channels=[NAMES[c] for c in ep["channels"] if c in CHANNELS]
                if purpose=="fit":
                    if ep["client_id"]!=r.get("fit_client_id"):continue
                    channels=[NAMES[r["fit_channel"]]]
                summaries=[]
                for name in channels:
                    obs=[o for o in r.get("observations",[]) if o["channel"]==name]
                    if not obs:continue
                    m=channel_metrics(obs,r["cycles"],3 if purpose=="fit" else 7)
                    m["channel"]=name
                    m["qualification"]=qualify(m,purpose=="timing" and name=="FL")
                    m["series"]=[{"cycle":o["cycle"],"ms":o.get("relative_ms")} for o in obs]
                    summaries.append(m)
                if not summaries:continue
                device=devices.setdefault(ep["client_id"],{"client_id":ep["client_id"],"player":ep.get("player") or ep["name"],"runs":[]})
                device["runs"].append({"id":r["id"],"started":r["started"],"purpose":purpose,
                    "phase":r.get("fit_phase","unlabelled"),"level":r.get("probe_level","legacy"),
                    "channels":summaries,"preroll_ms":r["engine_start"].get("buffer_lead_ms"),
                    "chunk_ms":r["engine_start"].get("chunk_ms"),"gain_db":ep.get("gain_db"),
                    "delay_ms":ep.get("delay_ms"),"mic_channel":r.get("mic_channel"),"reference_client_id":next((e["client_id"] for e in endpoints if 0 in e["channels"]),None) if purpose=="timing" else None})
        except (OSError,ValueError,TypeError,KeyError,IndexError,ZeroDivisionError):continue
    for d in devices.values():
        states=[m["qualification"] for run in d["runs"] for m in run["channels"]]
        d["qualification"]="unstable" if "unstable" in states else "review" if any(s.startswith("review") for s in states) else "promising" if "promising" in states else "insufficient"
        # Compare only matching routing and measurement settings; isolated offsets
        # are zeroed to first pulse and cannot establish restart latency.
        groups={}
        for run in d["runs"]:
            if run["purpose"]!="timing":continue
            for m in run["channels"]:
                if m["channel"]=="FL" or m["median_ms"] is None:continue
                key=(m["channel"],run["level"],run["preroll_ms"],run["chunk_ms"],run["gain_db"],run["delay_ms"],run["mic_channel"],run["reference_client_id"])
                groups.setdefault(key,[]).append(m["median_ms"])
        d["repeatability"]=[{"channel":k[0],"level":k[1],"runs":len(v),"spread_ms":round(max(v)-min(v),3)} for k,v in groups.items() if len(v)>1]
        d["reboot_comparison"]=reboot_comparison(d["runs"])
    return {"schema_version":1,"thresholds":THRESHOLDS,"devices":list(devices.values()),
            "limitations":"Experimental acoustic evidence; group timing relative to FL, isolated timing relative to microphone clock; no verified boot ID or absolute latency."}

def public_profile(data):
    # Remove local identities, names, run IDs and exact timestamps for sharing.
    return {**data,"devices":[{"device":f"Endpoint {i+1}","qualification":d["qualification"],
        "repeatability":d["repeatability"],"reboot_comparison":d.get("reboot_comparison",[]),"runs":[{k:v for k,v in r.items() if k not in ("id","started","reference_client_id")} for r in d["runs"]]} for i,d in enumerate(data["devices"])]}

def reboot_comparison(runs):
    """Compare matched isolated tests labelled manually before/after reboot."""
    groups={}
    for run in runs:
        if run["purpose"]!="fit" or run["phase"] not in ("before_reboot","after_reboot"):
            continue
        for m in run["channels"]:
            key=(m["channel"],run["level"],run["preroll_ms"],run["chunk_ms"],
                 run["gain_db"],run["delay_ms"],run["mic_channel"],m["expected"])
            groups.setdefault(key,{}).setdefault(run["phase"],[]).append((run["started"],m))
    result=[]
    for key,phases in groups.items():
        before=phases.get("before_reboot",[])
        after=phases.get("after_reboot",[])
        pairs=[(a,b) for a in before for b in after if a[0]<b[0]]
        if not pairs:continue
        a,b=min(pairs,key=lambda p:p[1][0]-p[0][0])
        metrics={}
        for name in ("jitter_ms","drift_ms_per_min","range_ms","estimated_snr_db"):
            x,y=a[1].get(name),b[1].get(name)
            metrics[name]={"before":x,"after":y,"change":round(y-x,4) if x is not None and y is not None else None}
        result.append({"channel":key[0],"level":key[1],"cycles":key[-1],
                       "before":a[1]["qualification"],"after":b[1]["qualification"],"metrics":metrics})
    return result
