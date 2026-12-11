import sys
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from acoustic_stereo import sweep, transfer, peq_db, recommend_cuts


def test_sweep_relative_gain_and_calibration():
    x = sweep(seconds=1)
    y = np.r_[np.zeros(100), x * .5, np.zeros(200)]
    f, db = transfer(x, y, [[20, 2], [20000, 2]])
    selected = (f > 100) & (f < 10000)
    np.testing.assert_allclose(np.median(db[selected]), -4.0206, atol=.1)
    assert np.max(np.abs(x)) <= 10 ** (-30 / 20)


def test_reject_clipping():
    x = sweep(seconds=1)
    with pytest.raises(ValueError):
        transfer(x, np.ones_like(x))


def test_cut_only():
    f = np.geomspace(20, 300, 256)
    m = -peq_db(f, 45, -5, 3)
    result = recommend_cuts(f, m, np.zeros_like(f), [45], [3])
    assert result[0] == dict(frequency=45., q=3., gain_db=-5.)
    assert recommend_cuts(f, -m, np.zeros_like(f), [45], [3]) == []


def test_candidate_analysis():
    from acoustic_stereo import analyze_candidates
    f=np.geomspace(20,20000,240)
    peak=-peq_db(f,80,-6,2)
    def run(id, values):
        return dict(id=id,label=id,kind="combined",mic_channel=0,calibration=90,
                    sweep_peak_dbfs=-18,points=np.column_stack((f,values)).tolist())
    a=run("a",peak-30)
    b=run("b",np.zeros_like(f)-35)
    result=analyze_candidates([a,b],"a",30,200,0,True)
    assert result["ranking"][0]["id"]=="b"
    assert result["after"]<result["before"]
    assert all(-6<=v["gain_db"]<0 for v in result["filters"])
    assert len(result["filters"])<=3
    with pytest.raises(ValueError):
        analyze_candidates([a,dict(b,kind="sub")],"a",30,200,0)
    with pytest.raises(ValueError):
        analyze_candidates([a,b],"a",200,30,0)
