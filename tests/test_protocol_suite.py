import asyncio
import sys
from pathlib import Path
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from stress_controller import ProtocolConfig, protocol_suite
from opensurround import protocol_lab

def test_config():
    for kwargs in ({"endpoints":0},{"endpoints":True},{"render_mode":"invalid"},{"record_energy":1}):
        with pytest.raises(ValueError):
            ProtocolConfig(**kwargs)

def test_all_modes(monkeypatch):
    monkeypatch.setattr("opensurround.protocol_source.available_memory",lambda:8*1024**3)
    calls=[]
    async def fake(n,mode):
        calls.append((n,mode))
        return {"qualified":True,"render_mode":mode}
    monkeypatch.setattr(protocol_lab,"run_loopback",fake)
    points=[]
    result=asyncio.run(protocol_suite(ProtocolConfig(4,"all",False),points.append,lambda:False))
    assert calls==[(4,"live"),(4,"prerender"),(4,"buffered")]
    assert result["qualified"]
    assert points[-1]["completed"]==3
    assert all(not row["system_energy"]["available"] for row in result["runs"])

def test_failure_continues(monkeypatch):
    monkeypatch.setattr("opensurround.protocol_source.available_memory",lambda:8*1024**3)
    async def fake(n,mode):
        if mode=="live":
            raise RuntimeError("test error")
        return {"qualified":True,"render_mode":mode}
    monkeypatch.setattr(protocol_lab,"run_loopback",fake)
    result=asyncio.run(protocol_suite(ProtocolConfig(2,"all",False),lambda p:None,lambda:False))
    assert result["state"]=="failed"
    assert len(result["runs"])==3
    assert result["runs"][0]["error"]=="test error"

def test_cancel_before_start():
    result=asyncio.run(protocol_suite(ProtocolConfig(),lambda p:None,lambda:True))
    assert result["state"]=="cancelled"
    assert result["runs"]==[]


@pytest.mark.parametrize("seconds,budget,expected",[(900,256,["live","buffered"]),(3600,256,["live","buffered"]),(900,768,["live","prerender","buffered"]),(3600,3072,["live","prerender","buffered"])])
def test_long_comparison(monkeypatch,seconds,budget,expected):
    monkeypatch.setattr("opensurround.protocol_source.available_memory",lambda:8*1024**3)
    calls=[]
    async def fake(n,mode,duration,pattern,progress,**kwargs):
        calls.append(mode)
        return {"qualified":True,"render_mode":mode}
    monkeypatch.setattr(protocol_lab,"run_loopback",fake)
    points=[]
    result=asyncio.run(protocol_suite(ProtocolConfig(4,"all",False,seconds,"multichannel",budget),points.append,lambda:False))
    assert calls==expected
    assert result["qualified"]
    assert points[-1]["completed"]==len(expected)
    assert bool(result["skipped"])==("prerender" not in expected)


@pytest.mark.parametrize("kwargs",[
    {"producer_buffer_ms":0},{"producer_buffer_ms":501},{"producer_prefill_ms":501},
    {"producer_prefill_ms":True},{"send_ahead_ms":99},{"send_ahead_ms":3010},
    {"catchup_burst":0},{"catchup_burst":17}])
def test_invalid_pipeline_tuning(kwargs):
    with pytest.raises(ValueError):
        ProtocolConfig(**kwargs)

def test_custom_tuning_forwarded(monkeypatch):
    calls=[]
    async def fake(n,mode,**kwargs):
        calls.append((mode,kwargs["tuning"]))
        return {"qualified":True,"render_mode":mode}
    monkeypatch.setattr(protocol_lab,"run_loopback",fake)
    monkeypatch.setattr("opensurround.protocol_source.available_memory",lambda:8*1024**3)
    config=ProtocolConfig(render_mode="all",record_energy=False,producer_buffer_ms=1000,
        producer_prefill_ms=500,send_ahead_ms=500,catchup_burst=2)
    result=asyncio.run(protocol_suite(config,lambda p:None,lambda:False))
    assert result["qualified"]
    assert [mode for mode,_ in calls]==["live","prerender","buffered"]
    assert all(t==config.tuning() for _,t in calls)
    assert config.tuning().send_ahead_ms==500


