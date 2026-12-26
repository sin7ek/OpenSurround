"""Local synthetic renderer double; no LAN playback."""
import asyncio
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from types import SimpleNamespace
import socket
import wave
import aiohttp

import dlna_probe as probe


class Fake:
    host = "127.0.0.1"
    def __init__(self):
        self.uri = ""
        self.playing = False
        self.stopped = False

    async def state(self):
        return "PLAYING" if self.playing else "STOPPED"

    async def volume(self):
        return 2

    def has(self, *_):
        return True

    async def current_uri(self):
        return self.uri

    async def av(self, action, **kwargs):
        if action == "SetAVTransportURI":
            self.uri = kwargs["CurrentURI"]
        elif action == "Play":
            async with aiohttp.ClientSession() as session:
                async with session.get(self.uri, headers={"Range":"bytes=0-43"}) as response:
                    assert response.status == 206
                    assert (await response.read()).startswith(b"RIFF")
            self.playing = True
        elif action == "Stop":
            self.playing = False
            self.stopped = True


class ProbeTest(unittest.IsolatedAsyncioTestCase):
    async def test_play_and_cleanup(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        args = SimpleNamespace(bind="127.0.0.1", port=port)
        receivers = [Fake(), Fake()]
        report = {}
        original_sleep = asyncio.sleep
        async def quick_sleep(_):
            await original_sleep(0)
        with patch.object(probe.asyncio, "sleep", quick_sleep):
            await probe.play_test(args, receivers, report)
        self.assertTrue(report["both_fetched"])
        self.assertTrue(all(r.stopped for r in receivers))

    async def test_reject_unsafe_volume(self):
        a,b = Fake(),Fake()
        async def loud():
            return 50
        b.volume = loud
        with self.assertRaises(RuntimeError):
            await probe.play_test(None, [a,b], {})
        self.assertEqual(a.uri, "")

    def test_wave_and_url_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp)/"tone.wav"
            probe.make_tone(p, 440)
            with wave.open(str(p)) as w:
                self.assertEqual(w.getnframes(), 480000)
                self.assertEqual(w.getnchannels(), 2)
                self.assertFalse(any(w.readframes(96000)))
        with self.assertRaises(ValueError):
            probe.validate_url("http://192.168.1.2/desc", "192.168.1.1")
        with self.assertRaises(ValueError):
            probe.lan_ip("8.8.8.8")


if __name__ == "__main__":
    unittest.main()
