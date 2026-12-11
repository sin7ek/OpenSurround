import io
import sys
import wave
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from acoustic_session import reference, sweep_wav, analyze_capture
from acoustic_lab import AcousticLab


@pytest.mark.parametrize("kind", ["left","right","sub","combined"])
def test_wav(kind):
    with wave.open(io.BytesIO(sweep_wav(kind))) as w:
        assert (w.getframerate(),w.getnchannels(),w.getsampwidth()) == (48000,2,2)
        data = np.frombuffer(w.readframes(w.getnframes()),dtype="<i2").reshape(-1,2)
    if kind == "left":
        assert not data[:,1].any()
    elif kind == "right":
        assert not data[:,0].any()
    else:
        np.testing.assert_array_equal(data[:,0],data[:,1])


def test_session():
    x = reference("left")
    y = np.r_[np.zeros(48000), x*.5, np.zeros(48000*2)]
    result = analyze_capture(np.column_stack((y,y)), "left",0,
                             {"orientation":90,"points":[[20,2],[20000,2]]})
    assert result["correlation"] > .99
    np.testing.assert_allclose(np.median(np.asarray(result["points"])[20:-20,1]),-4.0206,atol=.2)


def test_missing_sweep():
    with pytest.raises(ValueError):
        analyze_capture(np.zeros((48000*8,2)),"left",0,None)


def test_volume_gate(tmp_path):
    with pytest.raises(ValueError,match="volume"):
        AcousticLab(tmp_path).start_sweep("left",0,90,False)
