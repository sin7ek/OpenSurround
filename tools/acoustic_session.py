"""Manual external playback workflow using the existing AcousticLab capture."""
import io
import wave
import numpy as np
from acoustic_stereo import RATE, sweep, transfer


def reference(kind, peak_dbfs=-30):
    if peak_dbfs not in (-30,-24,-21,-18,-15,-12):
        raise ValueError('Invalid sweep peak')
    if kind not in ("left", "right", "sub", "combined", "mono"):
        raise ValueError("Unknown measurement type")
    return sweep(seconds=5, stop=300 if kind == "sub" else 20000, level_dbfs=-30) * 10**((peak_dbfs+30)/20)


def sweep_wav(kind, peak_dbfs=-30):
    x = reference(kind, peak_dbfs)
    stereo = np.column_stack((x, x))
    if kind == "left":
        stereo[:, 1] = 0
    elif kind == "right":
        stereo[:, 0] = 0
    # Sub isolation must be performed physically or in the source settings.
    stream = io.BytesIO()
    with wave.open(stream, "wb") as w:
        w.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        w.writeframes(np.rint(stereo * 32767).astype("<i2").tobytes())
    return stream.getvalue()


def analyze_capture(samples, kind, channel, profile, peak_dbfs=-30):
    """Provisional magnitude only; reject absent, incomplete or ambiguous sweeps."""
    x = reference(kind, peak_dbfs)
    y = np.asarray(samples[:, channel], dtype=float)
    if np.max(np.abs(y)) >= .999999:
        raise ValueError("Recording clipped")
    n = 1 << (len(x) + len(y) - 1).bit_length()
    corr = np.fft.irfft(np.fft.rfft(y, n) * np.fft.rfft(x, n).conj(), n)
    valid = np.abs(corr[:len(y)-len(x)+1])
    start = int(np.argmax(valid))
    # Require margin on either side and reject weakly correlated captures.
    if start < RATE//4 or start + len(x) + RATE > len(y):
        raise ValueError("Sweep not safely inside recording")
    segment = y[start:start+len(x)]
    confidence = float(valid[start] / max(np.linalg.norm(x)*np.linalg.norm(segment), 1e-12))
    if confidence < .05 or np.sqrt(np.mean(segment**2)) < 1e-5:
        raise ValueError("No sufficiently detectable sweep")
    noise = float(np.sqrt(np.mean(y[:min(start, RATE//4)]**2)))
    signal = float(np.sqrt(np.mean(segment**2)))
    snr = float(20*np.log10(signal/max(noise, 1e-12)))
    if snr < 15:
        raise ValueError("Sweep too quiet relative to pre-sweep noise")
    f, db = transfer(x, y, profile["points"] if profile else None)
    if kind == "sub":
        db, f = db[f <= 280], f[f <= 280]
    if len(f) < 10:
        raise ValueError("Insufficient calibrated frequency coverage")
    # Log-binned power response, compact enough for dashboard JSON.
    edges = np.geomspace(f[0], f[-1], 241)
    points = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        v = db[(f >= lo) & (f < hi)]
        if len(v):
            points.append([float(np.sqrt(lo*hi)), float(10*np.log10(np.mean(10**(v/10))))])
    return {"kind":kind, "mic_channel":channel, "calibration":profile["orientation"] if profile else None,
            "sweep_peak_dbfs":peak_dbfs, "correlation":confidence, "estimated_snr_db":snr, "points":points,
            "units":"relative transfer dB, not SPL",
            "qualification":"experimental magnitude; clock mismatch and repeatability not validated"}
