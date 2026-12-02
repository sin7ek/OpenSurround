"""Generate explicit-order 5.1.2 PCM with isolated channel identification slots."""
import argparse
import wave
from pathlib import Path
import numpy as np

RATE = 48000
LABELS = ("FL", "FR", "C", "LFE", "SL", "SR", "HL", "HR")
FREQS = (440, 554, 659, 73, 784, 988, 1175, 1397)

def generate(path: Path, cycles: int = 2):
    if cycles < 1:
        raise ValueError("cycles must be positive")
    t = np.arange(RATE, dtype=np.float64) / RATE
    envelope = np.minimum(1, np.minimum(t, 1-t)*100)
    with wave.open(str(path), "wb") as w:
        w.setparams((8, 2, RATE, 0, "NONE", "not compressed"))
        for _ in range(cycles):
            for i, freq in enumerate(FREQS):
                frames = np.zeros((RATE, 8), dtype="<i2")
                frames[:, i] = (3000 * envelope * np.sin(2*np.pi*freq*t)).astype("<i2")
                w.writeframes(frames.tobytes())
                w.writeframes(bytes(RATE * 8))  # half second silence
            frames = np.zeros((RATE, 8), dtype="<i2")
            frames[2400:2408, :] = np.arange(6000, 0, -750)[:, None]
            w.writeframes(frames.tobytes())

if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=Path("test_8ch.wav"))
    p.add_argument("--cycles", type=int, default=2)
    a = p.parse_args()
    generate(a.output, a.cycles)
    print(a.output, "channel order:", " ".join(LABELS))
