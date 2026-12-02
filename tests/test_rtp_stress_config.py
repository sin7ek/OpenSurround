import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from stress_controller import RtpConfig

@pytest.mark.parametrize("implementation",["python","rust"])
def test_rtp_config_valid(implementation):
    c=RtpConfig(implementation=implementation,endpoints=6,seconds=60,packet_us=1000,lead_ms=5)
    assert c.endpoints==6

@pytest.mark.parametrize("kwargs",[
    {"implementation":"other"},{"endpoints":7},{"endpoints":True},{"seconds":1},
    {"packet_us":15000},{"lead_ms":1},{"repetitions":6},{"seconds":10,"packet_us":3000},
    {"seconds":10,"packet_us":7500},
])
def test_rtp_config_invalid(kwargs):
    with pytest.raises(ValueError):
        RtpConfig(**kwargs)
