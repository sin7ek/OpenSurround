from opensurround.network_model import NetworkConfig, simulate
import pytest

def test_clean():
    r=simulate(NetworkConfig(seconds=10,drift_ppm=0))
    assert r["qualified"]
    assert r["max_skew_ms"]==0
    assert all(x["delivered"]==500 for x in r["endpoints"])

def test_repeatable():
    c=NetworkConfig(seconds=10,jitter_ms=20)
    assert simulate(c)==simulate(c)

def test_late():
    r=simulate(NetworkConfig(seconds=2,latency_ms=200,jitter_ms=0,lead_ms=20))
    assert not r["qualified"]
    assert all(x["late"]==100 for x in r["endpoints"])

def test_clock_correction():
    uncorrected=simulate(NetworkConfig(seconds=10,drift_ppm=500,sync_seconds=0))
    corrected=simulate(NetworkConfig(seconds=10,drift_ppm=500,sync_seconds=1))
    assert uncorrected["max_skew_ms"]>9
    assert corrected["max_skew_ms"]<1
    assert corrected["qualified"]

def test_outage_isolated():
    r=simulate(NetworkConfig(seconds=10,outage_ms=1000,drift_ppm=0))
    assert r["endpoints"][0]["outage"]>0
    assert r["recovery_ok"]
    assert all(x["delivered"]==500 for x in r["endpoints"][1:])

def test_cancel_and_limits():
    assert simulate(NetworkConfig(),cancelled=lambda:True)["state"]=="cancelled"
    with pytest.raises(ValueError):
        NetworkConfig(endpoints=99)