def test_repetitions_and_injection(monkeypatch):
    calls=[]
    async def fake(n,mode,**kwargs):
        calls.append(kwargs["tuning"].injected_delay_ms)
        return {"qualified":True,"render_mode":mode}
    monkeypatch.setattr(protocol_lab,"run_loopback",fake)
    result=asyncio.run(protocol_suite(ProtocolConfig(repetitions=5,injected_delay_ms=250,record_energy=False),lambda p:None,lambda:False))
    assert calls==[250]*5
    assert [r["repetition"] for r in result["runs"]]==list(range(1,6))
    assert result["qualified"]

@pytest.mark.parametrize("kwargs",[{"repetitions":0},{"repetitions":6},{"injected_delay_ms":21},{"injected_delay_ms":20,"injected_delay_chunk":75}])
def test_invalid_experiment(kwargs):
    with pytest.raises(ValueError):
        ProtocolConfig(**kwargs)


def test_sweep_expected_failure(monkeypatch):
    async def fake(n,mode,seconds,pattern,progress,**kwargs):
        t=kwargs.get("tuning",ProtocolConfig().tuning())
        if t.injected_delay_ms>0 and t.send_ahead_ms-t.injected_delay_ms<=t.minimum_lead_ms:
            return {"qualified":False,"server_timing":{"master_timeline":{"failure":{"phase":"before","frame_offset":2880,"lead_us":-1000}},"timestamp_guard":{"discontinuities":0}}}
        return {"qualified":True}
    monkeypatch.setattr(protocol_lab,"run_loopback",fake)
    result=asyncio.run(protocol_suite(ProtocolConfig(seconds=10,pattern="multichannel",record_energy=False,sweep=True),lambda p:None,lambda:False))
    assert len(result["runs"])==30
    assert result["qualified"]
    assert any(r["experiment_outcome"]=="expected_fail" and not r["qualified"] for r in result["runs"])

@pytest.mark.parametrize("kwargs",[{"seconds":60},{"render_mode":"all"},{"repetitions":4}])
def test_sweep_restrictions(kwargs):
    with pytest.raises(ValueError):
        ProtocolConfig(**({"seconds":10,"pattern":"multichannel","sweep":True}|kwargs))


@pytest.mark.parametrize("kwargs",[{"experimental_low_latency":False},{"render_mode":"buffered"},{"minimum_lead_ms":50},{"pcm_chunk_ms":7}])
def test_invalid_low_latency(kwargs):
    with pytest.raises(ValueError):
        ProtocolConfig(**({"experimental_low_latency":True,"render_mode":"live","pattern":"multichannel","seconds":10,"minimum_lead_ms":10,"send_ahead_ms":40}|kwargs))

def test_low_latency_sweep(monkeypatch):
    calls=[]
    async def fake(n,mode,seconds,pattern,progress,**kwargs):
        t=kwargs["tuning"]
        calls.append((t.send_ahead_ms,t.injected_delay_ms))
        assert t.pcm_chunk_ms==10 and t.realtime_capture and t.sdk_warmup
        if t.injected_delay_ms and t.send_ahead_ms-t.injected_delay_ms<=t.minimum_lead_ms:
            return {"qualified":False,"server_timing":{"master_timeline":{"failure":{"phase":"before","frame_offset":1440,"lead_us":9000}},"timestamp_guard":{"discontinuities":0}}}
        return {"qualified":True}
    monkeypatch.setattr(protocol_lab,"run_loopback",fake)
    result=asyncio.run(protocol_suite(ProtocolConfig(render_mode="live",seconds=10,pattern="multichannel",record_energy=False,sweep=True,experimental_low_latency=True,minimum_lead_ms=10,pcm_chunk_ms=10,sdk_warmup=True,realtime_capture=True),lambda p:None,lambda:False))
    assert len(calls)==27 and result["qualified"]
    assert (20,0) in calls and (75,50) in calls
