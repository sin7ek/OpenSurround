"""Dashboard-local stress worker, independent of physical endpoints."""
import asyncio
import dataclasses
import json
import os
import threading
import time
import uuid
import sys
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
    sweep: bool = False
    experimental_low_latency: bool = False
    minimum_lead_ms: int = 50
    pcm_chunk_ms: int = 20
    sdk_warmup: bool = False
    realtime_capture: bool = False

    def tuning(self):
        return PipelineTuning(self.producer_buffer_ms,self.producer_prefill_ms,self.send_ahead_ms,self.catchup_burst,self.injected_delay_ms,self.injected_delay_chunk,self.experimental_low_latency,self.minimum_lead_ms,self.pcm_chunk_ms,self.sdk_warmup,self.realtime_capture)

    def __post_init__(self):
        if type(self.endpoints) is not int or not 1<=self.endpoints<=4:
            raise ValueError("Use 1–4 virtual stereo endpoints")
        if self.render_mode not in ("live","prerender","buffered","all") or type(self.record_energy) is not bool:
            raise ValueError("Invalid protocol benchmark settings")
        self.tuning()
        if self.experimental_low_latency and (self.render_mode!="live" or self.pattern!="multichannel"):
            raise ValueError("Low latency experiments require Live multichannel")
        if int(self.seconds*48000) % (self.pcm_chunk_ms*48):
            raise ValueError("Source duration must contain whole chunks")
        if type(self.sweep) is not bool or (self.sweep and (self.seconds!=10 or self.pattern!='multichannel' or self.render_mode=='all' or self.repetitions>3)):
            raise ValueError('Sweep requires 10 s multichannel, one pipeline and 1–3 repetitions')
        if type(self.repetitions) is not int or not 1<=self.repetitions<=5 or self.seconds*self.repetitions>3600:
            raise ValueError('Use 1–5 repetitions, at most 60 source minutes per pipeline')
        if self.injected_delay_ms and self.injected_delay_chunk>=round(self.seconds*1000/self.pcm_chunk_ms):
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
    combinations=[(lead,delay) for lead in (100,200,300,500,1000) for delay in (0,50,100,250,500,1000)] if config.sweep else [(config.send_ahead_ms,config.injected_delay_ms)]
    if config.sweep and config.experimental_low_latency:
        combinations=[(lead,delay) for lead in (20,30,40,50,75,100,150,200,300) if lead>config.minimum_lead_ms for delay in (0,20,50)]
    if config.sweep and config.injected_delay_chunk>=round(config.seconds*1000/config.pcm_chunk_ms):
        raise ValueError("Sweep injection chunk outside source")
    jobs=[(mode,lead,delay,rep) for lead,delay in combinations for rep in range(1,config.repetitions+1) for mode in modes]
    runs = []
    for i,(mode,lead,delay,rep) in enumerate(jobs):
        if cancelled(): break
        tuning=dataclasses.replace(config.tuning(),send_ahead_ms=lead,injected_delay_ms=delay)
        options={"tuning":tuning} if tuning!=PipelineTuning() else {}
        if config.prerender_budget_mib!=256: options["prerender_budget_mib"]=config.prerender_budget_mib
        progress({"protocol_mode":mode,"completed":i,"total":len(jobs),"lead_ms":lead,"delay_ms":delay})
        started=time.time()
        before=read_live() if config.record_energy else {}
        if config.pattern=="tone" and config.seconds==1.5:
            task=asyncio.create_task(run_loopback(config.endpoints,mode,**options))
        else:
            task=asyncio.create_task(run_loopback(config.endpoints,mode,config.seconds,config.pattern,
                lambda point:progress({"protocol_mode":mode,"completed":i,"total":len(jobs),**point}), **options))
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
        row["repetition"]=rep
        if config.sweep:
            row["sweep_case"]={"lead_ms":lead,"delay_ms":delay}
            failure=(row.get("server_timing") or {}).get("master_timeline",{}).get("failure") or {}
            expected=delay>0 and lead-delay<=tuning.minimum_lead_ms
            guard=(row.get("server_timing") or {}).get("timestamp_guard") or {}
            correct_abort=(failure.get("phase")=="before" and failure.get("frame_offset")==config.injected_delay_chunk*tuning.pcm_chunk_ms*48 and failure.get("lead_us",tuning.minimum_lead_ms*1000)<tuning.minimum_lead_ms*1000 and guard.get("discontinuities")==0 and not row.get("qualified"))
            row["experiment_outcome"]=("expected_fail" if correct_abort else "unexpected_pass" if row.get("qualified") else "unexpected_fail") if expected else ("pass" if row.get("qualified") else "unexpected_fail")
        row["started"]=started
        row["finished"]=time.time()
        row["hardware_telemetry"]=await asyncio.to_thread(hardware_window,started,row["finished"])
        runs.append(row)
        progress({"protocol_mode":mode,"completed":i+1,"total":len(jobs)})
    state="cancelled" if cancelled() else "completed" if len(runs)==len(jobs) and all(r.get("experiment_outcome") in ("pass","expected_fail") if config.sweep else r.get("qualified") for r in runs) else "failed"
    return {"state":state,"qualified":state=="completed","runs":runs,"sweep":config.sweep,"skipped":skipped,"scope":"Authenticated Sendspin SDK loopback; no physical audio or Wi-Fi."}


