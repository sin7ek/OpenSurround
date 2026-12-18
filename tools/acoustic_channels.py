"""Five-channel calibration using isolated, full-range DLNA measurements.

All metrics are relative magnitude estimates. No renderer gain, EQ or delay
is changed; the operator confirms the physical signal path.
"""
import hashlib
import json
import numpy as np
from acoustic_stereo import peq_db
from acoustic_ha import player_id

CHANNELS = ("FL", "FR", "C", "SL", "SR")
OUTPUTS = ("left", "right", "mono")
NOISE_PEAKS = (-30, -24, -21, -18, -15, -12, -9, -6)
REFERENCE = "Full-range R700 fronts; subwoofer muted"
STAGES = ("before", "after")
MID = np.geomspace(500, 2000, 101)


def renderer_identity(device):
    # Discovery IDs are ephemeral. Link persisted mappings to exact endpoint,
    # never silently remap to a similarly named renderer on a different IP.
    return hashlib.sha256(json.dumps([device["peer"], device["control"],
                                      device.get("udn", "")]).encode()).hexdigest()


def profile_identity(profile):
    return hashlib.sha256(json.dumps(profile, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def channel_context(value, device, kind, noise_peak):
    """Validate operator-reported fields and attach server-observed routing."""
    if not isinstance(value, dict):
        raise ValueError("Invalid channel capture context")
    limits = {"session": 120, "position": 120, "gain": 160, "eq": 160, "notes": 300}
    required = {"speaker", "stage", "output", "orientation", "isolated"}
    if not required <= set(value) or set(value) - required - set(limits) - {"ha_entity"}:
        raise ValueError("Incomplete or unexpected channel metadata")
    if (value["speaker"] not in CHANNELS or value["stage"] not in STAGES or
            kind not in OUTPUTS or value["output"] != kind or
            type(value["orientation"]) is not int or value["orientation"] not in (0, 90) or
            value["isolated"] is not True or noise_peak not in NOISE_PEAKS):
        raise ValueError("Confirm channel, output, orientation and isolated routing")
    clean = {}
    for key, limit in limits.items():
        v = value.get(key, "")
        if not isinstance(v, str) or len(v) > limit:
            raise ValueError("Invalid " + key + " metadata")
        clean[key] = v.strip()
    # The browser generates a stable session label; API clients may omit it.
    clean["session"] = clean["session"] or "Unspecified session"
    clean["position"] = clean["position"] or "Unspecified position"
    ha = value.get("ha_entity", "")
    if ha != "":
        clean["ha_entity"] = player_id(ha)
    return dict(clean, speaker=value["speaker"], stage=value["stage"], output=kind,
                orientation=value["orientation"], reference=REFERENCE, isolated=True,
                renderer=dict(identity=renderer_identity(device), name=device["name"],
                              peer=device["peer"], model=device.get("model", "")),
                noise_peak_dbfs=noise_peak, settings_source="operator-reported" if
                clean["gain"] or clean["eq"] or clean["notes"] else "not-recorded")


def library_metadata(ctx):
    """Keep editable legacy metadata useful without relying on it for analysis."""
    return dict(session=ctx["session"], position=ctx["position"],
                routing=REFERENCE, step="channel calibration",
                candidate=ctx["speaker"] + " " + ctx["stage"],
                eq=ctx["eq"][:80], notes=ctx["notes"])


def _mean(values):
    return float(np.mean(values))


def _assert_group(runs, stage):
    if not isinstance(runs, list) or len(runs) != len(CHANNELS):
        raise ValueError("Select exactly five individual " + stage + " measurements")
    group = {}
    for r in runs:
        c = r.get("channel_calibration")
        if not isinstance(c, dict) or c.get("stage") != stage:
            raise ValueError("Only channel-calibration " + stage + " measurements are accepted")
        k = c.get("speaker")
        if k not in CHANNELS or k in group:
            raise ValueError("Select one measurement per speaker")
        if (c.get("output") not in OUTPUTS or c.get("output") != r.get("kind") or
                c.get("reference") != REFERENCE or not c.get("isolated") or
                c.get("orientation") != r.get("calibration") or
                not r.get("calibration_sha256") or not c.get("renderer", {}).get("identity")):
            raise ValueError("Missing or incompatible capture/routing metadata")
        group[k] = r
    return group


def _validate_comparability(before, after):
    ref = before["FL"]
    c0 = ref["channel_calibration"]
    used = {}
    for k in CHANNELS:
        c = before[k]["channel_calibration"]
        key = c["renderer"]["identity"]
        if key in used and (c["output"] in used[key] or c["output"] == "mono" or "mono" in used[key]):
            raise ValueError("Each physical speaker needs a unique renderer output")
        used.setdefault(key, set()).add(c["output"])
    for group in (before, after):
        for k,r in group.items():
            c = r["channel_calibration"]
            original = before[k]["channel_calibration"]
            if any(r.get(f) != ref.get(f) for f in
                   ("mic_channel", "calibration", "calibration_sha256", "sweep_peak_dbfs")):
                raise ValueError("Repeat with identical microphone, calibration and sweep peak")
            if any(c.get(f) != c0.get(f) for f in
                   ("session", "position", "reference", "noise_peak_dbfs")):
                raise ValueError("Use the same session, listening position and noise peak")
            if (c["renderer"]["identity"] != original["renderer"]["identity"] or
                    c["output"] != original["output"]):
                raise ValueError("Before and after renderer/output mapping must match")
            if group is after and r.get("created", 0) <= before[k].get("created", 0):
                raise ValueError("After measurement must be newer than its before measurement")


def _points(r):
    p = np.asarray(r["points"], dtype=float)
    if (p.ndim != 2 or p.shape[1] != 2 or len(p) < 10 or
            not np.isfinite(p).all() or np.any(p[:,0] <= 0) or np.any(np.diff(p[:,0]) <= 0)):
        raise ValueError("Invalid response curve")
    return p


def _interp(p, f):
    if f[0] < p[0,0] or f[-1] > p[-1,0]:
        raise ValueError("Measurement does not cover the analysis band")
    return np.interp(np.log(f), np.log(p[:,0]), p[:,1])


def _fit(p, grid, target, mid_level, bank, mid_bank):
    """Fit conservative cuts after removing overall 500–2000 Hz gain."""
    residual = _interp(p, grid) - mid_level - target
    total = np.zeros(len(grid))
    mid_total = 0.
    filters = []
    effects = np.array([b[1] for b in bank])
    normalized = effects - mid_bank[:,None]
    before = _mean(residual**2)
    for _ in range(3):
        scores = np.mean((residual[None,:] + normalized)**2, axis=1)
        scores[np.min(total[None,:] + effects, axis=1) < -6.00001] = np.inf
        idx = int(np.argmin(scores))
        if not np.isfinite(scores[idx]) or scores[idx] >= _mean(residual**2) - .04:
            break
        filters.append(bank[idx][0])
        total += effects[idx]
        mid_total += mid_bank[idx]
        residual += normalized[idx]
    return filters, float(np.sqrt(before)), float(np.sqrt(_mean(residual**2))), mid_total


def analyze_channels(before_runs, after_runs=None, low=100, high=4000, optimize=True):
    """Reference is the arithmetic dB mean of the original FL and FR midband.

    PEQ target is their mean *shape*, normalized separately to the same midband.
    After measurements are evaluated against that unchanged original reference,
    never renormalized to the new fronts for level/trim calculation.
    """
    if (type(low) not in (int,float) or type(high) not in (int,float) or
            not 50 <= low <= 500 or not 2000 <= high <= 8000):
        raise ValueError("Correction range: lower 50–500 Hz, upper 2000–8000 Hz")
    before = _assert_group(before_runs, "before")
    after = _assert_group(after_runs, "after") if after_runs else {}
    _validate_comparability(before, after)
    bp = {k:_points(v) for k,v in before.items()}
    ap = {k:_points(v) for k,v in after.items()}
    all_points = list(bp.values()) + list(ap.values())
    plot_low = max(20, max(p[0,0] for p in all_points))
    plot_high = min(20000, min(p[-1,0] for p in all_points))
    if plot_low > low or plot_high < high:
        raise ValueError("Some measurements do not cover the selected correction band")
    plot = np.geomspace(plot_low, plot_high, 240)
    grid = np.geomspace(low, high, 180)
    levels = {k:_mean(_interp(p, MID)) for k,p in bp.items()}
    anchor = _mean([levels["FL"], levels["FR"]])
    def target(f):
        return (_interp(bp["FL"],f)-levels["FL"] +
                _interp(bp["FR"],f)-levels["FR"])/2
    shape = target(grid)
    bank, mid_bank = [], []
    if optimize:
        for center in np.geomspace(low, high, 32):
            for q in (.7, 1, 1.4, 2, 3):
                for gain in (-1, -2, -3, -4):
                    # Use displayed precision in both model and report.
                    center = round(float(center),1)
                    bank.append((dict(frequency=center, gain_db=gain, q=q),
                                 peq_db(grid,center,gain,q)))
                    mid_bank.append(_mean(peq_db(MID,center,gain,q)))
    mid_bank = np.asarray(mid_bank)
    rows = []
    for k in CHANNELS:
        p = bp[k]
        level = levels[k]
        trim = anchor-level
        measured = _interp(p, plot)
        residual = _interp(p,grid)-level-shape
        error = float(np.sqrt(_mean(residual**2)))
        filters, predicted_error, shift = [], error, 0.
        if optimize:
            filters, error, predicted_error, shift = _fit(p,grid,shape,level,bank,mid_bank)
        prediction = measured.copy()
        for f in filters:
            prediction += peq_db(plot,f["frequency"],f["gain_db"],f["q"])
        r = dict(speaker=k, before_id=before[k]["id"], level_db=level,
                 trim_db=trim, peq=filters, peq_midband_shift_db=shift,
                 trim_after_peq_db=trim-shift, shape_rms_db=error,
                 predicted_shape_rms_db=predicted_error,
                 before_db=measured.tolist(), predicted_db=(prediction+trim-shift).tolist(),
                 capture=before[k]["channel_calibration"])
        if k in ap:
            after_level = _mean(_interp(ap[k],MID))
            after_curve = _interp(ap[k],plot)
            r.update(after_id=after[k]["id"], after_level_db=after_level,
                     remaining_trim_db=anchor-after_level,
                     after_shape_rms_db=float(np.sqrt(_mean((_interp(ap[k],grid)-after_level-shape)**2))),
                     after_db=after_curve.tolist(), after_capture=after[k]["channel_calibration"])
        rows.append(r)
    return dict(session=before["FL"]["channel_calibration"]["session"],
                position=before["FL"]["channel_calibration"]["position"],
                reference=REFERENCE, reference_level_db=anchor,
                level_band_hz=[500,2000], peq_band_hz=[low,high],
                frequency_hz=plot.tolist(), target_db=(anchor+target(plot)).tolist(),
                channels=rows, has_after=bool(after),
                qualification=("Relative transfer dB, not SPL. Average of original isolated FL/FR "
                               "log-frequency mean levels; positive trim means increase. Cut-only "
                               "single-position PEQ shape proposal, never boost nulls. "
                               "Apply manually with headroom; verify route, gain and settings. "
                               "No timing or phase calibration. Preserve existing reference PEQ; "
                               "suggestions are incremental relative to the measured settings."))
