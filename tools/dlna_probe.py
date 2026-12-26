"""Experimental, explicit opt-in independent DLNA renderer test (not synchronized playback)."""
import argparse
import asyncio
from dataclasses import replace
import ipaddress
import json
import math
from pathlib import Path
import secrets
import socket
import tempfile
import time
from urllib.parse import urlsplit
import wave
import struct

from aiohttp import web
from async_upnp_client.aiohttp import AiohttpRequester
from async_upnp_client.client_factory import UpnpFactory

LAN = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")]
DURATION = 10
ST = "urn:schemas-upnp-org:device:MediaRenderer:1"


def lan_ip(value):
    ip = ipaddress.IPv4Address(value)
    if not any(ip in net for net in LAN):
        raise ValueError("Use a private LAN IPv4 address")
    return str(ip)


def validate_url(url, host):
    p = urlsplit(url)
    if p.scheme != "http" or p.hostname != host or p.username or p.password or p.fragment:
        raise ValueError("Only HTTP URLs on the explicitly selected renderer IP are allowed")
    return url


class LocalRequester(AiohttpRequester):
    def __init__(self, host):
        super().__init__(timeout=5)
        self.host = host

    async def async_http_request(self, http_request):
        validate_url(http_request.url, self.host)
        return await super().async_http_request(replace(
            http_request, allow_redirects=False, timeout=5.0))


def discover(bind):
    result = {}
    query = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\n"
             'MAN: "ssdp:discover"\r\nMX: 2\r\nST: ' + ST + "\r\n\r\n").encode()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((bind, 0))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(bind))
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        sock.sendto(query, ("239.255.255.250", 1900))
        end = time.monotonic() + 4
        while time.monotonic() < end and len(result) < 64:
            sock.settimeout(max(0.01, end-time.monotonic()))
            try:
                payload, addr = sock.recvfrom(8192)
            except socket.timeout:
                break
            lines = payload.decode("latin1").splitlines()
            headers = dict((k.strip().lower(), v.strip()) for k,v in
                           (line.split(":", 1) for line in lines[1:] if ":" in line))
            try:
                host = lan_ip(addr[0])
                location = validate_url(headers["location"], host)
            except (ValueError, KeyError):
                continue
            result.setdefault(host, location)
    return result


class Renderer:
    def __init__(self, device, host):
        self.host = host
        self.name = device.friendly_name
        self.services = {}
        # Prefer services on the actual MediaRenderer device.
        for child in device.all_devices:
            if ":device:MediaRenderer:" in child.device_type:
                for service in child.services.values():
                    self.services[service.service_type.split(":")[-2]] = service
        if not self.services:
            raise ValueError("No MediaRenderer services")

    def has(self, service, action):
        return service in self.services and self.services[service].has_action(action)

    async def call(self, service, action, **kwargs):
        return await self.services[service].action(action).async_call(**kwargs)

    async def av(self, action, **kwargs):
        return await self.call("AVTransport", action, InstanceID=0, **kwargs)

    async def state(self):
        return (await self.av("GetTransportInfo"))["CurrentTransportState"]

    async def volume(self):
        return int((await self.call("RenderingControl", "GetVolume",
                                    InstanceID=0, Channel="Master"))["CurrentVolume"])

    async def current_uri(self):
        return (await self.av("GetMediaInfo"))["CurrentURI"]

    async def inspect(self):
        out = {"name": self.name, "ip": self.host,
               "services": {k: sorted(s.actions) for k,s in self.services.items()}}
        for label, fn in [
            ("transport_state", self.state), ("volume", self.volume),
            ("protocol_info", lambda: self.call("ConnectionManager", "GetProtocolInfo"))]:
            try:
                out[label] = await fn()
            except Exception as exc:
                out[label+"_error"] = type(exc).__name__
        return out


def make_tone(path, frequency):
    """Three short low-level bursts on a silent stereo WAV."""
    with wave.open(str(path), "wb") as w:
        w.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
        for second in range(DURATION):
            buf = bytearray()
            for n in range(48000):
                amp = 0
                if second in (2, 5, 8) and n < 12000:
                    ramp = min(1, n/480, (12000-n)/480)
                    amp = int(1036*ramp*math.sin(2*math.pi*frequency*n/48000))
                buf += struct.pack("<hh", amp, amp)
            w.writeframes(buf)


