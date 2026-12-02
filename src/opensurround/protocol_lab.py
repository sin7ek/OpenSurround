"""Real Sendspin SDK loopback; never touches the production server or speakers."""
import asyncio
import socket
import tempfile
import time
import hashlib
from aiohttp import web
from aiosendspin.client import SendspinClient
from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
from aiosendspin.models.types import AudioCodec, Roles
from aiosendspin.noise.keys import Identity, generate_psk, psk_id_for
from aiosendspin.noise.trust_store import ClientPairingRecord, InMemoryClientPairingStore, ServerPairingRecord
from aiosendspin.server.server import SendspinServer
from .config import Config, EndpointConfig, PipelineTuning
from dataclasses import asdict
from .engine import Engine
from .server import create_server
from .protocol_source import protocol_pcm, expected_hashes, validate_duration, prerender_allowed, available_memory

TIMESTAMP_TOLERANCE_US = 2000
MAX_TIMESTAMP_EVENTS = 32

def record_audio(row,digest,ts,payload,fmt):
    """Record an SDK callback atomically enough to expose every validation error."""
    row["callbacks"]+=1
    try:
        pcm=fmt.pcm_format
        if fmt.codec!=AudioCodec.PCM or (pcm.channels,pcm.bit_depth,pcm.sample_rate)!=(2,16,48000) or not payload or len(payload)%4:
            row["format_errors"]+=1
            return
        frames=len(payload)//4
        end=ts+round(frames*1e6/pcm.sample_rate)
        expected_ts=row["last_end"]
        delta=ts-expected_ts if expected_ts is not None else None
        discontinuity=delta is not None and abs(delta)>TIMESTAMP_TOLERANCE_US
        if delta is not None:
            stats=row.setdefault("timestamp_diagnostics",dict(tolerance_us=TIMESTAMP_TOLERANCE_US,comparisons=0,
                max_abs_delta_us=0,gaps=0,overlaps=0,events=[],omitted_events=0))
            stats["comparisons"]+=1
            stats["max_abs_delta_us"]=max(stats["max_abs_delta_us"],abs(delta))
            if discontinuity:
                kind="gap" if delta>0 else "overlap"
                stats["gaps" if delta>0 else "overlaps"]+=1
                event=dict(callback=row["callbacks"],chunk_index=row["chunks"],frame_offset=row["frames"],
                    source_ms=row["frames"]*1000/pcm.sample_rate,expected_us=expected_ts,actual_us=ts,
                    delta_us=delta,kind=kind,frames=frames,received_monotonic_ns=time.monotonic_ns())
                if len(stats["events"])<MAX_TIMESTAMP_EVENTS:
                    stats["events"].append(event)
                else:
                    stats["omitted_events"]+=1
                if "worst_event" not in stats or abs(delta)>abs(stats["worst_event"]["delta_us"]):
                    stats["worst_event"]=event
        nonzero=bool(any(payload))
        digest.update(payload)
        row["frames"]+=frames
        row["timestamp_errors"]+=int(discontinuity)
        row["last_end"]=end
        row["chunks"]+=1
        row["bytes"]+=len(payload)
        row["nonzero_chunks"]+=int(nonzero)
    except Exception as exc:
        row["callback_error"]=repr(exc)
        row["format_errors"]+=1

