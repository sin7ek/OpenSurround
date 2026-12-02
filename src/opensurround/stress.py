"""Local pipeline stress tests; no Sendspin network or acoustic claims."""
import asyncio
import hashlib
import time
from dataclasses import dataclass
from .realtime import PCMBuffer, FixedScheduler, TimestampGuard

@dataclass(frozen=True)
class StressConfig:
    seconds: int = 60
    channels: int = 8
    buffer_ms: int = 500
    delay_ms: int = 0
    delay_every: int = 100
    chunk_ms: int = 20

    def __post_init__(self):
        if type(self.seconds) is not int or not 1 <= self.seconds <= 3600:
            raise ValueError("Duration must be 1–3600 seconds")
        if self.channels not in (2,6,8) or self.buffer_ms not in (100,250,500,1000,2000):
            raise ValueError("Invalid channel count or buffer")
        if self.delay_ms not in (0,20,50,100,200,400) or self.chunk_ms != 20:
            raise ValueError("Invalid delay or chunk size")
        if type(self.delay_every) is not int or not 1 <= self.delay_every <= 10000:
            raise ValueError("Invalid delay cadence")

class VirtualReceiver:
    """Validate sequence and deterministic PCM content, retain only digest."""
    def __init__(self):
        self.count = 0
        self.digest = hashlib.sha256()
    def accept(self, index, raw):
        if index != self.count:
            raise RuntimeError("Virtual receiver sequence error")
        self.digest.update(raw)
        self.count += 1

async def run_stress(config, progress=lambda value:None, cancelled=lambda:False):
    c = config
    count = c.seconds * 1000 // c.chunk_ms
    size = 48000 * c.chunk_ms // 1000 * c.channels * 2
    capacity = (c.buffer_ms+c.chunk_ms-1)//c.chunk_ms
    def source():
        for i in range(count):
            if i and i % c.delay_every == 0:
                time.sleep(c.delay_ms/1000)
            yield (i%65536).to_bytes(2,"little")*(size//2)
    buffer = PCMBuffer(source(),capacity,size)
    scheduler = FixedScheduler(c.chunk_ms,1000)
    guard = TimestampGuard(c.chunk_ms)
    receiver = VirtualReceiver()
    history = []
    error = None
    state = "completed"
    max_slip = 0.0
    start = time.monotonic()
    buffer.start()
    try:
        await buffer.prefill(min(capacity,count))
        scheduler.origin = time.monotonic()
        for i in range(count):
            if cancelled():
                state = "cancelled"
                break
            await asyncio.sleep(scheduler.delay(i,time.monotonic()))
            item = await buffer.take(c.chunk_ms/1000)
            if item is None:
                raise RuntimeError("Unexpected EOF")
            raw,_ = item
            if raw != (i%65536).to_bytes(2,"little")*(size//2):
                raise RuntimeError("PCM integrity error")
            receiver.accept(i,raw)
            guard.observe(i*c.chunk_ms*1000)
            slip = max(0,(time.monotonic()-scheduler.origin-i*c.chunk_ms/1000)*1000)
            max_slip = max(max_slip,slip)
            if i%50==0 or i==count-1:
                point = dict(seconds=round(time.monotonic()-scheduler.origin,3),
                             chunks=receiver.count,buffer_ms=buffer.queue.qsize()*c.chunk_ms,
                             slip_ms=round(slip,3),underruns=buffer.stats["underruns"])
                history.append(point)
                progress(point)
    except RuntimeError as exc:
        error = str(exc)
        state = "failed"
    finally:
        closed = await buffer.close()
    report = buffer.report()
    passed = state=="completed" and receiver.count==count and closed and not report["underruns"] and not guard.discontinuities
    return dict(state=state,error=error,qualified=passed,expected_chunks=count,received_chunks=receiver.count,
                digest=receiver.digest.hexdigest(),max_slip_ms=max_slip,elapsed_s=time.monotonic()-start,
                buffer=report,timestamps=guard.report(),history=history,
                scope="local PCM producer/scheduler/virtual sink; timestamps synthetic, no network or acoustic validation")
