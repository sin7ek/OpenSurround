import asyncio
import hashlib
import time

import pytest

from opensurround.rtp_lab import encode_packet, decode_packet, Receiver, run_rtp


def test_l16_network_byte_order():
    pcm = bytes.fromhex("0102feff")
    packet = encode_packet(pcm,65536,123,7)
    assert packet[12:] == bytes.fromhex("0201fffe")
    assert decode_packet(packet) == (0,123,7,pcm)


@pytest.mark.parametrize("size",[0,3,1464])
def test_bad_payload(size):
    with pytest.raises(ValueError):
        encode_packet(bytes(size),0,0,1)


def test_receiver_gap_and_duplicate():
    rx = Receiver(1,48,144,100_000_000)
    rx.origin = time.monotonic_ns()
    pcm = bytes(192)
    rx.datagram_received(encode_packet(pcm,0,0,1),None)
    rx.datagram_received(encode_packet(pcm,2,96,1),None)
    rx.datagram_received(encode_packet(pcm,2,96,1),None)
    row = rx.report(hashlib.sha256(pcm*3).hexdigest())
    assert row["missing_packets"] == 1
    assert row["invalid_or_reordered"] == 1
    assert not row["pcm_match"]


def test_receiver_late_and_missing_tail():
    rx = Receiver(1,48,96,20_000_000)
    rx.origin = time.monotonic_ns()-1_000_000_000
    pcm = bytes(192)
    rx.datagram_received(encode_packet(pcm,0,0,1),None)
    row = rx.report(hashlib.sha256(pcm*2).hexdigest())
    assert row["late_packets"] == 1
    assert row["missing_packets"] == 1


def test_invalid_experiment():
    with pytest.raises(ValueError):
        asyncio.run(run_rtp(packet_us=15000))
