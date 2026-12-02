"""Low-overhead Linux telemetry for the local control center."""
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from collections import deque

class Monitor:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.previous_cpu = None
        self.last = 0
        self.samples = deque(maxlen=200)
        self.history_cache = None
        self.history_key = None
        self.history_at = 0
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE IF NOT EXISTS tests (id TEXT PRIMARY KEY, ts REAL, result TEXT)")

    def sample(self, status):
        with self.lock:
            now = time.time()
            if now - self.last < 2.5 and self.samples:
                return self.samples[-1]
            cpu = None
            try:
                fields = [int(x) for x in Path("/proc/stat").read_text().splitlines()[0].split()[1:9]]
                current = (sum(fields), fields[3] + fields[4])
                if self.previous_cpu:
                    total = current[0]-self.previous_cpu[0]
                    if total > 0:
                        cpu = round(100*(1-(current[1]-self.previous_cpu[1])/total), 1)
                self.previous_cpu = current
            except (OSError, ValueError, IndexError):
                pass
            ram = uptime = temperature = None
            try:
                mem = {l.split(":")[0]: int(l.split()[1]) for l in Path("/proc/meminfo").read_text().splitlines() if l.startswith(("MemTotal:", "MemAvailable:"))}
                ram = {"used_mib": round((mem["MemTotal"]-mem["MemAvailable"])/1024), "total_mib": round(mem["MemTotal"]/1024)}
                uptime = float(Path("/proc/uptime").read_text().split()[0])
            except (OSError, ValueError, KeyError):
                pass
            for zone in Path("/sys/class/thermal").glob("thermal_zone*"):
                try:
                    if (zone/"type").read_text().strip() in ("x86_pkg_temp", "cpu-thermal", "cpu_thermal"):
                        temperature = round(int((zone/"temp").read_text())/1000,1)
                        break
                except (OSError, ValueError):
                    continue
            stations = {}
            for s in status.get("stations", []):
                try:
                    rssi = int(s.get("signal", "").split()[0])
                except (ValueError, IndexError):
                    rssi = None
                if s.get("authorized") != "yes":
                    continue
                peer = status.get("sockets", {}).get(s.get("ip"))
                stations[s["mac"]] = {"rssi": rssi, "send_q": peer["send_q"] if peer else None}
            row = {"time": now, "cpu": cpu, "ram": ram, "uptime": uptime,
                   "temperature": temperature, "stations": stations}
            self.last = now
            self.samples.append(row)
            return row

    def record(self, status):
        engine = status.get("engine", {})
        result = engine.get("result")
        job = status.get("test", {})
        entries = []
        if engine.get("available") and result and not engine.get("active") and engine.get("started"):
            entries.append(("engine:"+str(engine["started"]), result["finished"],
                            {"kind":"audio", "test":engine.get("test"), **result}))
        if job.get("kind") and not job.get("active") and job.get("exit_code") is not None and job.get("started"):
            entries.append(("job:"+str(job["started"]), time.time(),
                            {"kind":job["kind"], "state":"completed" if job["exit_code"]==0 else "failed",
                             "exit_code":job["exit_code"], "log":job.get("log")}))
        keyset = tuple(key for key, _, _ in entries)
        with self.lock:
            now = time.monotonic()
            if self.history_cache is not None and keyset == self.history_key and now-self.history_at < 30:
                return self.history_cache
            with sqlite3.connect(self.path) as db:
                for key, ts, result in entries:
                    db.execute("INSERT OR IGNORE INTO tests VALUES (?,?,?)", (key,ts,json.dumps(result)))
                db.execute("DELETE FROM tests WHERE id NOT IN (SELECT id FROM tests ORDER BY ts DESC LIMIT 200)")
                history = [{"time":ts, **json.loads(result)} for ts,result in db.execute("SELECT ts,result FROM tests ORDER BY ts DESC LIMIT 30")]
            self.history_cache,self.history_key,self.history_at = history,keyset,now
            return history

    def snapshot(self, status):
        current = self.sample(status)
        history = self.record(status)
        with self.lock:
            return {"system":current,"samples":list(self.samples),"history":history}