@dataclasses.dataclass(frozen=True)
class RtpConfig:
    implementation: str = "rust"
    endpoints: int = 4
    seconds: int = 60
    packet_us: int = 5000
    lead_ms: int = 20
    repetitions: int = 1

    def __post_init__(self):
        if self.implementation not in ("python","rust"):
            raise ValueError("Invalid RTP implementation")
        if type(self.endpoints) is not int or not 1<=self.endpoints<=6:
            raise ValueError("Use 1–6 virtual stereo endpoints")
        if type(self.seconds) is not int or self.seconds not in (10,60,300):
            raise ValueError("Invalid RTP duration")
        if type(self.packet_us) is not int or self.packet_us not in (1000,2500,3000,5000,7500):
            raise ValueError("Invalid RTP packet duration")
        if type(self.lead_ms) is not int or self.lead_ms not in (5,10,15,20,30,40,50,75,100,150,200):
            raise ValueError("Invalid RTP lead")
        if self.seconds*1000000%self.packet_us:
            raise ValueError("Source requires whole RTP packets")
        if type(self.repetitions) is not int or not 1<=self.repetitions<=5:
            raise ValueError("Use 1–5 repetitions")


async def rtp_suite(config, progress, cancelled):
    root=Path(__file__).resolve().parents[1]
    binary=root/"rust/target/release/opensurround-bench"
    if config.implementation=="rust" and not binary.is_file():
        raise ValueError("Build the Rust release benchmark first")
    runs=[]
    for i in range(config.repetitions):
        if cancelled(): break
        progress({"completed":i,"total":config.repetitions,"implementation":config.implementation})
        cmd=([str(binary)] if config.implementation=="rust" else [sys.executable,"-m","opensurround.rtp_lab"])
        cmd+=["--seconds",str(config.seconds),"--endpoints",str(config.endpoints),
              "--packet-us",str(config.packet_us),"--lead-ms",str(config.lead_ms)]
        started=time.time()
        before=read_live()
        proc=await asyncio.create_subprocess_exec(*cmd,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,cwd=root)
        task=asyncio.create_task(proc.communicate())
        try:
            while not task.done():
                if cancelled() or time.time()-started>config.seconds*4+60:
                    if proc.returncode is None:
                        proc.terminate()
                    try:
                        await asyncio.wait_for(asyncio.shield(task),timeout=3)
                    except asyncio.TimeoutError:
                        if proc.returncode is None: proc.kill()
                        await task
                    break
                await asyncio.wait({task},timeout=.2)
            if cancelled(): break
            stdout,stderr=await task
            if proc.returncode!=0:
                row={"qualified":False,"error":stderr.decode(errors="replace")[-2000:] or "RTP process failed"}
            else:
                row=json.loads(stdout)["runs"][0]
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            if not task.done():
                await asyncio.gather(task,return_exceptions=True)
        finished=time.time()
        row.update(implementation=config.implementation,repetition=i+1,
                   started=started,finished=finished,system_energy=test_energy(before,read_live()),
                   hardware_telemetry=hardware_window(started,finished))
        runs.append(row)
        progress({"completed":i+1,"total":config.repetitions,"implementation":config.implementation})
    state="cancelled" if cancelled() else "completed" if len(runs)==config.repetitions and all(r.get("qualified") for r in runs) else "failed"
    return {"state":state,"qualified":state=="completed","runs":runs,
            "scope":"Isolated RTP localhost; shared clock; no physical playback"}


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
        if mode not in ("local","network","protocol","rtp"):
            raise ValueError("Invalid benchmark mode")
        cls = RtpConfig if mode=="rtp" else ProtocolConfig if mode=="protocol" else NetworkConfig if mode=="network" else StressConfig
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
            if isinstance(config,RtpConfig):
                result = asyncio.run(rtp_suite(config,progress,self.cancel.is_set))
                result["mode"]="rtp"
            elif isinstance(config,ProtocolConfig):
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
                if path.stat().st_size>64_000_000: continue
                d=json.loads(path.read_text())
                rows.append({k:d.get(k) for k in ("state","qualified","mode","config","max_slip_ms","max_skew_ms","system_energy","started","finished")} | {"id":path.stem,"pipeline_windows":[{k:run.get(k) for k in ("render_mode","started","finished")} for run in d.get("runs",[])]})
            except (OSError,ValueError):
                continue
        return rows

    def read(self, run_id):
        if len(run_id)!=32 or any(c not in "0123456789abcdef" for c in run_id):
            raise ValueError("Invalid run ID")
        p=self.directory/(run_id+".json")
        if p.stat().st_size>64_000_000:
            raise ValueError("Result too large")
        return json.loads(p.read_text())
