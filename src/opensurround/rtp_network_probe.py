"""Controlled receive-only Android probe sender; never sends to public addresses."""
import argparse
import ipaddress
import json
import socket
import time
from pathlib import Path

import numpy as np

from .protocol_source import RATE, protocol_pcm, expected_hashes
from .rtp_lab import encode_packet, PACKET_US


def target(value):
    try:
        ip, port = value.rsplit(":", 1)
        address = ipaddress.IPv4Address(ip)
        port = int(port)
        if not any(address in ipaddress.IPv4Network(net) for net in
                   ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")) or not 1024 <= port <= 65535:
            raise ValueError
        return str(address), port
    except ValueError:
        raise argparse.ArgumentTypeError("Use a private IPv4 address and UDP port 1024–65535")


def run(destinations, seconds, packet_us, bind):
    if not 1 <= len(destinations) <= 6 or len(set(destinations)) != len(destinations):
        raise ValueError("Use 1–6 distinct destinations")
    step = RATE * packet_us // 1_000_000
    total = RATE * seconds
    if total % step:
        raise ValueError("Use a duration containing whole packets")
    channels = 12 if len(destinations) > 4 else 8
    hashes = expected_hashes(seconds, len(destinations))
    rows = [dict(ip=ip, port=port, ssrc=i+1, expected_packets=total//step,
                 expected_frames=total, expected_sha256=hashes[i])
            for i,(ip,port) in enumerate(destinations)]
    print(json.dumps({"session":rows,"seconds":seconds,"packet_us":packet_us}), flush=True)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.bind((bind, 0))
        origin = time.monotonic_ns() + 1_000_000_000
        max_slip = 0.0
        sent = [0]*len(rows)
        for index, pcm in enumerate(protocol_pcm(seconds, step, channels)):
            frame = index * step
            due = origin + (frame + step)*1_000_000_000//RATE
            time.sleep(max(0,(due-time.monotonic_ns())/1e9))
            samples = np.frombuffer(pcm,dtype="<i2").reshape(-1,channels)
            for i, destination in enumerate(destinations):
                sock.sendto(encode_packet(samples[:,i*2:i*2+2].tobytes(),index,frame,i+1),destination)
                sent[i] += 1
            max_slip = max(max_slip,(time.monotonic_ns()-due)/1e6)
        elapsed = (time.monotonic_ns()-origin)/1e9
    for row,count in zip(rows,sent):
        row["sent_packets"] = count
    return dict(transport="rtp_l16",scope="Private IPv4 unicast; sender only, no playback or receiver deadline validation",
                source_seconds=seconds,packet_us=packet_us,elapsed_s=elapsed,max_sender_slip_ms=max_slip,endpoints=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target",type=target,action="append",required=True)
    parser.add_argument("--bind",default="0.0.0.0",help="Optional NUC AP IPv4 address")
    parser.add_argument("--seconds",type=int,choices=(60,300),default=60)
    parser.add_argument("--packet-us",type=int,choices=PACKET_US,default=5000)
    parser.add_argument("--output",type=Path,required=True)
    args = parser.parse_args()
    result = run(args.target,args.seconds,args.packet_us,args.bind)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    data = json.dumps(result,indent=2)
    args.output.write_text(data+"\n")
    print(data)


if __name__ == "__main__":
    main()
