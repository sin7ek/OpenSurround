"""Deterministic, low-amplitude test PCM for isolated virtual receivers only."""
import hashlib
import numpy as np

RATE=48000
CHUNK=960
DURATIONS=(1.5,10,60,300,900,3600)
PRERENDER_MAX_SECONDS=300  # 230.4 MB, within existing 256 MiB limit

def validate_duration(seconds, mode):
    if type(seconds) not in (int,float) or seconds not in DURATIONS:
        raise ValueError("Unsupported protocol test duration")
    if mode in ("prerender","all") and seconds>PRERENDER_MAX_SECONDS:
        raise ValueError("Prerender comparison limited to 5 minutes by memory budget")

def channel_samples(start, frames, channel):
    # Distinct channel values, varying continuously with frame index.
    indices=np.arange(start,start+frames,dtype=np.int64)
    return (((indices*(17+channel*6)+channel*997)%4093)-2046).astype("<i2")

def protocol_pcm(seconds):
    for start in range(0,int(seconds*RATE),CHUNK):
        yield np.column_stack([channel_samples(start,CHUNK,ch) for ch in range(8)]).astype("<i2",copy=False).tobytes()

def expected_hashes(seconds,endpoints):
    # Independent stereo assembly, not the production routing implementation.
    hashes=[hashlib.sha256() for _ in range(endpoints)]
    for start in range(0,int(seconds*RATE),CHUNK):
        for i,digest in enumerate(hashes):
            pcm=np.empty(CHUNK*2,dtype="<i2")
            pcm[0::2]=channel_samples(start,CHUNK,2*i)
            pcm[1::2]=channel_samples(start,CHUNK,2*i+1)
            digest.update(pcm.tobytes())
    return [h.hexdigest() for h in hashes]
