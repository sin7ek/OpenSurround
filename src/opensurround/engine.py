"""Persistent reference engine; control is local to the service user."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import signal
import time
import math
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import numpy as np
from aiosendspin.server import AudioFormat

from .config import load_config
from .sync_signal import sync_pcm, level_pcm, fit_pcm, stereo_fit_pcm, stereo_schedule, CHANNELS, PEAK_LEVELS, MAX_CYCLES
from .realtime import PCMBuffer, FixedScheduler, TimestampGuard
from .master_timeline import MasterTimeline
from .timing_monitor import TimingMonitor, render_pcm, cpu_snapshot, cpu_delta
from .routing import gain_int16, split_int16_interleaved
from .server import create_server, _approve_encrypted_client, _make_feeder

LOG = logging.getLogger("opensurround.engine")


class Engine:
    def __init__(self, config, server, *, experimental_tuning=None):
        if not config.strict_client_ids:
            raise ValueError("Persistent engine requires distinct explicit client IDs")
        if any(not 0 <= c < 8 for ep in config.endpoints for c in ep.source_channels):
            raise ValueError("Reference engine requires channels 0–7")
        minimum_lead=100
        if experimental_tuning is not None:
            if (not experimental_tuning.experimental_low_latency or config.host!="127.0.0.1" or config.port!=0
                    or config.chunk_ms!=experimental_tuning.pcm_chunk_ms
                    or config.buffer_lead_ms!=experimental_tuning.send_ahead_ms):
                raise ValueError("Experimental timing requires matching isolated loopback configuration")
            minimum_lead=20
        if not 5 <= config.chunk_ms <= 100 or not minimum_lead <= config.buffer_lead_ms <= 3000:
            raise ValueError("Invalid reference engine timing")
        self.config = config
        self.server = server
        self.channels = {ep.match_client_id: uuid4() for ep in config.endpoints}
        self.group = None
        self.task = None
        self.lock = asyncio.Lock()
        self.previous = {}
        self.names = {}
        self.stats = {ep.match_client_id: {"connects": 0, "disconnects": 0,
                     "last_connected": None, "last_disconnected": None} for ep in config.endpoints}
        self.result = None
        self.started = None
        self.test = None
        self.timing = None

    def connected(self):
        return {str(c.client_id): c for c in self.server.connected_clients
                if str(c.client_id) in self.channels and c.is_connected}

    async def reconcile(self):
        clients = self.connected()
        for cid, stat in self.stats.items():
            current = clients.get(cid)
            connection = current.connection if current else None
            previous = self.previous.get(cid)
            if connection is previous:
                continue
            if previous is not None:
                stat["disconnects"] += 1
                stat["last_disconnected"] = time.time()
            if connection is not None:
                self.names[cid] = current.name
                stat["connects"] += 1
                stat["last_connected"] = time.time()
                if self.config.auto_trust_unpaired:
                    await _approve_encrypted_client(self.server, current)
            self.previous[cid] = connection

        # Do not recreate an empty group mid-playback: losing all players ends
        # this test rather than starting an unrelated timeline.
        if self.group is None or not self.group.clients:
            if self.task and not self.task.done():
                return
            self.group = next(iter(clients.values())).group if clients else None
        if self.group is not None:
            for client in clients.values():
                if client not in self.group.clients:
                    await self.group.add_client(client)
                    LOG.info("Endpoint joined group: %s (%s)", client.name, client.client_id)

    def status(self):
        clients = self.connected()
        active = self.task is not None and not self.task.done()
        rows = []
        for ep in self.config.endpoints:
            cid = ep.match_client_id
            client = clients.get(cid)
            rows.append({"name": ep.name, "client_id": cid,
                         "player": client.name if client else self.names.get(cid, ep.match_name),
                         "connected": client is not None,
                         "in_group": bool(client and self.group and client in self.group.clients),
                         "channels": ep.source_channels, "gain_db":ep.gain_db,
                         "delay_ms":ep.delay_ms, **self.stats[cid]})
        return {"available": True, "active": active, "test": self.test,
                "started": self.started, "result": self.result,
                "endpoints": rows, "connected_count": len(clients),
                "buffer_lead_ms": self.config.buffer_lead_ms, "chunk_ms": self.config.chunk_ms}

    async def settings(self, values):
        """Apply validated session-only calibration between playback tests."""
        async with self.lock:
            if self.task and not self.task.done():
                raise RuntimeError("Stop audio before changing settings")
            if not isinstance(values, dict):
                raise ValueError("Expected settings object")
            if set(values)-{"endpoint","gain_db","delay_ms","buffer_lead_ms"}:
                raise ValueError("Unknown settings")
            config = self.config
            if "buffer_lead_ms" in values:
                lead = values["buffer_lead_ms"]
                if type(lead) is not int or not 100 <= lead <= 3000:
                    raise ValueError("Preroll must be 100–3000 ms")
                config = replace(config, buffer_lead_ms=lead)
            if "endpoint" in values:
                cid = values["endpoint"]
                if cid not in self.channels:
                    raise ValueError("Unknown endpoint")
                gain, delay = values.get("gain_db"), values.get("delay_ms")
                if type(gain) not in (int,float) or not math.isfinite(gain) or not -30 <= gain <= 0:
                    raise ValueError("Gain must be -30 to 0 dB")
                if type(delay) not in (int,float) or not math.isfinite(delay) or not 0 <= delay <= 200:
                    raise ValueError("Delay must be 0–200 ms")
                config = replace(config, endpoints=tuple(
                    replace(ep,gain_db=float(gain),delay_ms=float(delay)) if ep.match_client_id==cid else ep
                    for ep in config.endpoints))
            elif "gain_db" in values or "delay_ms" in values:
                raise ValueError("Select endpoint")
            self.config = config
            return self.status()

    async def balance(self, expected, gains):
        """Atomically apply attenuation only, against measured configuration."""
        async with self.lock:
            if self.task and not self.task.done():
                raise RuntimeError("Stop playback before balancing")
            current = self.status()["endpoints"]
            signature = {ep["client_id"]: [list(ep["channels"]), ep["gain_db"], ep["delay_ms"]] for ep in current}
            if expected != signature or set(gains) != set(signature):
                raise ValueError("Endpoint configuration changed; measure again")
            if any(not ep["connected"] for ep in current):
                raise RuntimeError("All endpoints must be connected")
            for cid, gain in gains.items():
                if type(gain) not in (int,float) or not math.isfinite(gain) or not -30 <= gain <= signature[cid][1]:
                    raise ValueError("Balance requires attenuation within -30 to 0 dB")
            self.config = replace(self.config, endpoints=tuple(replace(ep,gain_db=float(gains[ep.match_client_id])) for ep in self.config.endpoints))
            return self.status()

    async def start(self, cycles=2, channel=None, mode="tone", level="legacy", endpoint=None, fit_mode="left", broadband_ack=False, render_mode="prerender", pacing="legacy"):
        if render_mode not in ("prerender","live","buffered") or pacing not in ("legacy","anchored"):
            raise ValueError("Invalid timing experiment")
        if render_mode=="buffered" and pacing!="anchored":
            raise ValueError("Buffered pipeline requires fixed timeline")
        pair=None
        if mode=="stereo_fit":
            selected=[ep for ep in self.config.endpoints if ep.match_client_id==endpoint]
            if len(selected)!=1 or len(selected[0].source_channels)!=2:
                raise ValueError("Select a registered stereo endpoint")
            pair=selected[0].source_channels
            schedule=stereo_schedule(pair,fit_mode)
            if type(cycles) is not int or not 5<=cycles<=MAX_CYCLES or channel is not None:
                raise ValueError("Stereo DeviceFit requires 5–20 cycles")
            if any(sum(c in ep.source_channels for ep in self.config.endpoints)!=1 for c,_ in schedule):
                raise ValueError("Physical outputs must be uniquely routed")
            if any(c==3 for c,_ in schedule) and broadband_ack is not True:
                raise ValueError("Disconnect LFE subwoofer and confirm full-range test output")
        if not isinstance(level,str) or level not in PEAK_LEVELS:
            raise ValueError("Invalid probe level")
        if mode not in ("tone", "sync", "level", "fit", "stereo_fit"):
            raise ValueError("Invalid test mode")
        if mode in ("sync","level") and (type(cycles) is not int or not 2 <= cycles <= MAX_CYCLES or channel is not None):
            raise ValueError("Invalid synchronization test")
        if mode == "fit" and (type(cycles) is not int or not 5<=cycles<=MAX_CYCLES or type(channel) is not int or channel not in CHANNELS):
            raise ValueError("DeviceFit requires a non-LFE channel and 5–20 cycles")
        if mode == "level" and cycles != 3:
            raise ValueError("Level calibration requires three cycles")
        if type(cycles) is not int or not 1 <= cycles <= 20:
            raise ValueError("Cycles must be 1–20")
        if channel is not None and (type(channel) is not int or not 0 <= channel < 8):
            raise ValueError("Invalid speaker channel")
        async with self.lock:
            if self.task and not self.task.done():
                raise RuntimeError("Audio test already running")
            await self.reconcile()
            if not self.connected() or not self.group:
                raise RuntimeError("No configured endpoints connected")
            if channel is not None and not any(
                ep.match_client_id in self.connected() and channel in ep.source_channels
                for ep in self.config.endpoints
            ):
                raise RuntimeError("Selected speaker endpoint is offline")
            if mode in ("sync","level"):
                available = [ch for ep in self.config.endpoints if ep.match_client_id in self.connected() for ch in ep.source_channels]
                if any(available.count(ch) != 1 for ch in CHANNELS):
                    raise RuntimeError("Synchronization requires all seven uniquely routed non-LFE channels online")
            if mode=="stereo_fit" and endpoint not in self.connected():
                raise RuntimeError("Selected stereo endpoint is offline")
            if mode == "fit" and sum(channel in ep.source_channels for ep in self.config.endpoints)!=1:
                raise ValueError("DeviceFit channel must be uniquely routed")
            self.started = time.time()
            self.result = None
            self.timing = None
            self.test = {"cycles": cycles, "channel": channel, "mode":mode, "level":level}
            if mode=="stereo_fit":
                self.test.update(endpoint=endpoint,fit_mode=fit_mode,pair=list(pair))
            self.test.update(render_mode=render_mode,pacing=pacing)
            self.task = asyncio.create_task(self.play(cycles, channel, mode, level, pair, fit_mode, endpoint, render_mode, pacing))
            return self.status()

    async def stop(self):
        async with self.lock:
            if self.task and not self.task.done():
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)
            return self.status()

    async def play(self, cycles, channel, mode="tone", level="legacy", pair=None, fit_mode="left", endpoint=None, render_mode="prerender", pacing="legacy", source=None, prerender_budget_mib=256, tuning=None, master_timeline=False):
        group = self.group
        stream = None
        producer=None
        guard=None
        timeline=None
        injected=None
        scheduler=None
        monitor = TimingMonitor(self.config.chunk_ms,render_mode,pacing)
        try:
            # Generate bounded PCM on demand; no temporary WAV or shell subprocess.
            rate = 48000
            chunk_frames = round(rate * self.config.chunk_ms / 1000)
            routes = {ep.name: ep.source_channels for ep in self.config.endpoints}
            if any(not 0 <= c < 8 for route in routes.values() for c in route):
                raise ValueError("Reference tests require channels 0–7")
            fmts = {ep.name: AudioFormat(sample_rate=rate, bit_depth=16,
                        channels=len(ep.source_channels), sample_type="int")
                    for ep in self.config.endpoints}
            feeders = {ep.name: _make_feeder(ep, rate, chunk_frames)
                       for ep in self.config.endpoints}

            # All configured channels are committed, even for missing endpoints,
            # so late joiners have a timeline and a PCM cache.
            loop = asyncio.get_running_loop()
            preroll = max(1, self.config.buffer_lead_ms // self.config.chunk_ms)
            pace = None
            count = 0
            next_reconcile = 0.0
            generator = (stereo_fit_pcm(cycles,pair,fit_mode,chunk_frames,level) if mode=="stereo_fit" else
                         fit_pcm(cycles, channel, chunk_frames, level) if mode == "fit" else
                         level_pcm(cycles, chunk_frames, level) if mode == "level" else
                         sync_pcm(cycles, chunk_frames, level) if mode == "sync" else test_pcm(cycles, channel, chunk_frames))
            if source is not None:
                generator = iter(source)
            if render_mode=="prerender":
                before=cpu_snapshot()
                generator=await asyncio.to_thread(render_pcm,generator,prerender_budget_mib*1024**2)
                after=cpu_snapshot()
                monitor.render={"duration_ms":round((after[0]-before[0])*1000,3),"bytes":sum(map(len,generator)),**cpu_delta(before,after)}
            if render_mode=="buffered":
                capacity=max(2,math.ceil((tuning.producer_buffer_ms if tuning else 500)/self.config.chunk_ms))
                producer=PCMBuffer(generator,capacity,chunk_frames*16)
                producer.start()
                await producer.prefill(max(1,math.ceil((tuning.producer_prefill_ms if tuning else 250)/self.config.chunk_ms)))
                scheduler=FixedScheduler(self.config.chunk_ms,self.config.buffer_lead_ms,max_burst=tuning.catchup_burst if tuning else 4)
                guard=TimestampGuard(self.config.chunk_ms)
            await self.reconcile()
            if not group.clients:
                raise RuntimeError("Playback group ended during preparation")
            stream = group.start_stream(channel_resolver=lambda cid: self.channels[cid])
            if master_timeline:
                if tuning and tuning.sdk_warmup:
                    warm_start=loop.time()
                    await asyncio.to_thread(__import__,"av")
                    monitor.render["sdk_import_warmup_ms"]=round((loop.time()-warm_start)*1000,3)
                timeline=MasterTimeline(self.server.clock,rate,self.config.buffer_lead_ms,
                    minimum_lead_us=(tuning.minimum_lead_ms if tuning else 50)*1000)
                guard=TimestampGuard(self.config.chunk_ms)
            monitor.begin(loop.time())
            nominal_origin=None
            injected=None
            iterator=iter(generator) if producer is None else None
            async def measured_sleep(delay,index):
                started=loop.time()
                await asyncio.sleep(delay)
                actual=loop.time()-started
                monitor.stage("scheduler_requested_sleep_ms",delay,index)
                monitor.stage("scheduler_wakeup_overrun_ms",max(0,actual-delay),index)
            capture_origin_us=None
            while True:
                if timeline is not None and tuning and tuning.realtime_capture:
                    if capture_origin_us is None:
                        capture_origin_us=self.server.clock.now_us()
                        timeline.origin_us=capture_origin_us+timeline.lead_us
                    capture_due=capture_origin_us+(count+1)*self.config.chunk_ms*1000
                    await asyncio.sleep(max(0,(capture_due-self.server.clock.now_us())/1_000_000))
                generate_start=loop.time()
                if producer is not None:
                    item=await producer.take(self.config.chunk_ms/1000)
                    if item is None:break
                    raw,ready=item
                    acquired=loop.time()
                    monitor.stage('buffer_take_ms',acquired-generate_start,count)
                    monitor.stage('buffer_residence_ms',max(0,acquired-ready),count)
                else:
                    try:
                        raw=next(iterator)
                    except StopIteration:
                        break
                    ready=loop.time()
                    acquired=ready
                    monitor.stage('source_next_ms',ready-generate_start,count)
                reconcile_start=loop.time()
                if loop.time() >= next_reconcile:
                    await self.reconcile()
                    if mode=="stereo_fit" and endpoint not in self.connected():
                        raise RuntimeError("Stereo DeviceFit endpoint disconnected")
                    if mode == "fit" and not any(ep.match_client_id in self.connected() and channel in ep.source_channels for ep in self.config.endpoints):
                        raise RuntimeError("DeviceFit endpoint disconnected")
                    if mode in ("sync","level") and any(ep.match_client_id not in self.connected() for ep in self.config.endpoints if any(ch in CHANNELS for ch in ep.source_channels)):
                        raise RuntimeError("Endpoint disconnected during synchronization")
                    next_reconcile = loop.time() + 0.25
                    monitor.stage('reconcile_ms',loop.time()-reconcile_start,count)
                if stream.is_stopped or not group.clients:
                    raise RuntimeError("Playback group ended")
                routing_start=loop.time()
                split = split_int16_interleaved(raw, 8, routes)
                monitor.stage('routing_ms',loop.time()-routing_start,count)
                prepare_start=loop.time()
                for ep in self.config.endpoints:
                    feeder = feeders[ep.name]
                    feeder.feed(gain_int16(split[ep.name], ep.gain_db))
                    chunk = feeder.pull()
                    if chunk is not None:
                        stream.prepare_audio(chunk, fmts[ep.name],
                                             channel_id=self.channels[ep.match_client_id])
                prepared=loop.time()
                monitor.stage('feeder_and_sdk_prepare_ms',prepared-prepare_start,count)
                begin=loop.time()
                if timeline is not None:
                    expected=timeline.timestamp()
                    if tuning and tuning.injected_delay_ms and count==tuning.injected_delay_chunk:
                        delay_start=loop.time()
                        await asyncio.sleep(tuning.injected_delay_ms/1000)
                        injected={"chunk":count,"requested_ms":tuning.injected_delay_ms,
                                  "actual_ms":round((loop.time()-delay_start)*1000,3)}
                    if injected is not None and count==injected["chunk"]:
                        monitor.stage('injected_delay_ms',injected["actual_ms"]/1000,count)
                        timeline.begin_recovery()
                    timeline.check(expected,'before')
                    sdk_begin=loop.time()
                    timestamp=await stream.commit_audio(play_start_us=expected)
                    sdk_end=loop.time()
                    # Capture even the SDK call that triggers a post-commit deadline failure.
                    monitor.stage('sdk_commit_ms',sdk_end-sdk_begin,count)
                    monitor.stage('total_dispatch_ms',sdk_end-begin,count)
                    timeline.accept(expected,timestamp,chunk_frames)
                else:
                    sdk_begin=loop.time()
                    timestamp=await stream.commit_audio()
                    sdk_end=loop.time()
                end=loop.time()
                if timeline is None:
                    monitor.stage('sdk_commit_ms',sdk_end-sdk_begin,count)
                    monitor.stage('total_dispatch_ms',end-begin,count)
                if timeline is not None:
                    # Signed deviation from target lead at handoff, in SDK clock domain.
                    slip=(timeline.lead_us-(expected-self.server.clock.now_us()))/1_000_000
                    nominal_due=end-slip
                else:
                    if count==preroll:
                        nominal_origin=end
                    nominal_due=nominal_origin+(count-preroll)*self.config.chunk_ms/1000 if nominal_origin is not None else None
                monitor.record(count,ready,prepared,sdk_begin,sdk_end,nominal_due, end-nominal_due if nominal_due is not None else 0,timestamp,round((acquired-generate_start)*1000,3))
                if guard is not None:guard.observe(timestamp,chunk=count,preroll_chunks=preroll,commit_ms=round((sdk_end-sdk_begin)*1000,3))
                count += 1
                if timeline is not None:
                    if not (tuning and tuning.realtime_capture):
                        await measured_sleep(timeline.delay(),count-1)
                    continue
                if count <= preroll:
                    continue
                if scheduler is not None:
                    await measured_sleep(scheduler.delay(count-preroll,loop.time()),count-1)
                    continue
                if pace is None:
                    pace = loop.time()
                due = pace + (count-preroll)*self.config.chunk_ms/1000
                now = loop.time()
                if due > now:
                    await measured_sleep(due-now,count-1)
                elif pacing=="legacy":
                    pace = now-(count-preroll)*self.config.chunk_ms/1000
                else:
                    # Do not let an unbounded catch-up burst overfill clients.
                    if now-due>self.config.buffer_lead_ms/1000:
                        raise RuntimeError("Anchored pacing exceeded preroll budget")
                    await measured_sleep(0,count-1)
            for ep in self.config.endpoints:
                chunk = feeders[ep.name].pull_final()
                if chunk is not None:
                    stream.prepare_audio(chunk, fmts[ep.name],
                                         channel_id=self.channels[ep.match_client_id])
            if timeline is not None:
                if stream.has_pending_audio():
                    raise RuntimeError('Unexpected partial PCM tail in master timeline lab')
                await asyncio.sleep(max(0,(timeline.timestamp()-self.server.clock.now_us())/1_000_000)+1)
            else:
                await stream.commit_audio()
                await asyncio.sleep(self.config.buffer_lead_ms/1000 + 1)
            self.result = {"state": "completed", "finished": time.time()}
        except asyncio.CancelledError:
            self.result = {"state": "stopped", "finished": time.time()}
            raise
        except Exception as exc:
            LOG.exception("Audio test failed")
            self.result = {"state": "failed", "error": str(exc), "finished": time.time()}
        finally:
            if producer is not None:
                await producer.close()
            self.timing = monitor.report()
            if timeline is not None:
                self.timing["master_timeline"]=timeline.report()
                self.timing["master_timeline"]["injected_delay"]=injected
                self.timing["pacing_reference"]="target_lead_at_sdk_handoff"
                self.timing["timestamp_guard"]=guard.report()
            if producer is not None:
                self.timing["buffer"]=producer.report()
                self.timing["timestamp_guard"]=guard.report() if guard else None
                self.timing["scheduler"]={"catchups":scheduler.catchups,"max_burst":scheduler.max_burst} if scheduler and timeline is None else None
            if stream is not None:
                await group.stop()


def test_pcm(cycles, channel, chunk_frames):
    """Existing identification pattern: 1 s tone, 0.5 s silence, sync pulse."""
    rate = 48000
    freqs = (440, 554, 659, 73, 784, 988, 1175, 1397)
    selected = range(8) if channel is None else (channel,)
    t = np.arange(rate, dtype=np.float64) / rate
    envelope = np.minimum(1, np.minimum(t, 1-t)*100)
    blocks = []
    for c in selected:
        frames = np.zeros((rate + rate//2, 8), dtype="<i2")
        frames[:rate, c] = (3000 * envelope * np.sin(2*np.pi*freqs[c]*t)).astype("<i2")
        blocks.append(frames.tobytes())
    if channel is None:
        frames = np.zeros((rate, 8), dtype="<i2")
        frames[2400:2408, :] = np.arange(6000, 0, -750)[:, None]
        blocks.append(frames.tobytes())
    cycle = b"".join(blocks)
    size = chunk_frames*16
    pending = b""
    for _ in range(cycles):
        pending += cycle
        end = len(pending) // size * size
        for offset in range(0, end, size):
            yield pending[offset:offset+size]
        pending = pending[end:]
    if pending:
        yield pending.ljust(size, b"\0")


async def serve(config_path, socket_path):
    config = load_config(config_path)
    server = await create_server(config)
    engine = Engine(config, server)
    socket_path = Path(socket_path)
    listener = None
    owns_socket = False
    shutdown = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, shutdown.set)

    async def request(reader, writer):
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=3)
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("Expected object")
            action = data.get("action")
            if action == "status":
                response = engine.status()
            elif action == "start":
                response = await engine.start(data.get("cycles", 2), data.get("channel"), data.get("mode","tone"), data.get("level","legacy"), data.get("endpoint"), data.get("fit_mode","left"), data.get("broadband_ack",False),data.get("render_mode","prerender"),data.get("pacing","legacy"))
            elif action == "timing":
                if engine.started != data.get("started") or engine.timing is None:
                    raise ValueError("No matching finished timing trace")
                offset=data.get("offset",0)
                if type(offset) is not int or offset<0:
                    raise ValueError("Invalid timing offset")
                report=engine.timing
                response={k:v for k,v in report.items() if k!="chunks"} if offset==0 else {}
                response.update(chunks=report["chunks"][offset:offset+500],total=len(report["chunks"]))
            elif action == "balance":
                response = await engine.balance(data.get("expected"), data.get("gains"))
            elif action == "settings":
                response = await engine.settings(data.get("values"))
            elif action == "stop":
                response = await engine.stop()
            else:
                raise ValueError("Unknown action")
        except Exception as exc:
            response = {"error": str(exc)}
        try:
            writer.write(json.dumps(response).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    try:
        # Bind the audio port first: another running engine cannot have its
        # socket removed by a failed second instance.
        await server.start_server(port=config.port, host=config.host, discover_clients=False)
        socket_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if socket_path.exists():
            if not socket_path.is_socket():
                raise RuntimeError("Control path is not a socket")
            socket_path.unlink()
        listener = await asyncio.start_unix_server(request, path=str(socket_path), limit=4096)
        owns_socket = True
        os.chmod(socket_path, 0o600)
        LOG.info("Persistent engine ready: %s:%s", config.host, config.port)
        while not shutdown.is_set():
            if not engine.task or engine.task.done():
                async with engine.lock:
                    await engine.reconcile()
            try:
                await asyncio.wait_for(shutdown.wait(), timeout=0.25)
            except TimeoutError:
                pass
    finally:
        if listener:
            listener.close()
            await listener.wait_closed()
        try:
            await engine.stop()
        finally:
            await server.close()
        if owns_socket:
            socket_path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--socket", required=True)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    asyncio.run(serve(args.config, args.socket))


if __name__ == "__main__":
    main()