async def run_loopback(endpoints=4, render_mode="prerender", seconds=1.5, pattern="tone", progress=None, prerender_budget_mib=256, tuning=None):
    tuning=tuning or PipelineTuning()
    if type(endpoints) is not int or not 1<=endpoints<=4:
        raise ValueError("Use 1–4 virtual stereo endpoints")
    if render_mode not in ("prerender","buffered","live"):
        raise ValueError("Invalid render mode")
    validate_duration(seconds,render_mode,prerender_budget_mib)
    if render_mode=='prerender' and not prerender_allowed(seconds,prerender_budget_mib,available_memory()):
        raise ValueError('Insufficient available memory for prerender and safety reserve')
    if pattern not in ("tone","multichannel") or (pattern=="tone" and seconds!=1.5):
        raise ValueError("Tone is the original 1.5 second test; use multichannel for longer runs")
    if tuning.experimental_low_latency and (render_mode!="live" or pattern!="multichannel"):
        raise ValueError("Low latency experiments require Live multichannel")
    if int(seconds*48000) % (tuning.pcm_chunk_ms*48):
        raise ValueError("Source duration must contain whole chunks")
    if tuning.injected_delay_ms and tuning.injected_delay_chunk>=round(seconds*1000/tuning.pcm_chunk_ms):
        raise ValueError("Injected delay chunk outside source")
    expected = await asyncio.to_thread(expected_hashes,seconds,endpoints) if pattern=="multichannel" else None
    started = time.monotonic()
    identities = [Identity.generate() for _ in range(endpoints)]
    config = Config("OpenSurround isolated lab","127.0.0.1",0,tuning.pcm_chunk_ms,tuning.send_ahead_ms,False,False,
                    tuple(EndpointConfig(f"virtual-{i}",f"virtual-{i}",(i*2,i*2+1),match_client_id=identity.peer_id)
                          for i,identity in enumerate(identities)),True)
    with tempfile.TemporaryDirectory(prefix="ows-loopback-") as directory:
        server = await create_server(config,directory)
        engine = Engine(config,server,experimental_tuning=tuning if tuning.experimental_low_latency else None)
        app = web.Application()
        app.router.add_get(SendspinServer.API_PATH,server.on_client_connect)
        runner = web.AppRunner(app)
        clients = []
        rows = []
        await runner.setup()
        sock = socket.create_server(("127.0.0.1",0))
        port = sock.getsockname()[1]
        try:
            await web.SockSite(runner,sock).start()
            digests = [hashlib.sha256() for _ in identities]
            for i,identity in enumerate(identities):
                psk=generate_psk()
                await server.pairing_store.store_record(ServerPairingRecord(psk_id=psk_id_for(psk),psk=psk,client_id=identity.peer_id,pair_methods=[]))
                store=InMemoryClientPairingStore()
                await store.store_record(ClientPairingRecord(psk_id=psk_id_for(psk),psk=psk,server_id=server.id))
                client=SendspinClient(identity=identity,client_name=f"virtual-{i}",roles=[Roles.PLAYER],pairing_store=store,
                    player_support=ClientHelloPlayerSupport(supported_formats=[SupportedAudioFormat(codec=AudioCodec.PCM,channels=2,sample_rate=48000,bit_depth=16)],buffer_capacity=1_000_000))
                row={"endpoint":i+1,"chunks":0,"bytes":0,"timestamp_errors":0,"nonzero_chunks":0,"last_end":None,"frames":0,"format_errors":0,"callbacks":0,"stream_starts":0,"callback_error":None}
                rows.append(row)
                def receive(ts,payload,fmt,send_ahead,row=row,digest=digests[i]):
                    record_audio(row,digest,ts,payload,fmt)
                client.add_audio_chunk_listener(receive)
                def stream_start(*args,row=row):
                    row["stream_starts"]+=1
                client.add_stream_start_listener(stream_start)
                clients.append(client)
                await asyncio.wait_for(client.connect(f"ws://127.0.0.1:{port}{SendspinServer.API_PATH}"),10)
                await client.send_player_state(available=True,volume=100,muted=False)
            async with asyncio.timeout(20):
                while True:
                    connected=engine.connected()
                    if len(connected)==endpoints and all(c.available and not c.awaits_role_state("player") for c in connected.values()) and all(c.is_time_synchronized() for c in clients):
                        break
                    await asyncio.sleep(.05)
            for row,client in zip(rows,clients):
                row["ready_before_playback"]=client.is_time_synchronized()
            if pattern=="tone":
                await engine.reconcile()
                engine.task=asyncio.create_task(engine.play(1,0,render_mode=render_mode,pacing="anchored",tuning=tuning,master_timeline=True))
            else:
                await engine.reconcile()
                engine.task=asyncio.create_task(engine.play(1,None,render_mode=render_mode,pacing="anchored",source=protocol_pcm(seconds,tuning.pcm_chunk_ms*48),prerender_budget_mib=prerender_budget_mib,tuning=tuning,master_timeline=True))
            async with asyncio.timeout(seconds+120):
                while not engine.task.done():
                    if progress:
                        progress({"frames_received":min(r["frames"] for r in rows),"expected_frames":int(seconds*48000)})
                    await asyncio.wait({engine.task},timeout=.25)
                await engine.task
            # Only endpoint 1 should receive the channel-0 tone; others receive silence.
            for row,digest in zip(rows,digests):
                row["sha256"]=digest.hexdigest()
            expected_frames=int(seconds*48000)
            if expected is not None:
                for row,wanted in zip(rows,expected):
                    row["expected_sha256"]=wanted
                    row["pcm_match"]=row["sha256"]==wanted
            qualified=engine.result.get("state")=="completed" and all(r["frames"]==expected_frames and r["bytes"]==expected_frames*4 and r["chunks"]==r["callbacks"] and r["stream_starts"]==1 and not r["timestamp_errors"] and not r["format_errors"] and not r["callback_error"] for r in rows) and (all(r["pcm_match"] for r in rows) if expected is not None else rows[0]["nonzero_chunks"]>0 and all(not r["nonzero_chunks"] for r in rows[1:]))
            timing={k:v for k,v in (engine.timing or {}).items() if k not in ("chunks","cpu_samples","cpu")}
            return {"qualified":qualified,"timestamp_tolerance_us":TIMESTAMP_TOLERANCE_US,"engine":engine.result,"endpoints":rows,"render_mode":render_mode,
                    "elapsed_s":time.monotonic()-started,"source_seconds":seconds,"pattern":pattern,"timeline_mode":"explicit","capture_model":"paced_sample_availability" if tuning.realtime_capture else "on_demand","scheduled_capture_to_play_ms":tuning.send_ahead_ms if tuning.realtime_capture else None,"virtual_client_buffer_bytes":1000000,"virtual_client_pcm_capacity_ms":1000000/192,"pipeline_tuning":asdict(tuning),"effective_prefill_ms":((tuning.producer_prefill_ms+19)//20)*20 if render_mode=="buffered" else None,"expected_frames_per_endpoint":expected_frames,"server_timing":timing,
                    "scope":"authenticated SDK over localhost; no Wi-Fi, sound output or hardware clock validation"}
        finally:
            await engine.stop()
            await asyncio.gather(*(client.disconnect() for client in clients),return_exceptions=True)
            await server.close()
            await runner.cleanup()
            sock.close()
