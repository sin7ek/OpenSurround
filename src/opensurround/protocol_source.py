"""Deterministic, low-amplitude test PCM for isolated virtual receivers only."""
import hashlib
import numpy as np

RATE=48000
CHUNK=960
DURATIONS=(1.5,10,60,300,900,3600)
PRERENDER_MAX_SECONDS=300  # Default conservative budget
PRERENDER_BUDGETS_MIB=(256,768,1024,3072)

def prerender_allowed(seconds,budget_mib=256,available_bytes=None):
    if budget_mib not in PRERENDER_BUDGETS_MIB:
        return False
    needed=int(seconds*RATE)*16
    return needed<=budget_mib*1024**2 and (available_bytes is None or needed*1.25+512*1024**2<=available_bytes)

def available_memory():
    try:
        with open("/proc/meminfo") as f:
            return next(int(line.split()[1])*1024 for line in f if line.startswith("MemAvailable:"))
    except (OSError,ValueError,StopIteration):
        return 0


def validate_duration(seconds, mode, budget_mib=256):
    if type(seconds) not in (int,float) or seconds not in DURATIONS:
        raise ValueError("Unsupported protocol test duration")
    if type(budget_mib) is not int or budget_mib not in PRERENDER_BUDGETS_MIB:
        raise ValueError("Invalid prerender memory budget")
    if mode == "prerender" and not prerender_allowed(seconds,budget_mib):
        raise ValueError("Prerender exceeds selected PCM memory budget")

def channel_samples(start, frames, channel):
    # Distinct channel values, varying continuously with frame index.
    indices=np.arange(start,start+frames,dtype=np.int64)
    return (((indices*(17+channel*6)+channel*997)%4093)-2046).astype("<i2")

def protocol_pcm(seconds,chunk_frames=CHUNK,channels=8):
    if type(channels) is not int or channels not in (8,12):
        raise ValueError('Source supports 8 or 12 channels')
    if type(chunk_frames) is not int or chunk_frames<=0 or int(seconds*RATE)%chunk_frames:
        raise ValueError('Source requires whole positive chunks')
    for start in range(0,int(seconds*RATE),chunk_frames):
        yield np.column_stack([channel_samples(start,chunk_frames,ch) for ch in range(channels)]).astype("<i2",copy=False).tobytes()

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
