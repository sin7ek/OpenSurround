"""Read-only Linux telemetry. Energy is package/core energy, not wall power."""
import json
import sqlite3
import time
from pathlib import Path
import os
import re
import subprocess
import shutil
import hashlib
import math

STATE = Path("/var/lib/opensurround-energy")
LIVE = Path("/run/opensurround-energy/live.json")
POWERCAP = Path("/sys/class/powercap")
INTERVAL = 5

def delta_uj(old, new, maximum):
    if maximum <= 0 or not (0 <= old < maximum and 0 <= new < maximum):
        raise ValueError("Invalid energy counter")
    return (new - old) % maximum

def counters(root=POWERCAP):
    result = {}
    for p in sorted(root.glob("intel-rapl:*")):
        try:
            result[p.name] = (p.joinpath("name").read_text().strip(),
                              int(p.joinpath("energy_uj").read_text()),
                              int(p.joinpath("max_energy_range_uj").read_text()))
        except (OSError, ValueError):
            continue
    return result

def cpu_ticks():
    ticks = list(map(int, Path("/proc/stat").read_text().splitlines()[0].split()[1:9]))
    return sum(ticks), sum(ticks[3:5])


def thermal_sensors(root=Path("/sys/class/hwmon")):
    rows = []
    for p in sorted(root.glob("hwmon*")):
        try:
            driver = (p / "name").read_text().strip()
        except OSError:
            continue
        for t in sorted(p.glob("temp*_input")):
            try:
                value = int(t.read_text()) / 1000
                label_path = p / t.name.replace("_input", "_label")
                label = label_path.read_text().strip() if label_path.exists() else t.name.split("_")[0]
                rows.append(dict(driver=driver, label=label, temperature_c=value,
                                 sensor_id=driver+":"+str(p.resolve().parent)+":"+t.name))
            except (OSError, ValueError):
                continue
    return rows

def cpu_temperature(rows):
    cpu = [r for r in rows if r["driver"] in ("coretemp", "k10temp", "zenpower", "cpu_thermal")]
    package = [r for r in cpu if r["label"].lower().startswith(("package", "tdie"))]
    selected = package or cpu
    return max((r["temperature_c"] for r in selected), default=None)

def parse_smart(data):
    attrs = {a["name"]: a for a in data.get("ata_smart_attributes", {}).get("table", [])}
    nvme = data.get("nvme_smart_health_information_log", {})
    def raw(name):
        return attrs.get(name, {}).get("raw", {}).get("value")
    life = attrs.get("SSD_Life_Left", {}).get("value")
    if life is None and isinstance(nvme.get("percentage_used"), int):
        life = max(0, 100 - nvme["percentage_used"])
    counters = {name: raw(name) for name in ("Reported_Uncorrect", "Unexpect_Power_Loss_Ct", "Retired_Block_Count", "Reallocated_Event_Count", "Reallocated_Sector_Ct", "Current_Pending_Sector", "Offline_Uncorrectable", "Lifetime_Writes_GiB", "Lifetime_Reads_GiB") if raw(name) is not None}
    counters.update({k: nvme[k] for k in ("media_errors", "unsafe_shutdowns", "data_units_read", "data_units_written") if k in nvme})
    return dict(model=data.get("model_name"), capacity_bytes=data.get("user_capacity", {}).get("bytes"),
                passed=data.get("smart_status", {}).get("passed"), temperature_c=data.get("temperature", {}).get("current", nvme.get("temperature")),
                power_on_hours=data.get("power_on_time", {}).get("hours", nvme.get("power_on_hours")),
                power_cycles=data.get("power_cycle_count", nvme.get("power_cycles")), life_indicator=life,
                counters=counters, exit_status=data.get("smartctl", {}).get("exit_status"))

