import pytest
from opensurround import timing_monitor as tm

def test_full_duration_beyond_raw_cap(monkeypatch):
    monkeypatch.setattr(tm,"MAX_ROWS",2)
    m=tm.TimingMonitor(20,"buffered","anchored")
    m.begin(100)
    for i,slip in enumerate((.001,.002,.003,.250)):
        t=100+i*.02
        m.record(i,t,t,t,t+slip,t,slip,1000+i*20000,1)
    report=m.report()
    assert report["truncated"]
    assert len(report["chunks"])==2
    assert report["summary"]["chunks"]==4
    assert report["summary"]["trace_chunks"]==2
    assert report["summary"]["max_pacing_slip_ms"]==250
    assert report["summary"]["final_pacing_slip_ms"]==250
    assert report["summary"]["metrics"]["pacing_slip_ms"]["p50"]==2.5
    assert report["summary"]["top_pacing_spikes"][0][0]==3
    assert report["summary"]["metrics"]["commit_gap_ms"]["count"]==3

def test_percentiles_after_sample_cap(monkeypatch):
    monkeypatch.setattr(tm,"MAX_METRIC_SAMPLES",2)
    m=tm.MetricSeries()
    for v in (1,2,100): m.add(v)
    r=m.report()
    assert r["count"]==3
    assert r["max"]==100
    assert r["mean"]==pytest.approx(34.333)
    assert r["p99"] is None
    assert not r["percentiles_complete"]


def test_stage_metrics_survive_raw_trace_cap(monkeypatch):
    monkeypatch.setattr(tm,"MAX_ROWS",1)
    monkeypatch.setattr(tm,"MAX_SPIKES",2)
    m=tm.TimingMonitor(20,"buffered","anchored")
    m.begin(100)
    for i,delay in enumerate((.001,.002,.050,.003)):
        m.stage("routing_ms",delay,i)
        t=100+i*.02
        m.record(i,t,t,t,t+.001,t,.001,1000+i*20000,1)
    r=m.report()
    assert r["stage_metrics"]["routing_ms"]["count"]==4
    assert r["stage_metrics"]["routing_ms"]["max"]==50
    assert r["stage_metrics"]["routing_ms"]["p50"]==2.5
    assert [p["chunk"] for p in r["stage_spikes"]["routing_ms"]]==[2,3]
    assert len(r["chunks"])==1
