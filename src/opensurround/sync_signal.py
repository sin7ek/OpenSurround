"""Reference acoustic timing probes; LFE excluded until separately validated."""
import numpy as np

RATE = 48000
CHANNELS = (0, 1, 2, 4, 5, 6, 7)
NAMES = ("FL", "FR", "C", "LFE", "SL", "SR", "HL", "HR")
SLOT = RATE
CYCLE = SLOT * len(CHANNELS)
VERSION = 1
MAX_CYCLES = 20
PEAK_LEVELS = {"legacy":2200, "medium":4125, "high":8231, "maximum":16422}

def probe(channel, level="legacy"):
    if level not in PEAK_LEVELS:
        raise ValueError("Invalid probe level")
    if channel not in CHANNELS:
        raise ValueError("Unsupported timing channel")
    # Distinct repeatable noise codes, tapered and band limited.
    n = 9600
    rng = np.random.default_rng(12840 + channel)
    x = rng.standard_normal(n)
    spectrum = np.fft.rfft(x)
    f = np.fft.rfftfreq(n, 1/RATE)
    spectrum[(f < 700) | (f > 6500)] = 0
    x = np.fft.irfft(spectrum, n=n) * np.hanning(n)
    return np.rint(PEAK_LEVELS[level]*x/np.max(np.abs(x))).astype("<i2")

def sync_pcm(cycles, chunk_frames, level="legacy"):
    if type(cycles) is not int or not 2 <= cycles <= MAX_CYCLES:
        raise ValueError("Synchronization requires 2–20 cycles")
    frames = np.zeros((CYCLE,8),dtype="<i2")
    for slot, channel in enumerate(CHANNELS):
        x = probe(channel, level)
        frames[slot*SLOT:slot*SLOT+len(x),channel] = x
    cycle = frames.tobytes()
    size = chunk_frames*16
    pending = b""
    for _ in range(cycles):
        pending += cycle
        end = len(pending)//size*size
        for offset in range(0,end,size):
            yield pending[offset:offset+size]
        pending = pending[end:]
    if pending:
        yield pending.ljust(size,b"\0")