def storage_health(root=Path("/sys/block")):
    rows = []
    for p in sorted(root.iterdir()):
        if not re.fullmatch(r"(sd[a-z]+|nvme[0-9]+n[0-9]+)", p.name):
            continue
        device = "/dev/" + p.name
        try:
            result = subprocess.run(["/usr/sbin/smartctl", "-a", "-j", device], capture_output=True, text=True, timeout=4)
            data = json.loads(result.stdout)
            row = parse_smart(data)
            identity = data.get("serial_number") or data.get("wwn")
            row.update(device=device, available=row["passed"] is not None, timestamp=int(time.time()),
                       disk_id=hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24] if identity else None)
        except (OSError, ValueError, subprocess.SubprocessError):
            row = dict(device=device, available=False, timestamp=int(time.time()))
        rows.append(row)
    return rows

def cpu_frequencies(root=Path("/sys/devices/system/cpu")):
    values = {}
    for p in root.glob("cpu[0-9]*/cpufreq/scaling_cur_freq"):
        try:
            values[p.parts[-3]] = int(p.read_text()) / 1000
        except (OSError, ValueError):
            continue
    return values

def throttle_counts(root=Path("/sys/devices/system/cpu")):
    values = {}
    for p in root.glob("cpu[0-9]*/thermal_throttle/*_throttle_count"):
        try:
            values[p.parts[-3]+":"+p.name] = int(p.read_text())
        except (OSError, ValueError):
            continue
    return values

def system():
    mem = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, value = line.split(":", 1)
        if key in ("MemTotal", "MemAvailable"):
            mem[key] = int(value.split()[0]) * 1024
    sensors = thermal_sensors()
    disk = shutil.disk_usage('/')
    return dict(memory_total=mem["MemTotal"], memory_used=mem["MemTotal"]-mem["MemAvailable"],
                temperature_c=cpu_temperature(sensors), thermal_sensors=sensors,
                disk_total=disk.total, disk_free=disk.free,
                cpu_frequency_mhz=cpu_frequencies(), throttle_counts=throttle_counts(),
                uptime_s=float(Path("/proc/uptime").read_text().split()[0]))

