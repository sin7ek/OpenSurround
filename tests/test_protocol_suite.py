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
