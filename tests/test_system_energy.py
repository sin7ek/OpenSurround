import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from system_energy import delta_uj, sample, counters, test_energy as window_energy

def test_wrap():
    assert delta_uj(95, 5, 100) == 10
    assert delta_uj(10, 20, 100) == 10
    with pytest.raises(ValueError):
        delta_uj(100, 0, 100)

def test_missing(tmp_path):
    assert counters(tmp_path) == {}
    assert sample({}, {}, 5) == {}

def test_sample():
    a = {"p": ("package-0", 1000000, 100000000)}
    b = {"p": ("package-0", 5000000, 100000000)}
    assert sample(a,b,5)["p"]["watts"] == 0.8
    assert sample(a,b,100) == {}

def test_window():
    a = dict(available=True, timestamp=10, boot_id="a", zones={"p":{"name":"package-0","total_kwh":0}})
    b = dict(available=True, timestamp=20, boot_id="a", zones={"p":{"name":"package-0","total_kwh":10/3.6e6}})
    assert window_energy(a,b)["zones"]["p"]["mean_w"] == pytest.approx(1)
    assert not window_energy(a,{**b,"boot_id":"b"})["available"]

from system_energy import (open_db, record_hardware, read_hardware_history, hardware_window,
                           smart_changes, parse_smart, thermal_sensors, cpu_temperature)

def test_hardware_migration_and_history(tmp_path):
    p=tmp_path/"energy.sqlite"
    db=open_db(p)
    db.execute("INSERT INTO history VALUES (?,?,?)",(1000,1.3,.5))
    disk={"available":True,"disk_id":"disk-a","timestamp":1000,"counters":{"Reported_Uncorrect":6634}}
    data={"timestamp":1000,"cpu_percent":40,"temperature_c":48,"memory_used":100}
    record_hardware(db,data,{"available":True,"devices":[disk]})
    record_hardware(db,{**data,"timestamp":1015,"cpu_percent":60},{"available":True,"devices":[disk]})
    record_hardware(db,{**data,"timestamp":1300},{"available":True,"devices":[{**disk,"timestamp":1300,"counters":{"Reported_Uncorrect":6635}}]})
    db.commit()
    assert db.execute("SELECT package_w FROM history").fetchone()[0]==1.3
    assert db.execute("SELECT COUNT(*) FROM storage_samples").fetchone()[0]==2
    history=read_hardware_history(1,p,1300)
    assert history["available"]
    assert history["storage"]["disk-a"]["warnings"][0]["increase"]==1
    window=hardware_window(1000,1015,p)
    assert window["metrics"]["cpu_percent"]=={"minimum":40,"mean":50,"maximum":60,"samples":2}
    assert not hardware_window(1500,1600,p)["available"]
    db.close()

def test_smart_no_false_increase_after_swap_or_reset():
    a={"disk_id":"a","counters":{"Reported_Uncorrect":6634}}
    assert not smart_changes(a,{"disk_id":"b","counters":{"Reported_Uncorrect":9999}})
    assert not smart_changes(a,{"disk_id":"a","counters":{"Reported_Uncorrect":0}})
    assert not smart_changes(a,a)

def test_kingston_normalized_life_and_temperature():
    d={"smart_status":{"passed":True},"temperature":{"current":38},
       "power_on_time":{"hours":14873},"ata_smart_attributes":{"table":[
       {"name":"SSD_Life_Left","value":99,"raw":{"value":0}},
       {"name":"Reported_Uncorrect","raw":{"value":6634}}]}}
    result=parse_smart(d)
    assert result["life_indicator"]==99
    assert result["temperature_c"]==38
    assert result["power_on_hours"]==14873
    assert result["counters"]["Reported_Uncorrect"]==6634

def test_thermal_discovery_and_cpu_selection(tmp_path):
    for name,driver,label,value in [("hwmon4","coretemp","Core 2",48000),("hwmon1","iwlwifi_1","temp1",55000)]:
        p=tmp_path/name
        p.mkdir()
        (p/"name").write_text(driver)
        (p/"temp1_input").write_text(str(value))
        (p/"temp1_label").write_text(label)
    rows=thermal_sensors(tmp_path)
    assert len(rows)==2
    assert cpu_temperature(rows)==48


from system_energy import resource_rates, throttle_increases, low_load_baseline, service_counters, disk_counters

def test_resource_rates_and_reset():
    a={"service":{"name":"engine","identity":1,"usage_usec":1000000,"memory_bytes":100}}
    b={"service":{"name":"engine","identity":1,"usage_usec":3500000,"memory_bytes":200}}
    assert resource_rates(a,b,5)["service"]["cpu_one_core_pct"]==50
    assert resource_rates(a,b,5)["service"]["memory_bytes"]==200
    assert resource_rates(a,{"service":{**b["service"],"identity":2}},5)["service"]["cpu_one_core_pct"] is None
    assert resource_rates(b,a,5)["service"]["cpu_one_core_pct"] is None
    assert resource_rates(a,b,60)["service"]["cpu_one_core_pct"] is None

def test_disk_rates():
    a={"sda":dict(identity=1,reads=10,read_sectors=100,read_ms=30,writes=5,write_sectors=50,write_ms=20,busy_ms=100)}
    b={"sda":dict(identity=1,reads=12,read_sectors=120,read_ms=36,writes=5,write_sectors=50,write_ms=20,busy_ms=150)}
    row=resource_rates(a,b,5)["sda"]
    assert row["read_bytes_s"]==2048
    assert row["read_latency_ms"]==3
    assert row["write_latency_ms"] is None
    assert row["busy_pct"]==1

def test_throttle_increases():
    assert throttle_increases({"core":5,"reset":8},{"core":7,"reset":0,"new":8})=={"core":2}

def test_low_load_baseline(tmp_path):
    p=tmp_path/"energy.sqlite"
    db=open_db(p)
    for i in range(20):
        ts=1000+i*15
        db.execute("INSERT INTO history VALUES (?,?,?)",(ts,0.8,0.2))
        record_hardware(db,{"timestamp":ts,"cpu_percent":5},{})
    db.execute("INSERT INTO history VALUES (?,?,?)",(1400,4,.5))
    record_hardware(db,{"timestamp":1400,"cpu_percent":90},{})
    db.commit()
    assert low_load_baseline(p,1400)["mean_w"]==pytest.approx(.8)
    db.close()
    assert not low_load_baseline(tmp_path/"missing.sqlite",1400)["available"]

def test_resource_discovery(tmp_path):
    p=tmp_path/"system.slice"/"opensurround-energy.service"
    p.mkdir(parents=True)
    (p/"cpu.stat").write_text("usage_usec 123\nuser_usec 100\n")
    (p/"memory.current").write_text("4096")
    assert next(iter(service_counters(tmp_path).values()))["memory_bytes"]==4096
    disk=tmp_path/"sda"
    disk.mkdir()
    (disk/"stat").write_text("1 0 2 3 4 0 5 6 0 7 8")
    assert disk_counters(tmp_path)["sda"]["busy_ms"]==7
