"""Isolated RTP L16 reference: shared-clock localhost, not a physical player."""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import socket
import struct
import time
import resource
from pathlib import Path

import numpy as np

from .protocol_source import RATE, protocol_pcm, expected_hashes

HEADER = struct.Struct("!BBHII")
PACKET_US = (1000, 2500, 3000, 5000, 7500)
LEADS = (5, 10, 15, 20, 30, 40, 50, 75, 100, 150, 200)


def encode_packet(pcm, sequence, frame, ssrc):
    if not pcm or len(pcm) % 4 or len(pcm) > 1460:
        raise ValueError("Invalid stereo L16 payload")
    return HEADER.pack(0x80, 96, sequence & 65535, frame & 0xffffffff, ssrc) + np.frombuffer(pcm, dtype="<i2").astype(">i2").tobytes()


def decode_packet(packet):
    if len(packet) <= HEADER.size or (len(packet)-HEADER.size)%4 or len(packet)>1472:
        raise ValueError("Invalid RTP packet length")
    version, pt, seq, frame, ssrc = HEADER.unpack_from(packet)
    if version != 0x80 or pt != 96:
        raise ValueError("Unsupported RTP header")
    pcm = np.frombuffer(packet, dtype=">i2", offset=HEADER.size).astype("<i2").tobytes()
    return seq, frame, ssrc, pcm


