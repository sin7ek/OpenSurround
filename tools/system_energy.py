"""Read-only Linux telemetry. Energy is package/core energy, not wall power."""
import json
import sqlite3
import time
from pathlib import Path
import os
import re
import subprocess
import shutil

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
                rows.append(dict(driver=driver, label=label, temperature_c=value))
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
            row.update(device=device, available=row["passed"] is not None, timestamp=int(time.time()))
        except (OSError, ValueError, subprocess.SubprocessError):
            row = dict(device=device, available=False, timestamp=int(time.time()))
        rows.append(row)
    return rows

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
                uptime_s=float(Path("/proc/uptime").read_text().split()[0]))

def open_db(path):
    db = sqlite3.connect(path)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS totals (zone TEXT PRIMARY KEY, joules REAL NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS history (ts INTEGER PRIMARY KEY, package_w REAL, core_w REAL)")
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

def main():
    db = open_db(STATE / "energy.sqlite")
    previous, ticks, start = counters(), cpu_ticks(), time.monotonic()
    last_history = 0
    while True:
        time.sleep(INTERVAL)
        current, new_ticks, now = counters(), cpu_ticks(), time.monotonic()
        values = sample(previous, current, now-start)
        ts = int(time.time())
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
                last_history=ts
        total = new_ticks[0]-ticks[0]
        data = dict(available=True,timestamp=ts,boot_id=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),zones=values,**system(),
                    cpu_percent=max(0,min(100,100*(1-(new_ticks[1]-ticks[1])/total))) if total>0 else None)
        tmp = LIVE.with_suffix(".tmp")
        tmp.write_text(json.dumps(data))
        os.chmod(tmp,0o644)
        tmp.replace(LIVE)
        previous,ticks,start=current,new_ticks,now

if __name__ == "__main__":
    main()
