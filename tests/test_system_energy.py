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
