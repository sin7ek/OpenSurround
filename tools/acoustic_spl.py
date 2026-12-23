"""Experimental, offline SPL primitives; no capture, playback or device writes.

Use an explicitly established PCM RMS-to-SPL offset. A factory-derived
candidate is not equivalent to a verified acoustic calibration.
"""
import io
import math
import wave

import numpy as np

RATE = 48000
REFERENCE_BAND = (500, 2000)
REFERENCE_RMS_DBFS = -30.0
REFERENCE_DBC = 75.0


def calibration_offset(anchor_spl, anchor_rms_dbfs):
    """Offset for peak-normalized PCM with RMS sine at -3.01 dBFS."""
    if not all(math.isfinite(v) for v in (anchor_spl, anchor_rms_dbfs)):
        raise ValueError("Invalid calibration anchor")
    if not 60 <= anchor_spl <= 120 or not -100 <= anchor_rms_dbfs < 0:
        raise ValueError("Calibration anchor outside supported range")
    return float(anchor_spl - anchor_rms_dbfs)


def factory_offset_candidate(sensitivity_db, gain_difference_db, anchor_spl):
    """Explicit gain difference: calibration-chain gain minus capture gain.

    The sensitivity convention and gain difference must be established
    for this microphone/version; no default gain or validation claim.
    """
    if not all(math.isfinite(v) for v in (sensitivity_db, gain_difference_db)):
        raise ValueError("Invalid factory calibration")
    return calibration_offset(anchor_spl, sensitivity_db - gain_difference_db)


def weighting_db(frequency_hz, weighting):
    f = np.asarray(frequency_hz, dtype=float)
    if np.any(~np.isfinite(f)) or np.any(f <= 0):
        raise ValueError("Positive finite frequencies required")
    if weighting == "Z":
        return np.zeros_like(f)
    f2 = f * f
    c = 12200.0**2 * f2 / ((f2 + 20.6**2) * (f2 + 12200.0**2))
    if weighting == "C":
        ratio = c
    elif weighting == "A":
        ratio = c * f2 / np.sqrt((f2 + 107.7**2) * (f2 + 737.9**2))
    else:
        raise ValueError("Unknown weighting")
    # Normalize exactly at 1 kHz.
    q = 1000.0**2
    norm = 12200.0**2 * q / ((q + 20.6**2) * (q + 12200.0**2))
    if weighting == "A":
        norm *= q / math.sqrt((q + 107.7**2) * (q + 737.9**2))
    return 20 * np.log10(ratio / norm)


def measure_spl(samples, profile, offset_db, rate=RATE):
    """Finite, mono, band-limited equivalent levels (not live time weighting).

    Profile uses the existing additive OpenAcoustic correction convention.
    No certified SPL, safety or peak-SPL claim. Reject clipped captures.
    """
    x = np.asarray(samples, dtype=float)
    if rate != RATE or x.ndim != 1 or not RATE <= len(x) <= 30 * RATE:
        raise ValueError("Expected 1–30 seconds of mono 48 kHz PCM")
    if not np.isfinite(x).all() or np.max(np.abs(x)) >= .999999:
        raise ValueError("Invalid or clipped capture")
    if not math.isfinite(offset_db) or not 60 <= offset_db <= 180:
        raise ValueError("Explicit valid SPL offset required")
    p = np.asarray(profile["points"], dtype=float)
    if (p.ndim != 2 or p.shape[1] != 2 or len(p) < 2
            or not np.isfinite(p).all() or np.any(p[:, 0] <= 0)
            or np.any(np.diff(p[:, 0]) <= 0) or np.any(np.abs(p[:, 1]) > 60)):
        raise ValueError("Invalid microphone correction")
    lo, hi = max(20., p[0, 0]), min(20000., p[-1, 0])
    if lo > 500 or hi < 2000:
        raise ValueError("Calibration does not cover reference band")
    f = np.fft.rfftfreq(len(x), 1 / rate)
    power = np.abs(np.fft.rfft(x))**2 / len(x)**2
    power[1:] *= 2
    if len(x) % 2 == 0:
        power[-1] /= 2
    keep = (f >= lo) & (f <= hi)
    f, power = f[keep], power[keep]
    corr = np.interp(np.log(f), np.log(p[:, 0]), p[:, 1])
    power *= 10**(corr / 10)
    result = {}
    for w in ("A", "C", "Z"):
        v = float(np.sum(power * 10**(weighting_db(f, w) / 10)))
        result[f"L{w}eq_db"] = float(offset_db + 10 * math.log10(v)) if v > 0 else None
    return {"levels": result, "band_hz": [float(lo), float(hi)],
            "duration_s": len(x) / rate, "offset_db": float(offset_db),
            "qualification": "experimental finite-block estimate; calibration and gain must be independently validated"}


def reference_noise_wav(kind, rms_dbfs=-30):
    """Eight-second 500–2000 Hz reference noise, isolated channel, no playback.

    RMS includes the 100 ms fades. Start at -40 dBFS; never auto-raise
    device volume. Both mono channels are identical; use one physical speaker.
    """
    if kind not in ("left", "right", "mono") or rms_dbfs not in (-40, -35, -30):
        raise ValueError("Unsupported reference channel or level")
    n = RATE * 8
    rng = np.random.default_rng(42)
    f = np.fft.rfftfreq(n, 1/RATE)
    band = (f >= REFERENCE_BAND[0]) & (f <= REFERENCE_BAND[1])
    spec = np.zeros(len(f), dtype=complex)
    spec[band] = np.exp(1j*rng.uniform(0, 2*np.pi, band.sum())) / np.sqrt(f[band])
    x = np.fft.irfft(spec, n)
    fade = np.linspace(0, 1, RATE//10)
    x[:len(fade)] *= fade
    x[-len(fade):] *= fade[::-1]
    x *= 10**(rms_dbfs/20) / np.sqrt(np.mean(x*x))
    if np.max(np.abs(x)) > 10**(-12/20):
        raise ValueError("Reference signal exceeds safe digital peak cap")
    stereo = np.column_stack((x, x))
    if kind == "left":
        stereo[:, 1] = 0
    elif kind == "right":
        stereo[:, 0] = 0
    pcm = np.rint(stereo*32767).astype("<i2")
    active = pcm[:, 1 if kind == "right" else 0].astype(float)/32768
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setparams((2, 2, RATE, 0, "NONE", "not compressed"))
        w.writeframes(pcm.tobytes())
    stats = {"actual_rms_dbfs": float(20*np.log10(np.sqrt(np.mean(active*active)))),
             "actual_peak_dbfs": float(20*np.log10(np.max(np.abs(active)))),
             "nominal_band_hz": list(REFERENCE_BAND), "sample_rate_hz": RATE,
             "channel": kind, "requested_rms_dbfs": rms_dbfs}
    return out.getvalue(), stats


def reference_offset(measured_dbc, actual_rms_dbfs):
    """Main-channel offset only; valid with isolated band-limited noise."""
    if (not all(math.isfinite(v) for v in (measured_dbc, actual_rms_dbfs))
            or not -40.05 <= actual_rms_dbfs <= -29.95):
        raise ValueError("Invalid reference measurement")
    return float(measured_dbc + REFERENCE_RMS_DBFS - actual_rms_dbfs - REFERENCE_DBC)
