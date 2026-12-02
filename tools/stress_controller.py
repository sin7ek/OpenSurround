"""Dashboard-local stress worker, independent of physical endpoints."""
import asyncio
import dataclasses
import json
import os
import threading
import time
import uuid
from pathlib import Path
from opensurround.config import PipelineTuning
from opensurround.stress import StressConfig, run_stress
from opensurround.network_model import NetworkConfig, simulate
from system_energy import read_live, test_energy, hardware_window

@dataclasses.dataclass(frozen=True)
class ProtocolConfig:
    endpoints: int = 4
    render_mode: str = "buffered"
    record_energy: bool = True
    seconds: float = 1.5
    pattern: str = "tone"
    prerender_budget_mib: int = 256
    producer_buffer_ms: int = 500
    producer_prefill_ms: int = 250
    send_ahead_ms: int = 1000
    catchup_burst: int = 4
    injected_delay_ms: int = 0
    injected_delay_chunk: int = 3
    repetitions: int = 1

    def tuning(self):
        return PipelineTuning(self.producer_buffer_ms,self.producer_prefill_ms,self.send_ahead_ms,self.catchup_burst,self.injected_delay_ms,self.injected_delay_chunk)

    def __post_init__(self):
        if type(self.endpoints) is not int or not 1<=self.endpoints<=4:
            raise ValueError("Use 1–4 virtual stereo endpoints")
        if self.render_mode not in ("live","prerender","buffered","all") or type(self.record_energy) is not bool:
            raise ValueError("Invalid protocol benchmark settings")
        self.tuning()
        if type(self.repetitions) is not int or not 1<=self.repetitions<=5 or self.seconds*self.repetitions>3600:
            raise ValueError('Use 1–5 repetitions, at most 60 source minutes per pipeline')
        if self.injected_delay_ms and self.injected_delay_chunk>=round(self.seconds*50):
            raise ValueError('Injected delay chunk outside source')
        from opensurround.protocol_source import validate_duration
        validate_duration(self.seconds,self.render_mode,self.prerender_budget_mib)
        if self.pattern not in ("tone","multichannel") or (self.pattern=="tone" and self.seconds!=1.5):
            raise ValueError("Use multichannel pattern for endurance tests")

async def protocol_suite(config, progress, cancelled):
    from opensurround.protocol_lab import run_loopback
    modes = ("live","prerender","buffered") if config.render_mode=="all" else (config.render_mode,)
    from opensurround.protocol_source import prerender_allowed, available_memory
    skipped = []
    if config.render_mode == "all" and not prerender_allowed(config.seconds,config.prerender_budget_mib,available_memory()):
        modes = ("live","buffered")
        skipped.append({"render_mode":"prerender","reason":"Selected PCM budget or available RAM safety reserve"})
    tuning=config.tuning()
    options={"tuning":tuning} if tuning!=PipelineTuning() else {}
    if config.prerender_budget_mib!=256: options["prerender_budget_mib"]=config.prerender_budget_mib
    modes = modes * config.repetitions
    runs = []
    for i,mode in enumerate(modes):
        if cancelled(): break
        progress({"protocol_mode":mode,"completed":i,"total":len(modes)})
        started=time.time()
        before=read_live() if config.record_energy else {}
        if config.pattern=="tone" and config.seconds==1.5:
            task=asyncio.create_task(run_loopback(config.endpoints,mode,**options))
        else:
            task=asyncio.create_task(run_loopback(config.endpoints,mode,config.seconds,config.pattern,
                lambda point:progress({"protocol_mode":mode,"completed":i,"total":len(modes),**point}), **options))
        try:
            while not task.done():
                if cancelled():
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
                    break
                await asyncio.wait({task},timeout=.1)
            if cancelled(): break
            row=task.result()
        except Exception as exc:
            row={"qualified":False,"error":str(exc),"render_mode":mode}
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
        row["system_energy"]=test_energy(before,read_live()) if config.record_energy else {"available":False,"reason":"Disabled"}
        row["repetition"]=i//(len(modes)//config.repetitions)+1
        row["started"]=started
        row["finished"]=time.time()
        row["hardware_telemetry"]=await asyncio.to_thread(hardware_window,started,row["finished"])
        runs.append(row)
        progress({"protocol_mode":mode,"completed":i+1,"total":len(modes)})
    state="cancelled" if cancelled() else "completed" if len(runs)==len(modes) and all(r.get("qualified") for r in runs) else "failed"
    return {"state":state,"qualified":state=="completed","runs":runs,"skipped":skipped,"scope":"Authenticated Sendspin SDK loopback; no physical audio or Wi-Fi."}


