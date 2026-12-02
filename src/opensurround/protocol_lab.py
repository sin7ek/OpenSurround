"""Real Sendspin SDK loopback; never touches the production server or speakers."""
import asyncio
import socket
import tempfile
from aiohttp import web
from aiosendspin.client import SendspinClient
from aiosendspin.models.player import ClientHelloPlayerSupport, SupportedAudioFormat
from aiosendspin.models.types import AudioCodec, Roles
from aiosendspin.noise.keys import Identity, generate_psk, psk_id_for
from aiosendspin.noise.trust_store import ClientPairingRecord, InMemoryClientPairingStore, ServerPairingRecord
from aiosendspin.server.server import SendspinServer
from .config import Config, EndpointConfig
from .engine import Engine
from .server import create_server

async def run_loopback(endpoints=4, render_mode="prerender"):
    if type(endpoints) is not int or not 1<=endpoints<=4:
        raise ValueError("Use 1–4 virtual stereo endpoints")
    if render_mode not in ("prerender","buffered","live"):
        raise ValueError("Invalid render mode")
    identities = [Identity.generate() for _ in range(endpoints)]
    config = Config("OpenSurround isolated lab","127.0.0.1",0,20,1000,False,False,
                    tuple(EndpointConfig(f"virtual-{i}",f"virtual-{i}",(i*2,i*2+1),match_client_id=identity.peer_id)
                          for i,identity in enumerate(identities)),True)
    with tempfile.TemporaryDirectory(prefix="ows-loopback-") as directory:
        server = await create_server(config,directory)
        engine = Engine(config,server)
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
            for i,identity in enumerate(identities):
                psk=generate_psk()
                await server.pairing_store.store_record(ServerPairingRecord(psk_id=psk_id_for(psk),psk=psk,client_id=identity.peer_id,pair_methods=[]))
                store=InMemoryClientPairingStore()
                await store.store_record(ClientPairingRecord(psk_id=psk_id_for(psk),psk=psk,server_id=server.id))
                client=SendspinClient(identity=identity,client_name=f"virtual-{i}",roles=[Roles.PLAYER],pairing_store=store,
                    player_support=ClientHelloPlayerSupport(supported_formats=[SupportedAudioFormat(codec=AudioCodec.PCM,channels=2,sample_rate=48000,bit_depth=16)],buffer_capacity=1_000_000))
                row={"endpoint":i+1,"chunks":0,"bytes":0,"timestamp_errors":0,"nonzero_chunks":0,"last_end":None}
                rows.append(row)
                def receive(ts,payload,fmt,send_ahead,row=row):
                    frames=len(payload)//(fmt.channels*(fmt.bit_depth//8))
                    if row["last_end"] is not None and abs(ts-row["last_end"])>2000:
                        row["timestamp_errors"]+=1
                    row["last_end"]=ts+round(frames*1e6/fmt.sample_rate)
                    row["chunks"]+=1
                    row["bytes"]+=len(payload)
                    row["nonzero_chunks"]+=bool(any(payload))
                client.add_audio_chunk_listener(receive)
                clients.append(client)
                await asyncio.wait_for(client.connect(f"ws://127.0.0.1:{port}{SendspinServer.API_PATH}"),10)
            async with asyncio.timeout(10):
                while len(engine.connected())!=endpoints:
                    await asyncio.sleep(.05)
            await engine.start(cycles=1,channel=0,render_mode=render_mode,pacing="anchored")
            await asyncio.wait_for(engine.task,20)
            # Only endpoint 1 should receive the channel-0 tone; others receive silence.
            qualified=engine.result.get("state")=="completed" and all(r["chunks"]>0 and not r["timestamp_errors"] for r in rows) and rows[0]["nonzero_chunks"]>0 and all(not r["nonzero_chunks"] for r in rows[1:])
            return {"qualified":qualified,"engine":engine.result,"endpoints":rows,"render_mode":render_mode,
                    "scope":"authenticated SDK over localhost; no Wi-Fi, sound output or hardware clock validation"}
        finally:
            await engine.stop()
            await asyncio.gather(*(client.disconnect() for client in clients),return_exceptions=True)
            await server.close()
            await runner.cleanup()
            sock.close()
