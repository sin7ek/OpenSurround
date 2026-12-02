import hashlib
import numpy as np
import pytest
from opensurround.protocol_source import protocol_pcm,expected_hashes,validate_duration

def test_independent_stereo_hashes():
    raw=np.frombuffer(b"".join(protocol_pcm(1.5)),dtype="<i2").reshape(-1,8)
    assert raw.shape==(72000,8)
    assert len({hashlib.sha256(raw[:,i].tobytes()).hexdigest() for i in range(8)})==8
    hashes=expected_hashes(1.5,4)
    assert hashes==[hashlib.sha256(raw[:,i:i+2].tobytes()).hexdigest() for i in range(0,8,2)]
    assert len(set(hashes))==4
    assert hashes==expected_hashes(1.5,4)

def test_prerender_budget():
    validate_duration(300,"all")
    validate_duration(3600,"buffered")
    with pytest.raises(ValueError):
        validate_duration(900,"prerender")
    with pytest.raises(ValueError):
        validate_duration(3600,"all")
    with pytest.raises(ValueError):
        validate_duration(42,"live")