async def play_test(args, renderers, report):
    for r in renderers:
        if await r.state() not in ("STOPPED", "NO_MEDIA_PRESENT"):
            raise RuntimeError(f"{r.host}: not idle; stop playback manually")
        if not 0 <= await r.volume() <= 15:
            raise RuntimeError(f"{r.host}: set volume to 0–15 first")
        for action in ("SetAVTransportURI", "Play", "Stop", "GetMediaInfo"):
            if not r.has("AVTransport", action):
                raise RuntimeError(f"{r.host}: missing {action}")
    token = secrets.token_urlsafe(16)
    origin = time.monotonic()
    report["events"] = []
    def event(i, name, **detail):
        report["events"].append({"receiver": i+1, "event": name,
                                 "elapsed_ms": round((time.monotonic()-origin)*1000, 3), **detail})
    urls = [f"http://{args.bind}:{args.port}/{token}/{i}.wav" for i in range(2)]
    attempted = set()
    with tempfile.TemporaryDirectory() as tmp:
        paths = [Path(tmp)/f"{i}.wav" for i in range(2)]
        for p, freq in zip(paths, (440, 660)):
            make_tone(p, freq)
        first = set()
        async def handler(request):
            i = int(request.match_info["index"])
            if request.remote != renderers[i].host:
                raise web.HTTPForbidden()
            if (i, request.method) not in first:
                first.add((i, request.method))
                event(i, "http_"+request.method, range_requested="Range" in request.headers)
            return web.FileResponse(paths[i], headers={"Content-Type": "audio/wav"})
        app = web.Application()
        app.router.add_get(f"/{token}/{{index:[01]}}.wav", handler)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            await web.TCPSite(runner, args.bind, args.port).start()
            async def prepare(i, r):
                attempted.add(i)
                event(i, "set_uri_dispatch")
                await r.av("SetAVTransportURI", CurrentURI=urls[i], CurrentURIMetaData="")
                event(i, "set_uri_ack")
            async def start(i, r):
                if await r.current_uri() != urls[i]:
                    raise RuntimeError("Renderer URI readback differs")
                if await r.state() == "PLAYING":
                    event(i, "autoplay_detected")
                    return
                event(i, "play_dispatch")
                await r.av("Play", Speed="1")
                event(i, "play_ack")
            async def parallel(fn):
                results = await asyncio.gather(*(fn(i,r) for i,r in enumerate(renderers)),
                                               return_exceptions=True)
                for x in results:
                    if isinstance(x, BaseException):
                        raise x
            await parallel(prepare)
            await parallel(start)
            for _ in range(6):
                async def poll(i, r):
                    event(i, "state", state=await r.state())
                await parallel(poll)
                await asyncio.sleep(2)
        finally:
            async def stop(i, r):
                try:
                    if await r.current_uri() == urls[i]:
                        await r.av("Stop")
                        event(i, "stop_ack")
                    else:
                        event(i, "stop_skipped_uri_changed")
                except Exception as exc:
                    event(i, "stop_error", error=type(exc).__name__)
            await asyncio.gather(*(stop(i,renderers[i]) for i in attempted))
            await runner.cleanup()
    report["observed_http_get"] = [i+1 for i in range(2) if (i,"GET") in first]
    report["both_fetched"] = len(report["observed_http_get"]) == 2


async def run(args, report):
    found = await asyncio.to_thread(discover, args.bind)
    report["discovered"] = found
    if not args.target:
        return
    renderers = []
    for host in args.target:
        if host not in found:
            raise RuntimeError(f"No SSDP MediaRenderer response from {host}")
        device = await UpnpFactory(LocalRequester(host), non_strict=True).async_create_device(found[host])
        renderers.append(Renderer(device, host))
    report["receivers"] = await asyncio.gather(*(r.inspect() for r in renderers))
    if args.play:
        await play_test(args, renderers, report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", required=True, type=lan_ip, help="Local NUC LAN address")
    parser.add_argument("--target", action="append", type=lan_ip, default=[], help="Explicit renderer IP; repeat")
    parser.add_argument("--port", type=int, default=23919)
    parser.add_argument("--play", action="store_true", help="Opt in to synthetic test playback")
    parser.add_argument("--standalone-confirmed", action="store_true",
                        help="Confirm both receivers are ungrouped and spare")
    parser.add_argument("--report", type=Path, help="Write local JSON report")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or len(args.target) > 2 or len(set(args.target)) != len(args.target):
        parser.error("Choose valid port and up to two distinct renderer IPs")
    if args.play and (len(args.target) != 2 or not args.standalone_confirmed):
        parser.error("Playback needs two targets and --standalone-confirmed")
    report = {"limitations": "HTTP/SOAP events are not acoustic timing. Existing URI is not restored; group state is never changed by this tool."}
    status = 0
    try:
        asyncio.run(run(args, report))
    except (Exception, KeyboardInterrupt) as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
        status = 1
    if args.play and not report.get("both_fetched"):
        status = 1
    if any(e["event"] == "stop_error" for e in report.get("events", [])):
        status = 1
    output = json.dumps(report, indent=2, default=str)
    if args.report:
        args.report.write_text(output+"\n")
    print(output)
    raise SystemExit(status)


if __name__ == "__main__":
    main()
