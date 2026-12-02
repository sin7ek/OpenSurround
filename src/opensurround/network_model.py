"""Discrete-event transport model, not a Sendspin implementation.

Models timestamped chunks over an ordered reliable transport, with configurable
outages that discard in-flight data. No sockets, wall clock sleeps or audio output.
"""
from dataclasses import dataclass
import random
import math

@dataclass(frozen=True)
class NetworkConfig:
    seconds: int = 60
    endpoints: int = 4
    latency_ms: int = 5
    jitter_ms: int = 10
    lead_ms: int = 100
    drift_ppm: int = 100
    sync_seconds: int = 5
    outage_ms: int = 0
    seed: int = 42

    def __post_init__(self):
        limits = {"seconds":(1,3600),"endpoints":(1,8),"latency_ms":(0,1000),
                  "jitter_ms":(0,1000),"lead_ms":(20,2000),"drift_ppm":(0,1000),
                  "sync_seconds":(0,60),"outage_ms":(0,10000),"seed":(0,2147483647)}
        for key,(low,high) in limits.items():
            value = getattr(self,key)
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"Invalid {key}: expected {low}–{high}")

def simulate(config, progress=lambda value:None, cancelled=lambda:False):
    c = config
    count = c.seconds*50
    duration = c.seconds*1000
    outage_start = duration/2
    outage_end = outage_start+c.outage_ms
    endpoints = []
    history = []
    global_max = 0.0
    for ep in range(c.endpoints):
        rng = random.Random(c.seed+ep)
        # Alternate fast/slow clocks; ideal offset correction at configured intervals.
        rate = 1+(-1 if ep%2 else 1)*c.drift_ppm/1e6
        endpoints.append(dict(index=ep,rng=rng,rate=rate,last_arrival=-1.0,
                              delivered=0,late=0,outage=0,max_error=0.0,
                              min_margin=None,recovery_ms=None,disconnected=False))
    max_skew = 0.0
    for i in range(count):
        if i%50==0 and cancelled():
            return {"state":"cancelled","qualified":False,"processed_chunks":i,"scope":"discrete-event model"}
        send = i*20.0
        target = send+c.lead_ms
        played = []
        for ep in endpoints:
            # One selected endpoint suffers the configured outage. Other endpoints remain online.
            arrival = max(ep["last_arrival"],send+max(0,c.latency_ms+ep["rng"].uniform(-c.jitter_ms,c.jitter_ms)))
            if ep["index"]==0 and c.outage_ms and send<outage_end and arrival>=outage_start:
                ep["outage"]+=1
                ep["disconnected"]=True
                continue
            ep["last_arrival"]=arrival
            anchor = math.floor(target/(c.sync_seconds*1000))*c.sync_seconds*1000 if c.sync_seconds else 0
            playback = anchor+(target-anchor)/ep["rate"]
            margin = playback-arrival
            ep["min_margin"] = margin if ep["min_margin"] is None else min(ep["min_margin"],margin)
            if margin<0:
                ep["late"]+=1
                continue
            ep["delivered"]+=1
            if ep["disconnected"] and ep["recovery_ms"] is None:
                ep["recovery_ms"]=max(0,playback-outage_end)
                ep["disconnected"]=False
            error=abs(playback-target)
            ep["max_error"]=max(ep["max_error"],error)
            global_max=max(global_max,error)
            played.append(playback)
        skew=max(played)-min(played) if len(played)>1 else 0.0
        max_skew=max(max_skew,skew)
        if i%50==0 or i==count-1:
            point=dict(seconds=send/1000,chunks=i+1,skew_ms=round(skew,4),
                       late=sum(ep["late"] for ep in endpoints),outage=sum(ep["outage"] for ep in endpoints))
            history.append(point)
            progress(point)
    rows=[]
    for ep in endpoints:
        rows.append({k:ep[k] for k in ("index","delivered","late","outage","max_error","min_margin","recovery_ms")})
    recovery_ok=not c.outage_ms or (rows[0]["recovery_ms"] is not None and rows[0]["recovery_ms"]<=c.lead_ms+20+c.latency_ms+c.jitter_ms)
    return dict(state="completed",qualified=all(not ep["late"] for ep in rows) and max_skew<=1 and recovery_ok,
                expected_chunks=count,processed_chunks=count,endpoints=rows,max_skew_ms=max_skew,
                max_clock_error_ms=global_max,recovery_ok=recovery_ok,history=history,
                scope="deterministic ordered transport model; ideal clock correction, no real Sendspin, Wi-Fi or acoustic validation")