class Receiver(asyncio.DatagramProtocol):
    def __init__(self, ssrc, frames_per_packet, total_frames, lead_ns):
        self.ssrc = ssrc
        self.step = frames_per_packet
        self.total = total_frames
        self.lead_ns = lead_ns
        self.origin = None
        self.next_frame = 0
        self.digest = hashlib.sha256()
        self.packets = self.frames = self.errors = self.late = self.missing = 0
        self.min_reserve = None
        self.max_reserve = None

    def datagram_received(self, data, addr):
        now = time.monotonic_ns()
        try:
            seq, frame, ssrc, pcm = decode_packet(data)
            if (self.origin is None or ssrc != self.ssrc or frame % self.step
                    or frame >= self.total or len(pcm) != self.step*4
                    or seq != (frame//self.step)&65535):
                raise ValueError("Invalid stream")
            if frame < self.next_frame:
                raise ValueError("Duplicate or reordered packet")
            self.missing += (frame-self.next_frame)//self.step
            self.next_frame = frame+self.step
            reserve = (self.origin+self.lead_ns+frame*1_000_000_000//RATE-now)/1e6
            self.min_reserve = reserve if self.min_reserve is None else min(self.min_reserve,reserve)
            self.max_reserve = reserve if self.max_reserve is None else max(self.max_reserve,reserve)
            self.late += reserve < 0
            self.digest.update(pcm)
            self.frames += self.step
            self.packets += 1
        except ValueError:
            self.errors += 1

    def report(self, expected):
        actual = self.digest.hexdigest()
        return dict(frames=self.frames, packets=self.packets, missing_packets=self.missing+(self.total-self.next_frame)//self.step,
                    invalid_or_reordered=self.errors, late_packets=self.late, min_arrival_reserve_ms=self.min_reserve,
                    max_arrival_reserve_ms=self.max_reserve, sha256=actual, expected_sha256=expected,
                    pcm_match=actual==expected and self.frames==self.total)


async def run_rtp(seconds=10, endpoints=4, packet_us=5000, lead_ms=40):
    if seconds not in (10,60,300) or type(endpoints) is not int or not 1<=endpoints<=6 or packet_us not in PACKET_US or lead_ms not in LEADS:
        raise ValueError("Unsupported isolated RTP experiment")
    step = RATE*packet_us//1_000_000
    total = RATE*seconds
    if total % step:
        raise ValueError('Source requires whole RTP packets')
    expected = expected_hashes(seconds,endpoints)
    loop = asyncio.get_running_loop()
    receivers, transports = [], []
    sender = socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    sender.setblocking(False)
    cpu = time.process_time()
    try:
        for i in range(endpoints):
            rx = Receiver(i+1,step,total,lead_ms*1_000_000)
            tr,_ = await loop.create_datagram_endpoint(lambda:rx,local_addr=("127.0.0.1",0))
            receivers.append(rx)
            transports.append(tr)
        addresses = [tr.get_extra_info("sockname") for tr in transports]
        origin = time.monotonic_ns()
        for rx in receivers:
            rx.origin = origin
        max_dispatch = 0
        sum_dispatch = 0
        channels = 12 if endpoints > 4 else 8
        source = iter(protocol_pcm(seconds,step,channels))
        for frame in range(0,total,step):
            due = origin+(frame+step)*1_000_000_000//RATE
            await asyncio.sleep(max(0,(due-time.monotonic_ns())/1e9))
            start = time.monotonic_ns()
            samples = np.frombuffer(next(source),dtype="<i2").reshape(-1,channels)
            for i,addr in enumerate(addresses):
                packet = encode_packet(samples[:,i*2:i*2+2].tobytes(),frame//step,frame,i+1)
                await loop.sock_sendto(sender,packet,addr)
            elapsed = (time.monotonic_ns()-start)/1e6
            max_dispatch = max(max_dispatch,elapsed)
            sum_dispatch += elapsed
        await asyncio.sleep(max(.1,lead_ms/1000))
        rows = [rx.report(h) for rx,h in zip(receivers,expected)]
        qualified = all(r["pcm_match"] and not any(r[k] for k in ("missing_packets","invalid_or_reordered","late_packets")) for r in rows)
        return dict(transport="rtp_l16", qualified=qualified, state="completed" if qualified else "failed",
                    source_seconds=seconds, channels=endpoints*2, packet_us=packet_us, scheduled_capture_to_play_ms=lead_ms,
                    endpoints=rows, packets_per_endpoint=total//step, mean_dispatch_ms=sum_dispatch/(total//step),
                    max_dispatch_ms=max_dispatch, elapsed_s=(time.monotonic_ns()-origin)/1e9,
                    process_cpu_s=time.process_time()-cpu,
                    process_peak_rss_bytes=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss*1024,
                    memory_scope='Linux process lifetime high-water RSS; use separate process per case',
                    scope="UDP localhost, shared monotonic clock, arrival deadline only; no playback, jitter buffer, clock sync, encryption or RTCP")
    finally:
        sender.close()
        for tr in transports:
            tr.close()
        await asyncio.sleep(0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds",type=int,choices=(10,60,300),default=10)
    parser.add_argument("--endpoints",type=int,choices=range(1,7),default=4)
    parser.add_argument("--packet-us",type=int,choices=PACKET_US,default=5000)
    parser.add_argument("--lead-ms",type=int,choices=LEADS,default=40)
    parser.add_argument("--sweep",action="store_true")
    parser.add_argument("--output")
    args = parser.parse_args()
    async def execute():
        import sys
        # Reuse the installed project's read-only energy monitor when available.
        tools_dir = Path(__file__).resolve().parents[2]/"tools"
        sys.path.insert(0,str(tools_dir))
        try:
            from system_energy import read_live, test_energy, hardware_window
        except ImportError:
            read_live = lambda: {}
            test_energy = lambda a,b: {"available":False,"reason":"Energy helper unavailable"}
            hardware_window = lambda a,b: {"available":False,"metrics":{}}
        rows = []
        for lead in (LEADS if args.sweep else (args.lead_ms,)):
            started = time.time()
            before = read_live()
            row = await run_rtp(args.seconds,args.endpoints,args.packet_us,lead)
            finished = time.time()
            row.update(started=started,finished=finished,
                       system_energy=test_energy(before,read_live()),
                       hardware_telemetry=hardware_window(started,finished))
            rows.append(row)
        return rows
    runs = asyncio.run(execute())
    result = dict(transport="rtp_l16",qualified=all(r["qualified"] for r in runs),runs=runs)
    data = json.dumps(result,indent=2)
    if args.output:
        Path(args.output).write_text(data+"\n",encoding="utf-8")
    print(data)


if __name__ == "__main__":
    main()
