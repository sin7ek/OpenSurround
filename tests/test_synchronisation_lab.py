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
