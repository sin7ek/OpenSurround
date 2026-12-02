import asyncio
import pytest
from opensurround.stress import StressConfig, run_stress, VirtualReceiver

def test_local_pipeline():
    result = asyncio.run(run_stress(StressConfig(seconds=1,channels=2)))
    assert result["qualified"]
    assert result["received_chunks"] == 50
    assert result["buffer"]["underruns"] == 0
    assert result["timestamps"]["checked_intervals"] == 49

def test_cancel():
    result = asyncio.run(run_stress(StressConfig(seconds=1),cancelled=lambda:True))
    assert result["state"] == "cancelled"
    assert not result["qualified"]
    assert not result["buffer"]["worker_alive"]

def test_limits():
    for kwargs in ({"seconds":3601},{"channels":3},{"buffer_ms":0},{"delay_ms":99}):
        with pytest.raises(ValueError):
            StressConfig(**kwargs)

def test_sequence():
    with pytest.raises(RuntimeError,match="sequence"):
        VirtualReceiver().accept(1,b"x")
