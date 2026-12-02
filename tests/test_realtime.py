import asyncio
import time
import pytest
from opensurround.realtime import PCMBuffer, FixedScheduler, TimestampGuard

def test_buffer_order_and_backpressure():
    async def run():
        b=PCMBuffer((bytes([i])*16 for i in range(20)),3,16)
        b.start()
        try:
            await b.prefill(3)
            await asyncio.sleep(.06)
            out=[]
            while (item:=await b.take(1)) is not None:
                out.append(item[0][0])
            assert out==list(range(20))
            assert b.report()["high_water_chunks"]<=3
            assert b.report()["backpressure_events"]>=1
        finally:
            assert await b.close()
    asyncio.run(run())

def test_underrun_is_explicit():
    def source():
        yield b"x"*16
        time.sleep(.15)
        yield b"y"*16
    async def run():
        b=PCMBuffer(source(),2,16)
        b.start()
        try:
            await b.prefill(1)
            assert await b.take(.1)
            with pytest.raises(RuntimeError,match="underrun"):
                await b.take(.01)
            assert b.report()["underruns"]==1
        finally:await b.close()
    asyncio.run(run())

def test_bad_chunk_fails():
    async def run():
        b=PCMBuffer(iter([b"x"]),2,16)
        b.start()
        try:
            with pytest.raises(RuntimeError,match="chunk size"):
                await b.prefill(1)
        finally:await b.close()
    asyncio.run(run())

def test_fixed_origin_and_burst():
    s=FixedScheduler(20,1000,max_burst=2)
    assert s.delay(1,10)==pytest.approx(.02)
    assert s.delay(2,10.1)==0
    assert s.delay(3,10.11)==pytest.approx(.01)
    assert s.delay(10,10.19)==pytest.approx(.01)
    assert s.origin==10
    with pytest.raises(RuntimeError,match="lateness"):
        s.delay(11,12)

def test_timestamp_guard():
    g=TimestampGuard(20)
    g.observe(100000)
    g.observe(120000)
    with pytest.raises(RuntimeError,match="discontinuity"):
        g.observe(160000)
    report=g.report()
    assert report["checked_intervals"]==2 and report["discontinuities"]==1
    assert report["failure"]["delta_us"]==20000
    assert report["failure"]["chunk"]==2

def test_timestamp_missing():
    with pytest.raises(RuntimeError,match="Missing"):
        TimestampGuard(20).observe(None)


def test_producer_stage_accounting():
    async def run():
        b=PCMBuffer(iter([b"x"*16]*4),2,16)
        b.start()
        try:
            while await b.take(1) is not None:
                pass
        finally:
            assert await b.close()
        report=b.report()
        assert report["generation_ms"]["count"]==4
        assert report["enqueue_wait_ms"]["count"]==4
        assert report["generation_ms"]["max"]>=0
        assert report["enqueue_wait_ms"]["max"]>=0
    asyncio.run(run())


@pytest.mark.parametrize("delta",[-1,1,-20000,20000])
def test_guard_reports_strict_preroll_discontinuity(delta):
    g=TimestampGuard(20)
    g.observe(100000,chunk=0,preroll_chunks=50,commit_ms=1.5)
    with pytest.raises(RuntimeError,match="discontinuity"):
        g.observe(120000+delta,chunk=1,preroll_chunks=50,commit_ms=2.5)
    failure=g.report()["failure"]
    assert failure["expected_us"]==120000
    assert failure["actual_us"]==120000+delta
    assert failure["delta_us"]==delta
    assert failure["phase"]=="preroll"
    assert failure["source_ms"]==20
    assert failure["commit_ms"]==2.5

def test_guard_keeps_late_failure_beyond_startup_limit():
    g=TimestampGuard(20)
    for i in range(100):
        g.observe(100000+i*20000,chunk=i,preroll_chunks=50)
    with pytest.raises(RuntimeError,match="discontinuity"):
        g.observe(2100001,chunk=100,preroll_chunks=50)
    r=g.report()
    assert len(r["startup"])==64
    assert r["failure"]["phase"]=="streaming"
    assert r["failure"]["delta_us"]==1
    assert r["observed_chunks"]==101

def test_guard_missing_value_is_diagnostic():
    g=TimestampGuard(20)
    with pytest.raises(RuntimeError,match="Missing"):
        g.observe(None,chunk=0,preroll_chunks=50)
    assert g.report()["failure"]["reason"]=="missing_timestamp"