class StressController:
    def __init__(self, directory=None):
        self.directory = Path(directory or Path.home()/".local/share/opensurround/stress")
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.active = False
        self.latest = {}
        self.result = None

    def start(self, data):
        mode = data.get("mode","local")
        if mode not in ("local","network","protocol"):
            raise ValueError("Invalid benchmark mode")
        cls = ProtocolConfig if mode=="protocol" else NetworkConfig if mode=="network" else StressConfig
        config = cls(**{k:data[k] for k in cls.__dataclass_fields__ if k in data and k!="chunk_ms"})
        with self.lock:
            if self.active:
                raise RuntimeError("Stress test already running")
            self.cancel.clear()
            self.active = True
            self.latest = {}
            self.result = None
            threading.Thread(target=self.worker,args=(config,),daemon=True).start()

    def worker(self, config):
        before = read_live()
        started = time.time()
        def progress(point):
            with self.lock:
                self.latest = dict(point)
        try:
            if isinstance(config,ProtocolConfig):
                result = asyncio.run(protocol_suite(config,progress,self.cancel.is_set))
                result["mode"]="protocol"
            else:
                result = simulate(config,progress,self.cancel.is_set) if isinstance(config,NetworkConfig) else asyncio.run(run_stress(config,progress,self.cancel.is_set))
                result["mode"] = "network" if isinstance(config,NetworkConfig) else "local"
            result.update(config=dataclasses.asdict(config),started=started,finished=time.time(),system_energy=test_energy(before,read_live()) if not isinstance(config,ProtocolConfig) or config.record_energy else {"available":False,"reason":"Disabled"})
            result["hardware_telemetry"]=hardware_window(started,result["finished"])
            self.directory.mkdir(parents=True,exist_ok=True)
            target = self.directory/(uuid.uuid4().hex+".json")
            tmp = target.with_suffix(".tmp")
            with tmp.open("x") as f:
                json.dump(result,f,allow_nan=False)
            os.replace(tmp,target)
            result["id"] = target.stem
        except Exception as exc:
            result = {"state":"failed","error":str(exc),"qualified":False}
        finally:
            with self.lock:
                self.result = result
                self.active = False

    def stop(self):
        self.cancel.set()

    def status(self):
        with self.lock:
            result = self.result
            return {"active":self.active,"latest":self.latest,"result":{k:v for k,v in result.items() if k!="history"} if result else None}

    def history(self):
        rows = []
        if not self.directory.is_dir():
            return rows
        for path in sorted(self.directory.glob("*.json"),key=lambda p:p.stat().st_mtime,reverse=True)[:50]:
            try:
                if path.stat().st_size>32_000_000: continue
                d=json.loads(path.read_text())
                rows.append({k:d.get(k) for k in ("state","qualified","mode","config","max_slip_ms","max_skew_ms","system_energy","started","finished")} | {"id":path.stem,"pipeline_windows":[{k:run.get(k) for k in ("render_mode","started","finished")} for run in d.get("runs",[])]})
            except (OSError,ValueError):
                continue
        return rows

    def read(self, run_id):
        if len(run_id)!=32 or any(c not in "0123456789abcdef" for c in run_id):
            raise ValueError("Invalid run ID")
        p=self.directory/(run_id+".json")
        if p.stat().st_size>32_000_000:
            raise ValueError("Result too large")
        return json.loads(p.read_text())
