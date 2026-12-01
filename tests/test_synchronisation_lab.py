import sys
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from synchronisation_lab import analyse
from opensurround.sync_signal import RATE, CHANNELS, SLOT, CYCLE, probe

def recording(missing=None):
    rng = np.random.default_rng(42)
    samples = rng.normal(0,0.00005,(17*RATE,2))
    delays = [0,48,96,-48,192,240,-96]
    for cycle in range(2):
        for slot,channel in enumerate(CHANNELS):
            if channel == missing:
                continue
            start = RATE+cycle*CYCLE+slot*SLOT+delays[slot]
            x = probe(channel).astype(float)/32768*.2
            samples[start:start+len(x),0] += x
    return samples, delays

def test_known_relative_delays():
    samples,delays=recording()
    result=analyse(samples,2,0)
    assert result["complete"]
    for row,delay in zip(result["summary"],delays):
        assert row["median_ms"] == pytest.approx(delay*1000/RATE,abs=.05)
        assert row["jitter_ms"] == pytest.approx(0,abs=.05)

def test_missing_probe():
    samples,_=recording(missing=7)
    result=analyse(samples,2,0)
    assert not result["complete"]
    assert result["summary"][-1]["valid"]==0

def test_clipping_rejected():
    samples,_=recording()
    samples[0,0]=1
    with pytest.raises(ValueError,match="clipped"):
        analyse(samples,2,0)

def test_probe_levels():
    from opensurround.sync_signal import PEAK_LEVELS
    for level,peak in PEAK_LEVELS.items():
        assert np.max(np.abs(probe(0,level))) == peak

def test_pairwise_and_quality():
    samples,delays=recording()
    result=analyse(samples,2,0)
    assert len(result["pairwise"]) == 21
    pair=next(p for p in result["pairwise"] if p["reference"]=="SL" and p["channel"]=="HL")
    assert pair["median_ms"] == pytest.approx((delays[5]-delays[3])*1000/RATE,abs=.05)
    assert result["quality_pass"]
    assert all(r["drift_ms_per_min"] is None for r in result["summary"])

def test_extended_pcm():
    from opensurround.sync_signal import sync_pcm
    assert sum(map(len,sync_pcm(20,960,"medium"))) == 20*CYCLE*16

def test_drift():
    samples=np.zeros((24*RATE,2))
    for cycle in range(3):
        for slot,ch in enumerate(CHANNELS):
            start=RATE+cycle*CYCLE+slot*SLOT+(cycle*48 if ch==2 else 0)
            x=probe(ch).astype(float)/32768
            samples[start:start+len(x),0]=x
    result=analyse(samples,3,0)
    center=next(r for r in result["summary"] if r["channel"]=="C")
    assert center["drift_ms_per_min"] == pytest.approx(60/7,abs=.05)

def test_level_balance_attenuation_only():
    from synchronisation_lab import level_balance
    endpoints = [
        {"client_id":"a","player":"Front","channels":[0,1],"gain_db":0},
        {"client_id":"b","player":"Center","channels":[2,3],"gain_db":-2},
        {"client_id":"c","player":"Rear","channels":[4,5],"gain_db":0},
        {"client_id":"d","player":"Height","channels":[6,7],"gain_db":0},
    ]
    rows = [{"channel":name,"signal_rms_dbfs":db,"quality":"good",
             "estimated_snr_db":20} for name,db in
            zip(("FL","FR","C","SL","SR","HL","HR"),(-40,-40,-46,-42,-42,-36,-36))
            for _ in range(3)]
    result={"observations":rows,"engine_start":{"endpoints":endpoints}}
    balance=level_balance(result)
    assert balance["eligible"]
    assert balance["target_dbfs"] == -46
    assert [r["gain_db"] for r in balance["endpoints"]] == [-6,-2,-4,-10]
    rows[0]["quality"]="low_confidence"
    assert not level_balance(result)["eligible"]
