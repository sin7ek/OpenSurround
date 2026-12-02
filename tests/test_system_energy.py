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
