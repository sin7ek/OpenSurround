"""Experimental bounded producer/consumer pipeline for finite PCM sources."""
import asyncio
import queue
import threading
import time
from .timing_monitor import MetricSeries

class PCMBuffer:
    """Single producer, single consumer; backpressure never discards audio."""
    def __init__(self, source, capacity, chunk_bytes):
        if not 1<=capacity<=1000 or chunk_bytes<=0:
            raise ValueError("Invalid PCM buffer dimensions")
        self.source=source
        self.queue=queue.Queue(capacity)
        self.chunk_bytes=chunk_bytes
        self.stop_event=threading.Event()
        self.done=threading.Event()
        self.error=None
        self.stats={"produced":0,"consumed":0,"high_water_chunks":0,
                    "backpressure_events":0,"underruns":0,"capacity_chunks":capacity}
        self.generation=MetricSeries()
        self.enqueue_wait=MetricSeries()
        self.thread=threading.Thread(target=self._produce,daemon=True)
    def start(self):
        self.thread.start()
    def _produce(self):
        try:
            iterator=iter(self.source)
            while not self.stop_event.is_set():
                started=time.monotonic()
                try: raw=next(iterator)
                except StopIteration: break
                self.generation.add((time.monotonic()-started)*1000)
                if self.stop_event.is_set():break
                if len(raw)!=self.chunk_bytes:
                    raise ValueError("Invalid PCM chunk size")
                ready=time.monotonic()
                blocked=False
                while not self.stop_event.is_set():
                    try:
                        self.queue.put((raw,ready),timeout=.02)
                        self.enqueue_wait.add((time.monotonic()-ready)*1000)
                        self.stats["produced"]+=1
                        self.stats["high_water_chunks"]=max(self.stats["high_water_chunks"],self.queue.qsize())
                        break
                    except queue.Full:
                        if not blocked:
                            self.stats["backpressure_events"]+=1
                            blocked=True
                if self.stop_event.is_set():break
        except Exception as exc:
            self.error=str(exc)
        finally:
            self.done.set()
    async def prefill(self, target, timeout=10):
        deadline=time.monotonic()+timeout
        while self.queue.qsize()<target and not self.done.is_set():
            if time.monotonic()>=deadline:raise RuntimeError("PCM prefill timeout")
            await asyncio.sleep(.005)
        if self.error:raise RuntimeError(self.error)
    async def take(self, timeout):
        deadline=time.monotonic()+timeout
        while True:
            try:
                item=self.queue.get_nowait()
                self.stats["consumed"]+=1
                return item
            except queue.Empty:
                if self.done.is_set():
                    if self.error:raise RuntimeError(self.error)
                    return None
                if time.monotonic()>=deadline:
                    self.stats["underruns"]+=1
                    raise RuntimeError("PCM producer underrun; timeline aborted")
                await asyncio.sleep(.001)
    async def close(self):
        self.stop_event.set()
        await asyncio.to_thread(self.thread.join,2)
        return not self.thread.is_alive()
    def report(self):
        return {**self.stats,"remaining_chunks":self.queue.qsize(),"worker_alive":self.thread.is_alive(),
                "generation_ms":self.generation.report() if not self.thread.is_alive() else None,
                "enqueue_wait_ms":self.enqueue_wait.report() if not self.thread.is_alive() else None}

class FixedScheduler:
    """Immutable origin, bounded lateness and bounded consecutive catch-up."""
    def __init__(self, chunk_ms, lead_ms, max_burst=4):
        self.period=chunk_ms/1000
        self.budget=lead_ms/1000
        self.max_burst=max_burst
        self.origin=None
        self.burst=0
        self.catchups=0
    def delay(self, count, now):
        if self.origin is None:self.origin=now
        due=self.origin+count*self.period
        late=now-due
        if late>self.budget:
            raise RuntimeError("Fixed timeline exceeded lateness budget")
        if late<=0:
            self.burst=0
            return -late
        self.catchups+=1
        self.burst+=1
        if self.burst>=self.max_burst:
            self.burst=0
            return self.period/2
        return 0

class TimestampGuard:
    def __init__(self,chunk_ms):
        self.step=chunk_ms*1000
        self.previous=None
        self.checked=0
        self.discontinuities=0
    def observe(self,value):
        if type(value) is not int:
            raise RuntimeError("Missing Sendspin timestamp")
        if self.previous is not None:
            self.checked+=1
            if value-self.previous!=self.step:
                self.discontinuities+=1
                raise RuntimeError("Sendspin timestamp discontinuity")
        self.previous=value
    def report(self):
        return {"checked_intervals":self.checked,"discontinuities":self.discontinuities}
