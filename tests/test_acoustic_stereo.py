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


def test_stereo_diagnostics():
    from acoustic_stereo import stereo_diagnostics
    f=np.geomspace(20,20000,240)
    def run(kind, db):
        return dict(id=kind,kind=kind,mic_channel=0,calibration=90,
                    sweep_peak_dbfs=-18,points=np.column_stack((f,np.full_like(f,db))).tolist())
    l,r,c=run("left",-30),run("right",-32),run("combined",-35)
    result=stereo_diagnostics([l,r,c],25,200,6)
    assert abs(result["balance_db"]-2)<1e-8
    assert abs(result["combined_below_stronger"]["db"]+5)<1e-8
    import pytest
    with pytest.raises(ValueError):
        stereo_diagnostics([l,dict(r,sweep_peak_dbfs=-24)])
    with pytest.raises(ValueError):
        stereo_diagnostics([l,r,dict(c,metadata={"eq":"on"})])
    with pytest.raises(ValueError):
        stereo_diagnostics([l,l,r])


def test_spatial_analysis():
    from acoustic_stereo import spatial_analysis
    f=np.geomspace(20,20000,480)
    def run(id,db,position):
        return dict(id=id,kind="combined",mic_channel=0,calibration=90,
                    sweep_peak_dbfs=-18,metadata={"position":position,"eq":"off"},
                    points=np.column_stack((f,db)).tolist())
    peak=-peq_db(f,85,-6,2)
    a=run("a",peak-30,"MLP")
    b=run("b",peak-31,"Left")
    report=spatial_analysis([a,b],25,200,0,True)
    assert report["count"]==2
    assert report["persistent_peaks"]
    assert report["after"]<report["before"]
    assert all(v["after"]<=v["before"]+1e-8 for v in report["positions"])
    assert all(v["gain_db"]<0 for v in report["filters"])
    p=np.asarray(report["points"])
    assert np.all(p[:,1]>=p[:,2]-1e-8)
    assert np.all(p[:,1]<=p[:,3]+1e-8)
    np.testing.assert_allclose(p[:,5],1,atol=1e-8)
    with pytest.raises(ValueError):
        spatial_analysis([a,a])
    with pytest.raises(ValueError):
        spatial_analysis([a,dict(b,kind="left")])
    with pytest.raises(ValueError):
        spatial_analysis([a,dict(b,metadata={"eq":"on"})])


def test_spatial_no_boost_for_nulls():
    from acoustic_stereo import spatial_analysis
    f=np.geomspace(20,20000,480)
    db=peq_db(f,80,-9,3)-30
    runs=[dict(id=str(i),kind="combined",points=np.column_stack((f,db)).tolist()) for i in range(2)]
    report=spatial_analysis(runs,25,200,0,True)
    assert report["persistent_dips"]
    assert report["filters"]==[]


def test_hybrid_profile_simulator():
    from acoustic_stereo import spatial_analysis
    f=np.geomspace(20,20000,480)
    peak=-peq_db(f,85,-6,2)
    runs=[dict(id=str(i),kind="combined",points=np.column_stack((f,peak-30+i*.1)).tolist()) for i in range(5)]
    profiles=[{"name":"Flat","filters":[]},{"name":"Cut","filters":[{"frequency":85,"gain_db":-6,"q":2}]}]
    d=spatial_analysis(runs,25,200,0,True,strategy="hybrid",mlp_id="2",mlp_weight=60,tolerance=.5,profiles=profiles)
    np.testing.assert_allclose(d["weights"],[.1,.1,.6,.1,.1])
    assert d["weighted_after"]<=d["weighted_before"]
    assert all(p["after"]<=p["before"]+.5000001 for p in d["positions"])
    assert abs(d["simulations"][0]["weighted"]-d["weighted_before"])<1e-8
    assert d["simulations"][1]["weighted"]<d["simulations"][0]["weighted"]
    assert len(d["filters"])<=3
    with pytest.raises(ValueError):
        spatial_analysis(runs,strategy="hybrid",mlp_id="missing")
    with pytest.raises(ValueError):
        spatial_analysis(runs,profiles=[{"name":"Boost","filters":[{"frequency":85,"gain_db":6,"q":2}]}])
