import sys
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from devicefit_acoustic import analyse_fit, qualify, channel_metrics, public_profile
from opensurround.sync_signal import RATE, FIT_SLOT, fit_probe, fit_pcm

def test_isolated_pcm():
    pcm=np.frombuffer(b"".join(fit_pcm(5,2,960,"medium")),dtype="<i2").reshape(-1,8)
    assert len(pcm)==5*FIT_SLOT
    assert np.count_nonzero(np.delete(pcm,2,axis=1))==0
    assert not np.array_equal(fit_probe(2,0),fit_probe(2,1))

def test_fit_measured_drift():
    signal=np.random.default_rng(42).normal(0,0.00001,20*RATE)
    for i in range(5):
        start=2*RATE+i*FIT_SLOT+i*48
        x=fit_probe(2,i,"medium").astype(float)/32768
        signal[start:start+len(x)]+=x
    result=analyse_fit(signal,5,2,"medium")
    m=result["summary"][0]
    assert m["valid"]==5
    assert m["range_ms"]==pytest.approx(4,abs=.05)
    assert m["drift_ms_per_min"]==pytest.approx(20,abs=.05)

def test_qualification():
    rows=[{"cycle":i+1,"relative_ms":0,"quality":"good"} for i in range(20)]
    m=channel_metrics(rows,20,3)
    assert qualify(m)=="promising"
    assert qualify(m,reference=True)=="reference_only"
    rows=[{"cycle":i+1,"relative_ms":i*8,"quality":"good"} for i in range(20)]
    assert qualify(channel_metrics(rows,20,3))=="unstable"
    rows[0]["quality"]="missing"
    rows[0]["relative_ms"]=None
    assert channel_metrics(rows,20,3)["valid"]==19

def test_export_removes_local_identifiers():
    p={"devices":[{"client_id":"secret","player":"private name","qualification":"review","repeatability":[],"runs":[{"id":"local","started":1,"purpose":"fit"}]}]}
    result=public_profile(p)
    assert result["devices"][0]["runs"]==[{"purpose":"fit"}]
    assert "client_id" not in result["devices"][0]
    assert "player" not in result["devices"][0]
