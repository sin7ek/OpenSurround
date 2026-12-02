import asyncio
from types import SimpleNamespace
import numpy as np
from opensurround.config import Config, EndpointConfig
from opensurround.engine import Engine, test_pcm as generate_pcm

def config():
    return Config("test", "127.0.0.1", 8927, 20, 100, False, False,
                  (EndpointConfig("front", "", (0, 1), match_client_id="a"),
                   EndpointConfig("rear", "", (4, 5), match_client_id="b")), True)

class Group:
    def __init__(self):
        self.clients = []
    async def add_client(self, client):
        self.clients.append(client)
        client.group = self

def client(cid):
    group = Group()
    c = SimpleNamespace(client_id=cid, name=cid, is_connected=True,
                        connection=object(), group=group)
    group.clients.append(c)
    return c

def test_individual_channel_pattern():
    raw = b"".join(generate_pcm(2, 6, 960))
    frames = np.frombuffer(raw, dtype="<i2").reshape(-1, 8)
    assert len(frames) == 144000
    assert np.any(frames[:, 6])
    assert not np.any(np.delete(frames, 6, axis=1))

def test_full_pattern_duration_and_pulse():
    frames = np.frombuffer(b"".join(generate_pcm(1, None, 960)), dtype="<i2").reshape(-1, 8)
    assert len(frames) == 13*48000
    assert np.all(frames[12*48000+2400] == 6000)

def test_reconcile_accepts_partial_and_rejoins():
    async def scenario():
        a, b = client("a"), client("b")
        server = SimpleNamespace(connected_clients=[a])
        engine = Engine(config(), server)
        await engine.reconcile()
        assert engine.status()["connected_count"] == 1
        group = engine.group
        server.connected_clients.append(b)
        await engine.reconcile()
        assert b in group.clients
        server.connected_clients.remove(b)
        group.clients.remove(b)
        await engine.reconcile()
        replacement = client("b")
        server.connected_clients.append(replacement)
        await engine.reconcile()
        assert replacement in group.clients
        assert engine.stats["b"]["connects"] == 2
        assert engine.stats["b"]["disconnects"] == 1
    asyncio.run(scenario())
