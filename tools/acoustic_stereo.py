"""Offline stereo/subwoofer measurement primitives; no device writes."""
import numpy as np

RATE = 48000


def sweep(seconds=5, start=20, stop=20000, level_dbfs=-30):
    """Return a faded logarithmic sweep, with conservative digital level."""
    if not (1 <= seconds <= 15 and 10 <= start < stop < RATE / 2
            and -60 <= level_dbfs <= -20):
        raise ValueError("Invalid sweep settings")
    t = np.arange(round(seconds * RATE)) / RATE
    k = np.log(stop / start) / seconds
    x = np.sin(2 * np.pi * start * np.expm1(k * t) / k)
    n = min(RATE // 20, len(x) // 2)
    fade = np.sin(np.linspace(0, np.pi / 2, n)) ** 2
    x[:n] *= fade
    x[-n:] *= fade[::-1]
    return x * 10 ** (level_dbfs / 20)


def transfer(reference, recording, calibration=None):
    """Estimate relative magnitude, not absolute SPL or synchronized phase.

    Inputs must be mono arrays on a common sample grid; recording must contain
    the complete sweep and decay. Calibration points are additive dB corrections.
    """
    x, y = (np.asarray(v, dtype=float) for v in (reference, recording))
    if (x.ndim != 1 or y.ndim != 1 or not 1 <= len(x) <= 15 * RATE
            or not len(x) <= len(y) <= 30 * RATE
            or not np.isfinite(x).all() or not np.isfinite(y).all()
            or np.max(np.abs(x)) <= 1e-8 or np.max(np.abs(y)) >= .999999):
        raise ValueError("Invalid, silent reference or clipped recording")
    n = 1 << (len(x) + len(y) - 1).bit_length()
    X, Y = np.fft.rfft(x, n), np.fft.rfft(y, n)
    power = np.abs(X) ** 2
    floor = np.max(power) * 1e-8
    H = Y * X.conj() / (power + floor)
    f = np.fft.rfftfreq(n, 1 / RATE)
    mask = (f >= 20) & (f <= 20000) & (power > floor * 100)
    db = 20 * np.log10(np.maximum(np.abs(H[mask]), 1e-12))
    f = f[mask]
    if calibration is not None:
        p = np.asarray(calibration, dtype=float)
        if (p.ndim != 2 or p.shape[1] != 2 or len(p) < 2
                or not np.isfinite(p).all() or np.any(p[:, 0] <= 0)
                or np.any(np.diff(p[:, 0]) <= 0)):
            raise ValueError("Invalid calibration")
        valid = (f >= p[0, 0]) & (f <= p[-1, 0])
        f, db = f[valid], db[valid]
        db += np.interp(np.log(f), np.log(p[:, 0]), p[:, 1])
    return f, db


def peq_db(frequency, center, gain, q, rate=RATE):
    """RBJ peaking biquad magnitude, used for prediction only."""
    f = np.asarray(frequency, dtype=float)
    if not (0 < center < rate / 2 and q > 0 and abs(gain) <= 24):
        raise ValueError("Invalid PEQ")
    a = 10 ** (gain / 40)
    w = 2 * np.pi * center / rate
    alpha = np.sin(w) / (2 * q)
    z = np.exp(-2j * np.pi * f / rate)
    b = 1 + alpha*a - 2*np.cos(w)*z + (1-alpha*a)*z*z
    d = 1 + alpha/a - 2*np.cos(w)*z + (1-alpha/a)*z*z
    return 20*np.log10(np.maximum(np.abs(b/d), 1e-12))


def recommend_cuts(frequency, measured, target, centers, qs, max_filters=3,
                   max_cut=6, max_hz=300):
    """Greedy cut-only fit on a log-frequency grid; no null boosting."""
    f, m, t = (np.asarray(v, dtype=float) for v in (frequency, measured, target))
    if (f.ndim != 1 or f.shape != m.shape or f.shape != t.shape or len(f)<3
            or not all(np.isfinite(v).all() for v in (f,m,t))
            or np.any(f<=0) or np.any(np.diff(f)<=0)
            or not 0 <= max_filters <= 10 or not 0 < max_cut <= 12):
        raise ValueError("Invalid optimizer input")
    grid = np.geomspace(max(20, f[0]), min(max_hz, f[-1]), 256)
    if grid[-1] <= grid[0]:
        raise ValueError("No correction band")
    residual = np.interp(np.log(grid), np.log(f), m-t)
    filters = []
    for _ in range(max_filters):
        baseline = np.mean(residual**2)
        best = None
        for c in centers:
            if not grid[0] <= c <= grid[-1]:
                continue
            for q in qs:
                for gain in -np.arange(.5, max_cut+.001, .5):
                    delta = peq_db(grid, c, gain, q)
                    score = np.mean((residual+delta)**2)
                    if score < baseline - .01 and (best is None or score < best[0]):
                        best = (score, c, q, gain, delta)
        if best is None:
            break
        _, c, q, gain, delta = best
        filters.append(dict(frequency=float(c), q=float(q), gain_db=float(gain)))
        residual += delta
    return filters


def analyze_candidates(runs, reference_id, low, high, lift, optimize=False):
    """Rank comparable full-system runs against a relative target; never write DSP."""
    if not all(type(v) in (int,float) and np.isfinite(v) for v in (low,high,lift)) or not (20 <= low < high <= 300 and 0 <= lift <= 12):
        raise ValueError("Invalid correction range or bass lift")
    ref = next((r for r in runs if r["id"] == reference_id), None)
    if ref is None or ref.get("kind") != "combined":
        raise ValueError("Select a combined measurement as reference")
    grid = np.geomspace(low, high, 160)
    anchor_grid = np.geomspace(500, 8000, 100)
    def curve(r):
        if any(r.get(k)!=ref.get(k) for k in ("kind","mic_channel","calibration","sweep_peak_dbfs")):
            raise ValueError("Selected measurements have incompatible capture settings")
        p = np.asarray(r["points"],dtype=float)
        if p.ndim!=2 or p.shape[1]!=2 or not np.isfinite(p).all() or np.any(p[:,0]<=0) or np.any(np.diff(p[:,0])<=0) or p[0,0]>low or p[-1,0]<8000:
            raise ValueError("Measurement does not cover required frequency range; raise lower bound")
        return np.interp(np.log(grid),np.log(p[:,0]),p[:,1]), np.interp(np.log(anchor_grid),np.log(p[:,0]),p[:,1])
    _, ref_anchor=curve(ref)
    anchor=float(np.median(ref_anchor))
    target=anchor+lift*np.clip(np.log2(200/grid)/3,0,1)
    ranking=[]
    ref_residual=None
    for r in runs:
        measured, mid=curve(r)
        offset=float(np.median(mid-ref_anchor))
        residual=measured-offset-target
        ranking.append(dict(id=r["id"],label=r.get("label") or r["id"],rms=float(np.sqrt(np.mean(residual**2))),excess=float(np.max(residual)),deficit=float(np.min(residual)),offset=offset))
        if r["id"]==reference_id:
            ref_residual=residual
    report=dict(reference=reference_id,low=low,high=high,lift=lift,ranking=sorted(ranking,key=lambda r:r["rms"]),qualification="Relative magnitude only. Manually confirm identical microphone position, routing and EQ within candidate series.")
    if optimize:
        # Fit only within the selected band, with bounded total attenuation.
        residual=ref_residual.copy()
        filters=[]
        centers=np.geomspace(low,high,32)
        bank=[(float(c),q,peq_db(grid,c,-1,q)) for c in centers for q in (0.7,1,1.4,2,3,4)]
        total=np.zeros_like(grid)
        for _ in range(3):
            baseline=float(np.mean(residual**2))
            best=None
            for c,q,_ in bank:
                for gain in (-1,-2,-3,-4,-5,-6):
                    delta=peq_db(grid,c,gain,q)
                    if np.min(total+delta)<-9:
                        continue
                    score=float(np.mean((residual+delta)**2))
                    if score<baseline-.05 and (best is None or score<best[0]):
                        best=(score,c,q,gain,delta)
            if best is None: break
            _,c,q,gain,delta=best
            filters.append(dict(frequency=c,q=q,gain_db=gain))
            residual+=delta
            total+=delta
        report.update(filters=filters,before=float(np.sqrt(np.mean(ref_residual**2))),after=float(np.sqrt(np.mean(residual**2))),prediction=np.column_stack((grid,ref_residual,residual)).tolist())
    return report


def stereo_diagnostics(runs, low=25, high=300, lift=6, optimize=False):
    """Compare isolated L/R magnitudes at a common gain, optionally with L+R.
    Combined must be measured with the sub physically muted and identical routing.
    No complex phase is inferred from individual magnitude curves.
    """
    if not all(type(v) in (int,float) and np.isfinite(v) for v in (low,high,lift)) or not (20 <= low < high <= 300 and 0 <= lift <= 12):
        raise ValueError("Invalid stereo correction range")
    by_kind = {r.get("kind"):r for r in runs}
    if len(by_kind)!=len(runs) or not {"left","right"} <= set(by_kind) or set(by_kind)-{"left","right","combined"}:
        raise ValueError("Select exactly one left and right run, optionally one combined fronts-only run")
    left=by_kind["left"]
    for r in runs:
        if any(r.get(k)!=left.get(k) for k in ("mic_channel","calibration","sweep_peak_dbfs")):
            raise ValueError("Incompatible capture settings; repeat at the same sweep level")
        for k in ("position","routing","eq"):
            if r.get("metadata",{}).get(k)!=left.get("metadata",{}).get(k):
                raise ValueError("Different reported "+k+"; select comparable measurements")
    grid=np.geomspace(low,high,160)
    mid=np.geomspace(500,8000,100)
    full=np.geomspace(max(25,low),8000,240)
    def interp(r,f):
        p=np.asarray(r["points"],dtype=float)
        if p.ndim!=2 or p.shape[1]!=2 or not np.isfinite(p).all() or np.any(p[:,0]<=0) or np.any(np.diff(p[:,0])<=0) or p[0,0]>f[0] or p[-1,0]<f[-1]:
            raise ValueError("Measurement does not cover requested frequency range")
        return np.interp(np.log(f),np.log(p[:,0]),p[:,1])
    l,r=(interp(by_kind[k],full) for k in ("left","right"))
    balance=float(np.median(interp(left,mid)-interp(by_kind["right"],mid)))
    report={"left":left["id"],"right":by_kind["right"]["id"],"balance_db":balance,
            "bands":[],"diagnostics":[],"points":np.column_stack((full,l,r,l-r)).tolist(),
            "qualification":"Relative magnitude at one position. Verify identical amplifier gain, sub muted, EQ and routing. No synchronized phase or absolute SPL."}
    for a,b in [(25,60),(60,120),(120,300),(300,1000),(1000,4000),(4000,8000)]:
        f=full[(full>=a)&(full<=b)]
        if len(f):
            delta=interp(left,f)-interp(by_kind["right"],f)
            report["bands"].append(dict(low=a,high=b,median=float(np.median(delta)),rms=float(np.sqrt(np.mean(delta**2)))))
    report["diagnostics"].append("Midband level difference (L minus R): %.2f dB; do not adjust balance until repeatability is checked."%balance)
    if "combined" in by_kind:
        combined=interp(by_kind["combined"],grid)
        ll,rr=(interp(by_kind[k],grid) for k in ("left","right"))
        # At equal source amplitudes, combined below either isolated channel
        # can indicate cancellation. This is not a phase measurement.
        deficit=combined-np.maximum(ll,rr)
        i=int(np.argmin(deficit))
        report["combined"]=by_kind["combined"]["id"]
        report["combined_below_stronger"]={"frequency":float(grid[i]),"db":float(deficit[i])}
        report["diagnostics"].append("Combined vs stronger isolated speaker: minimum %.2f dB at %.1f Hz. If negative and repeatable, investigate interference."%(deficit[i],grid[i]))
    if optimize:
        anchor=float(np.median(np.concatenate([interp(by_kind[k],mid) for k in ("left","right")])))
        target=anchor+lift*np.clip(np.log2(200/grid)/3,0,1)
        report["filters"]={}
        for k in ("left","right"):
            measured=interp(by_kind[k],grid)
            filters=recommend_cuts(grid,measured,target,np.geomspace(low,high,32),(.7,1,1.4,2,3,4),max_filters=2,max_cut=3,max_hz=high)
            prediction=measured.copy()
            for f in filters:
                prediction+=peq_db(grid,f["frequency"],f["gain_db"],f["q"])
            report["filters"][k]={"filters":filters,"before":float(np.sqrt(np.mean((measured-target)**2))),"after":float(np.sqrt(np.mean((prediction-target)**2)))}
        report["diagnostics"].append("Channel filters are fronts-only predictions, not a combined 2.1 correction. Do not apply until sub-output routing is confirmed; verify all channels after any change.")
    return report


def spatial_analysis(runs, low=25, high=200, lift=6, optimize=False, strategy='strict', mlp_id=None, mlp_weight=60, tolerance=0.5, profiles=None):
    """Equal-weight spatial energy average and conservative common-path cuts."""
    if not all(type(v) in (int,float) and np.isfinite(v) for v in (low,high,lift)) or not (20 <= low < high <= 300 and 0 <= lift <= 12):
        raise ValueError("Invalid spatial correction range")
    if not 2 <= len(runs) <= 6 or len({r["id"] for r in runs}) != len(runs):
        raise ValueError("Select two to six distinct position measurements")
    ref=runs[0]
    if any(r.get("kind")!="combined" for r in runs):
        raise ValueError("Spatial analysis requires combined measurements with identical speaker configuration")
    grid=np.geomspace(low,high,240)
    mid=np.geomspace(500,8000,100)
    curves=[]
    anchors=[]
    for r in runs:
        if any(r.get(k)!=ref.get(k) for k in ("mic_channel","calibration","sweep_peak_dbfs")):
            raise ValueError("Different capture settings; repeat with the same microphone and sweep amplitude")
        for k in ("routing","phase","gain","crossover","slope","eq"):
            if r.get("metadata",{}).get(k)!=ref.get("metadata",{}).get(k):
                raise ValueError("Different reported "+k+"; select one configuration only")
        p=np.asarray(r["points"],dtype=float)
        if p.ndim!=2 or p.shape[1]!=2 or not np.isfinite(p).all() or np.any(p[:,0]<=0) or np.any(np.diff(p[:,0])<=0) or p[0,0]>low or p[-1,0]<8000:
            raise ValueError("Insufficient frequency coverage; increase lower limit")
        curves.append(np.interp(np.log(grid),np.log(p[:,0]),p[:,1]))
        anchors.append(np.interp(np.log(mid),np.log(p[:,0]),p[:,1]))
    m=np.asarray(curves)
    def energy(x):
        maximum=np.max(x,axis=0)
        return maximum+10*np.log10(np.mean(10**((x-maximum)/10),axis=0))
    anchor=float(np.median(energy(np.asarray(anchors))))
    target=anchor+lift*np.clip(np.log2(200/grid)/3,0,1)
    residual=m-target
    avg=energy(m)-target
    minimum=np.min(residual,axis=0)
    maximum=np.max(residual,axis=0)
    spread=maximum-minimum
    def regions(mask,values):
        edges=np.flatnonzero(np.diff(np.r_[False,mask,False]))
        out=[]
        for a,b in zip(edges[::2],edges[1::2]):
            if b-a<3: continue
            i=a+int(np.argmax(np.abs(values[a:b])))
            out.append(dict(low=float(grid[a]),high=float(grid[b-1]),frequency=float(grid[i]),db=float(values[i])))
        return sorted(out,key=lambda v:abs(v["db"]),reverse=True)
    filters=[]
    delta=np.zeros_like(grid)
    before=np.sqrt(np.mean(residual**2,axis=1))
    if strategy not in ("strict","balanced","hybrid","single"):
        raise ValueError("Invalid spatial strategy")
    if type(tolerance) not in (int,float) or not np.isfinite(tolerance) or not 0<=tolerance<=3:
        raise ValueError("Tolerance must be 0–3 dB RMS")
    weights=np.full(len(runs),1/len(runs))
    if strategy in ("hybrid","single"):
        if mlp_id not in [r["id"] for r in runs]:
            raise ValueError("Select the actual central listening measurement")
        if type(mlp_weight) not in (int,float) or not np.isfinite(mlp_weight) or not 0<=mlp_weight<=100:
            raise ValueError("Invalid MLP weight")
        w=1.0 if strategy=="single" else mlp_weight/100
        weights[:]=(1-w)/(len(runs)-1)
        weights[[r["id"] for r in runs].index(mlp_id)]=w
    def scores(d):
        return np.mean((residual+d)**2,axis=1)
    def objective(d):
        return float(weights@scores(d))
    def allowed(d, previous):
        if np.min(d)<-9-1e-8: return False
        rms=np.sqrt(scores(d))
        if strategy=="strict":
            return bool(np.all(rms<=np.sqrt(scores(previous))+1e-9))
        if strategy=="single": return True
        return bool(np.all(rms<=before+tolerance+1e-9))
    if optimize:
        bank=[(float(c),q,g,peq_db(grid,c,g,q)) for c in np.geomspace(low,high,40) for q in (.7,1,1.4,2,3,4) for g in (-1,-2,-3,-4,-5,-6)]
        for _ in range(3):
            best=None
            for c,q,g,d in bank:
                total=delta+d
                if not allowed(total,delta): continue
                score=objective(total)
                if score<objective(delta)-.025 and (best is None or score<best[0]):
                    best=(score,c,q,g,total)
            if best is None: break
            _,c,q,g,delta=best
            filters.append(dict(frequency=c,q=q,gain_db=g))
        # Bounded coordinate refinement, including removal of redundant bands.
        for _ in range(2):
            for i in range(len(filters)-1,-1,-1):
                old=filters[i]
                base=delta-peq_db(grid,old["frequency"],old["gain_db"],old["q"])
                best=(objective(delta),old,delta)
                candidates=[(old["frequency"],old["q"],0)]
                candidates += [(float(c),float(q),float(g)) for c in np.clip(old["frequency"]*np.array([.92,.96,1,1.04,1.08]),low,high) for q in np.clip(old["q"]*np.array([.8,1,1.25]),.5,6) for g in np.clip(old["gain_db"]+np.array([-1,-.5,0,.5,1]),-6,-.5)]
                for c,q,g in candidates:
                    total=base+peq_db(grid,c,g,q)
                    if allowed(total,delta) and objective(total)<best[0]-1e-5:
                        best=(objective(total),dict(frequency=c,q=q,gain_db=g),total)
                _,new,delta=best
                if new["gain_db"]==0: filters.pop(i)
                else: filters[i]=new
    simulations=[]
    if profiles is not None:
        if not isinstance(profiles,list) or len(profiles)>8:
            raise ValueError("At most eight profiles")
        for profile in profiles:
            if not isinstance(profile,dict) or not isinstance(profile.get("name"),str) or not 1<=len(profile["name"])<=100 or not isinstance(profile.get("filters"),list) or len(profile["filters"])>10:
                raise ValueError("Invalid profile")
            d=np.zeros_like(grid)
            for f in profile["filters"]:
                if not isinstance(f,dict) or any(type(f.get(k)) not in (float,int) or not np.isfinite(f[k]) for k in ("frequency","q","gain_db")) or not (20<=f["frequency"]<=300 and .1<=f["q"]<=20 and -12<=f["gain_db"]<=0):
                    raise ValueError("Simulator supports cut-only filters, 20–300 Hz, Q 0.1–20, gain -12–0 dB")
                d+=peq_db(grid,f["frequency"],f["gain_db"],f["q"])
            rms=np.sqrt(scores(d))
            simulations.append(dict(name=profile["name"],weighted=float(np.sqrt(weights@scores(d))),pooled=float(np.sqrt(np.mean(scores(d)))),positions=rms.tolist(),curve=(avg+d).tolist()))
    after=np.sqrt(np.mean((residual+delta)**2,axis=1))
    return dict(count=len(runs),low=low,high=high,lift=lift,anchor=anchor,strategy=strategy,weights=weights.tolist(),tolerance=tolerance,weighted_before=float(np.sqrt(weights@(before**2))),weighted_after=float(np.sqrt(weights@(after**2))),simulations=simulations,
        points=np.column_stack((grid,avg,minimum,maximum,avg+delta,spread)).tolist(),
        persistent_peaks=regions(minimum>=3,minimum),
        persistent_dips=regions(maximum<=-3,maximum),
        variable_regions=regions(spread>=6,spread),
        positions=[dict(id=r["id"],label=r.get("label",r["id"]),position=r.get("metadata",{}).get("position",""),before=float(b),after=float(a)) for r,b,a in zip(runs,before,after)],
        filters=filters,before=float(np.sqrt(np.mean(before**2))),after=float(np.sqrt(np.mean(after**2))),
        qualification="Equal-weight energy average; shared midband anchor, no individual level matching. Persistent means all selected positions exceed +3 or fall below -3 dB; variable means spread >=6 dB. Confirm identical hardware, EQ, routing and gain manually. Common-path magnitude prediction only; verify with new sweeps.")