def open_db(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS totals (zone TEXT PRIMARY KEY, joules REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS history (ts INTEGER PRIMARY KEY, package_w REAL, core_w REAL)")
    db.execute("CREATE TABLE IF NOT EXISTS hardware (ts INTEGER NOT NULL, metric TEXT NOT NULL, value REAL NOT NULL, PRIMARY KEY(ts,metric))")
    db.execute("CREATE INDEX IF NOT EXISTS hardware_metric_ts ON hardware(metric,ts)")
    db.execute("CREATE TABLE IF NOT EXISTS storage_samples (ts INTEGER NOT NULL, disk_id TEXT NOT NULL, payload TEXT NOT NULL, PRIMARY KEY(ts,disk_id))")
    db.execute("CREATE INDEX IF NOT EXISTS storage_disk_ts ON storage_samples(disk_id,ts)")
    return db

def sample(previous, current, elapsed):
    result = {}
    if not 0 < elapsed <= 30:
        return result
    for key, (name, value, maximum) in current.items():
        if key not in previous or previous[key][0] != name or previous[key][2] != maximum:
            continue
        try:
            joules = delta_uj(previous[key][1], value, maximum) / 1e6
        except ValueError:
            continue
        result[key] = dict(name=name, watts=joules/elapsed, joules=joules)
    return result

def read_storage():
    try:
        data = json.loads(Path("/run/opensurround-storage/live.json").read_text())
        if not 0 <= time.time() - data["timestamp"] <= 900:
            return {"available": False, "reason": "Storage sample stale"}
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return {"available": False, "reason": "Optional SMART sampler not installed or running"}

def read_live():
    try:
        data = json.loads(LIVE.read_text())
        if not 0 <= time.time()-data["timestamp"] <= 20:
            return {"available": False, "reason": "Monitor sample stale"}
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return {"available": False, "reason": "Optional energy monitor not installed or running"}

def read_history(hours):
    if hours not in (1, 24, 168):
        raise ValueError("Invalid history window")
    step = {1:15, 24:300, 168:1800}[hours]
    try:
        with sqlite3.connect(f"file:{STATE / 'energy.sqlite'}?mode=ro", uri=True, timeout=1) as db:
            rows = db.execute("SELECT ts / ? * ?, AVG(package_w), AVG(core_w) FROM history WHERE ts >= ? GROUP BY ts / ? ORDER BY 1",
                              (step,step,int(time.time())-hours*3600,step)).fetchall()
        return {"available":True,"rows":rows}
    except (OSError, sqlite3.Error):
        return {"available":False,"rows":[]}

def test_energy(before, after):
    """Approximate whole-host RAPL energy during sampled test window."""
    if not before.get("available") or not after.get("available"):
        return {"available":False,"reason":"Energy monitor unavailable"}
    elapsed = after["timestamp"]-before["timestamp"]
    if elapsed <= 0 or not before.get("boot_id") or before.get("boot_id") != after.get("boot_id"):
        return {"available":False,"reason":"No comparable samples"}
    zones = {}
    for key, end in after.get("zones",{}).items():
        start = before.get("zones",{}).get(key)
        if not start or start["name"] != end["name"]:
            continue
        joules = (end["total_kwh"]-start["total_kwh"])*3.6e6
        if joules >= 0:
            zones[key] = {"name":end["name"],"joules":joules,"mean_w":joules/elapsed}
    return {"available":bool(zones),"sample_start":before["timestamp"],"sample_end":after["timestamp"],
            "elapsed_s":elapsed,"zones":zones,"scope":"whole processor, approximate sampled window; not isolated audio energy"}


ERROR_COUNTERS = frozenset(("Reported_Uncorrect", "Unexpect_Power_Loss_Ct", "Retired_Block_Count",
    "Reallocated_Event_Count", "Reallocated_Sector_Ct", "Current_Pending_Sector",
    "Offline_Uncorrectable", "media_errors", "unsafe_shutdowns"))
RETENTION_SECONDS = 30 * 86400

def hardware_metrics(data):
    metrics = {}
    def add(key, value):
        if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value):
            metrics[key] = value
    for key in ("cpu_percent", "temperature_c", "memory_used", "memory_total", "disk_free"):
        add(key, data.get(key))
    for row in data.get("thermal_sensors", []):
        add("thermal:"+row.get("sensor_id", row["driver"]+":"+row["label"]), row["temperature_c"])
    for key, value in data.get("cpu_frequency_mhz", {}).items():
        add("frequency:"+key, value)
    for key, value in data.get("throttle_counts", {}).items():
        add("throttle:"+key, value)
    for key,row in data.get('services',{}).items():
        for field in ('memory_bytes','cpu_one_core_pct'):
            add('service:'+key+':'+field,row.get(field))
    for key,row in data.get('disk_io',{}).items():
        for field,value in row.items(): add('diskio:'+key+':'+field,value)
    for key,value in data.get('throttle_increases',{}).items(): add('throttle_delta:'+key,value)
    return metrics

def record_hardware(db, data, storage):
    ts = data["timestamp"]
    db.executemany("INSERT OR REPLACE INTO hardware VALUES (?,?,?)",
                   ((ts,k,v) for k,v in hardware_metrics(data).items()))
    if storage.get("available"):
        for disk in storage.get("devices", []):
            if disk.get("available") and disk.get("disk_id"):
                db.execute("INSERT OR IGNORE INTO storage_samples VALUES (?,?,?)",
                           (disk["timestamp"],disk["disk_id"],json.dumps(disk)))
    db.execute("DELETE FROM hardware WHERE ts < ?", (ts-RETENTION_SECONDS,))
    db.execute("DELETE FROM storage_samples WHERE ts < ?", (ts-RETENTION_SECONDS,))

def smart_changes(previous, current):
    if not previous or not current or not current.get("disk_id") or previous.get("disk_id") != current["disk_id"]:
        return []
    warnings = []
    for key in sorted(ERROR_COUNTERS):
        a,b = previous.get("counters",{}).get(key),current.get("counters",{}).get(key)
        if isinstance(a,int) and isinstance(b,int) and b > a:
            warnings.append(dict(metric=key, previous=a, current=b, increase=b-a))
    return warnings

def read_hardware_history(hours, path=None, now=None):
    if hours not in (1,24,168,720):
        raise ValueError("Invalid history window")
    step = {1:15,24:300,168:1800,720:7200}[hours]
    path = path or STATE/"energy.sqlite"
    now = int(time.time()) if now is None else now
    try:
        with sqlite3.connect(f"file:{path}?mode=ro",uri=True,timeout=1) as db:
            rows = db.execute("SELECT ts / ? * ?, metric, AVG(value), MIN(value), MAX(value), COUNT(*) FROM hardware WHERE ts >= ? GROUP BY ts / ?, metric ORDER BY 1,2",
                              (step,step,now-hours*3600,step)).fetchall()
            disks = db.execute("SELECT ts,disk_id,payload FROM storage_samples WHERE ts >= ? ORDER BY ts",(now-hours*3600,)).fetchall()
        storage = {}
        for ts,identity,payload in disks:
            row = json.loads(payload)
            entry = storage.setdefault(identity, {"samples":[],"warnings":[]})
            previous = entry["samples"][-1] if entry["samples"] else None
            entry["warnings"].extend(dict(timestamp=ts,**w) for w in smart_changes(previous,row))
            entry["samples"].append(row)
        return {"available":True,"step":step,"rows":rows,"storage":storage}
    except (OSError,sqlite3.Error,ValueError):
        return {"available":False,"rows":[],"storage":{}}

def hardware_window(start, end, path=None):
    """Aggregated sampled host telemetry, not measurements of the audio thread."""
    path = path or STATE/"energy.sqlite"
    try:
        with sqlite3.connect(f"file:{path}?mode=ro",uri=True,timeout=1) as db:
            rows = db.execute("SELECT metric, MIN(value),AVG(value),MAX(value),COUNT(*) FROM hardware WHERE ts >= ? AND ts <= ? GROUP BY metric",(start,end)).fetchall()
        return {"available":bool(rows),"sample_start":start,"sample_end":end,
                "metrics":{k:dict(minimum=a,mean=b,maximum=c,samples=n) for k,a,b,c,n in rows},
                "scope":"15-second host samples; not realtime peaks or proof of throttling"}
    except (OSError,sqlite3.Error):
        return {"available":False,"metrics":{}}


# cgroup v2 service accounting includes child processes, without scanning command lines.
SERVICE_NAMES = ("opensurround-engine.service", "opensurround-dashboard.service",
                 "opensurround-energy.service", "opensurround-storage.service")

def service_counters(root=Path("/sys/fs/cgroup")):
    found = {}
    paths = list((root/"system.slice").glob("opensurround-*.service"))
    paths.extend(root.glob("user.slice/user-*.slice/user@*.service/app.slice/opensurround-*.service"))
    for p in paths:
        if p.name not in SERVICE_NAMES:
            continue
        try:
            stats = dict(line.split() for line in (p/"cpu.stat").read_text().splitlines())
            found[str(p.relative_to(root))] = dict(name=p.name, usage_usec=int(stats["usage_usec"]),
                memory_bytes=int((p/"memory.current").read_text()), identity=p.stat().st_ino)
        except (OSError,ValueError,KeyError):
            continue
    return found

def disk_counters(root=Path("/sys/block")):
    found = {}
    for p in root.iterdir():
        if not re.fullmatch(r"(sd[a-z]+|nvme[0-9]+n[0-9]+|mmcblk[0-9]+)",p.name):
            continue
        try:
            a = list(map(int,(p/"stat").read_text().split()))
            found[p.name] = dict(identity=p.resolve().stat().st_ino, reads=a[0], read_sectors=a[2],
                read_ms=a[3], writes=a[4], write_sectors=a[6], write_ms=a[7], busy_ms=a[9])
        except (OSError,ValueError,IndexError):
            continue
    return found

def resource_rates(previous,current,elapsed):
    out = {}
    for key,b in current.items():
        a = previous.get(key)
        if "usage_usec" in b:
            row = dict(name=b["name"],memory_bytes=b["memory_bytes"],cpu_one_core_pct=None)
        else:
            row = dict(read_bytes_s=None,write_bytes_s=None,read_latency_ms=None,write_latency_ms=None,busy_pct=None)
        if a and a["identity"]==b["identity"] and 0<elapsed<=30:
            if "usage_usec" in b:
                delta=b["usage_usec"]-a["usage_usec"]
                if delta>=0: row["cpu_one_core_pct"]=delta/elapsed/10000
            else:
                d={k:b[k]-a[k] for k in ("reads","read_sectors","read_ms","writes","write_sectors","write_ms","busy_ms")}
                if min(d.values())>=0:
                    row.update(read_bytes_s=d["read_sectors"]*512/elapsed,write_bytes_s=d["write_sectors"]*512/elapsed,
                        read_latency_ms=d["read_ms"]/d["reads"] if d["reads"] else None,
                        write_latency_ms=d["write_ms"]/d["writes"] if d["writes"] else None,
                        busy_pct=min(100,d["busy_ms"]/elapsed/10))
        out[key]=row
    return out

def throttle_increases(previous,current):
    return {k:v-previous[k] for k,v in current.items() if k in previous and v>previous[k]}

def low_load_baseline(path=None, now=None):
    """Candidate low-load baseline, not a verified idle or wall-power measurement."""
    path=path or STATE/"energy.sqlite"
    now=int(time.time()) if now is None else now
    try:
        with sqlite3.connect(f"file:{path}?mode=ro",uri=True,timeout=1) as db:
            n,mean=db.execute("SELECT COUNT(*),AVG(h.package_w) FROM history h JOIN hardware m ON h.ts=m.ts WHERE m.metric='cpu_percent' AND m.value<=10 AND h.ts>=? AND h.package_w IS NOT NULL",(now-86400,)).fetchone()
        return dict(available=n>=20,samples=n,mean_w=mean if n>=20 else None,scope="Last 24h; CPU <=10%; at least 20 samples; not verified idle")
    except (OSError,sqlite3.Error):
        return dict(available=False,samples=0,mean_w=None)

def main():
    db = open_db(STATE / "energy.sqlite")
    previous, ticks, start = counters(), cpu_ticks(), time.monotonic()
    last_history = 0
    services, disks, throttles = service_counters(), disk_counters(), throttle_counts()
    while True:
        time.sleep(INTERVAL)
        current, new_ticks, now = counters(), cpu_ticks(), time.monotonic()
        values = sample(previous, current, now-start)
        ts = int(time.time())
        total = new_ticks[0]-ticks[0]
        data = dict(available=True,timestamp=ts,boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),zones=values,**system(),
                    cpu_percent=max(0,min(100,100*(1-(new_ticks[1]-ticks[1])/total))) if total>0 else None)
        next_services, next_disks = service_counters(), disk_counters()
        data['services'] = resource_rates(services,next_services,now-start)
        data['disk_io'] = resource_rates(disks,next_disks,now-start)
        data['throttle_increases'] = throttle_increases(throttles,data['throttle_counts'])
        services,disks,throttles = next_services,next_disks,data['throttle_counts']
        with db:
            for key, value in values.items():
                db.execute("INSERT INTO totals VALUES (?,?) ON CONFLICT(zone) DO UPDATE SET joules=joules+excluded.joules",
                           (key+":"+value["name"],value["joules"]))
            totals = dict(db.execute("SELECT zone,joules FROM totals"))
            for key,value in values.items():
                value["total_kwh"] = totals[key+":"+value["name"]]/3.6e6
            if ts-last_history >= 15:
                package = [v["watts"] for v in values.values() if v["name"].startswith("package-")]
                core = [v["watts"] for v in values.values() if v["name"]=="core"]
                db.execute("INSERT OR REPLACE INTO history VALUES (?,?,?)",(ts,sum(package) if package else None,sum(core) if core else None))
                db.execute("DELETE FROM history WHERE ts < ?", (ts-8*86400,))
                record_hardware(db,data,read_storage())
                last_history=ts
        tmp = LIVE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        os.chmod(tmp,0o644)
        tmp.replace(LIVE)
        previous,ticks,start=current,new_ticks,now

if __name__ == "__main__":
    main()
