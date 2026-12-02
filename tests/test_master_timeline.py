import pytest
from opensurround.master_timeline import MasterTimeline

class Clock:
    def __init__(self): self.now=1_000_000
    def now_us(self): return self.now

def test_delayed_commit_does_not_rebase():
    c=Clock()
    t=MasterTimeline(c,48000,1000)
    first=t.timestamp()
    t.check(first,"before")
    c.now+=33_322
    t.accept(first,first,960)
    assert t.timestamp()==first+20_000
    assert t.delay()==0
    assert t.report()["min_after_us"]==966678

def test_deadline_failure_does_not_advance():
    c=Clock()
    t=MasterTimeline(c,48000,1000)
    first=t.timestamp()
    c.now+=970_000
    with pytest.raises(RuntimeError,match="deadline"):
        t.accept(first,first,960)
    assert t.frames==0
    assert t.report()["failure"]["lead_us"]==30_000

def test_sdk_disagreement_is_rejected():
    c=Clock()
    t=MasterTimeline(c,48000,1000)
    first=t.timestamp()
    with pytest.raises(RuntimeError,match="explicit"):
        t.accept(first,first+1,960)
    assert t.frames==0

def test_sample_clock_and_pacing():
    c=Clock()
    t=MasterTimeline(c,44100,1000)
    first=t.timestamp()
    for _ in range(100):
        ts=t.timestamp()
        t.accept(ts,ts,441)
        c.now+=10000
    assert t.timestamp()==first+1_000_000
    assert t.delay()==0


def test_lead_windows_and_percentiles():
    c=Clock()
    t=MasterTimeline(c,48000,1000)
    for i in range(100):
        ts=t.timestamp()
        t.check(ts,"before")
        c.now+=250000 if i==3 else 1000
        t.accept(ts,ts,960)
        c.now=max(c.now,t.timestamp()-1000000)
    r=t.report()
    assert len(r["lead_windows"])==2
    assert r["lead_metrics_ms"]["after"]["count"]==100
    assert r["lead_windows"][0]["after_min_us"]==750000
    assert r["lead_metrics_ms"]["after"]["percentiles_complete"]


def test_recovery_requires_five_consecutive_commits():
    c=Clock()
    t=MasterTimeline(c,48000,1000)
    t.timestamp()
    t.begin_recovery()
    for i in range(5):
        ts=t.timestamp()
        c.now=ts-970000
        t.accept(ts,ts,960)
        assert (t.report()["recovery"]["elapsed_ms"] is not None)==(i==4)
    assert t.report()["recovery"]["elapsed_ms"]==110


@pytest.mark.parametrize("ms",[5,10,20,50])
def test_experimental_floor(ms):
    c=Clock()
    t=MasterTimeline(c,48000,75,ms*1000)
    ts=t.timestamp()
    c.now=ts-ms*1000
    assert t.check(ts,"before")==ms*1000
    c.now+=1
    with pytest.raises(RuntimeError,match="deadline"):
        t.check(ts,"before")

@pytest.mark.parametrize("ms",[5,10,15,20,25,40])
def test_variable_source_chunks_preserve_pcm(ms):
    from opensurround.protocol_source import protocol_pcm
    seconds=3 if ms==15 else 10
    assert b"".join(protocol_pcm(seconds,ms*48))==b"".join(protocol_pcm(seconds))


def test_incomplete_source_chunk_rejected():
    from opensurround.protocol_source import protocol_pcm
    with pytest.raises(ValueError,match="whole positive chunks"):
        list(protocol_pcm(10,15*48))


@pytest.mark.parametrize("lead",[20,30,40,50,75])
def test_isolated_engine_accepts_experimental_lead(lead):
    from opensurround.config import Config, EndpointConfig, PipelineTuning
    from opensurround.engine import Engine
    config=Config("lab","127.0.0.1",0,20,lead,False,False,(EndpointConfig("virtual","virtual",(0,1),match_client_id="virtual"),),True)
    tuning=PipelineTuning(experimental_low_latency=True,minimum_lead_ms=10,send_ahead_ms=lead)
    with pytest.raises(ValueError,match="Invalid reference engine timing"):
        Engine(config,None)
    assert Engine(config,None,experimental_tuning=tuning).config.buffer_lead_ms==lead
    from dataclasses import replace
    with pytest.raises(ValueError,match="isolated loopback"):
        Engine(replace(config,host="0.0.0.0"),None,experimental_tuning=tuning)
    with pytest.raises(ValueError,match="isolated loopback"):
        Engine(replace(config,port=8927),None,experimental_tuning=tuning)
