"""Dashboard-local stress worker, independent of physical endpoints."""
import asyncio
import dataclasses
import json
import os
import threading
import time
import uuid
from pathlib import Path
from opensurround.stress import StressConfig, run_stress
from opensurround.network_model import NetworkConfig, simulate
from system_energy import read_live, test_energy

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
        if mode not in ("local","network"):
            raise ValueError("Invalid benchmark mode")
        cls = NetworkConfig if mode=="network" else StressConfig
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
            result = simulate(config,progress,self.cancel.is_set) if isinstance(config,NetworkConfig) else asyncio.run(run_stress(config,progress,self.cancel.is_set))
            result["mode"] = "network" if isinstance(config,NetworkConfig) else "local"
            result.update(config=dataclasses.asdict(config),started=started,finished=time.time(),system_energy=test_energy(before,read_live()))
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
                if path.stat().st_size>2_000_000: continue
                d=json.loads(path.read_text())
                rows.append({k:d.get(k) for k in ("state","qualified","mode","config","max_slip_ms","max_skew_ms","system_energy","finished")} | {"id":path.stem})
            except (OSError,ValueError):
                continue
        return rows

    def read(self, run_id):
        if len(run_id)!=32 or any(c not in "0123456789abcdef" for c in run_id):
            raise ValueError("Invalid run ID")
        p=self.directory/(run_id+".json")
        if p.stat().st_size>2_000_000:
            raise ValueError("Result too large")
        return json.loads(p.read_text())
