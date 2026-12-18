"""Finite test audio served only to the selected renderer."""
import io
import secrets
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import numpy as np
from acoustic_session import sweep_wav
from acoustic_channels import NOISE_PEAKS

RATE = 48000


def noise_wav(kind, peak_dbfs=-12):
    if peak_dbfs not in NOISE_PEAKS:
        raise ValueError('Invalid test signal level')
    if kind not in ("left","right","sub","combined","mono"):
        raise ValueError("Invalid channel selection")
    n = RATE * 8
    rng = np.random.default_rng(42)
    f = np.fft.rfftfreq(n, 1/RATE)
    band = (f >= (25 if kind=="sub" else 40)) & (f <= (120 if kind=="sub" else 10000))
    spec = np.zeros(len(f), dtype=complex)
    spec[band] = np.exp(1j*rng.uniform(0,2*np.pi,band.sum())) / np.sqrt(f[band])
    x = np.fft.irfft(spec,n)
    x *= 10**(peak_dbfs/20)/np.max(np.abs(x))
    fade = np.linspace(0,1,RATE//10)
    x[:len(fade)] *= fade
    x[-len(fade):] *= fade[::-1]
    stereo = np.column_stack((x,x))
    if kind=="left":
        stereo[:,1]=0
    if kind=="right":
        stereo[:,0]=0
    out=io.BytesIO()
    with wave.open(out,"wb") as w:
        w.setparams((2,2,RATE,0,"NONE","not compressed"))
        w.writeframes(np.rint(stereo*32767).astype("<i2").tobytes())
    return out.getvalue()


def guidance(rms, peak, background, clipped=0):
    """Digital capture quality only; not calibrated SPL or a hearing safety check."""
    total_ratio = 10**((rms-background)/10)
    snr = float(10*np.log10(max(total_ratio-1, 1e-12)))
    corrected = background + snr
    if clipped or peak > -6 or rms > -18:
        state = "lower"
    elif snr < 15:
        state = "raise_or_reduce_noise"
    elif snr < 25:
        state = "acceptable"
    else:
        state = "ready"
    return {"state":state,"rms_dbfs":rms,"noise_corrected_rms_dbfs":corrected,"peak_dbfs":peak,"estimated_snr_db":snr,
            "quality":("insufficient" if state in ("lower","raise_or_reduce_noise") else "acceptable" if snr<25 else "good" if snr<35 else "excellent"),
            "units":"dBFS; absolute SPL not validated"}


class AudioOffer:
    def __init__(self, local_ip, peer, data):
        self.path="/"+secrets.token_urlsafe(24)+".wav"
        self.expires=time.monotonic()+35
        offer=self
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def setup(self):
                super().setup()
                self.connection.settimeout(4)
            def send_audio(self,head=False):
                if (self.client_address[0]!=peer or self.path!=offer.path
                        or time.monotonic()>offer.expires):
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type","audio/wav")
                self.send_header("Content-Length",str(len(data)))
                self.send_header("Cache-Control","no-store")
                self.end_headers()
                if not head:
                    self.wfile.write(data)
            def do_GET(self):
                self.send_audio()
            def do_HEAD(self):
                self.send_audio(True)
        self.server=ThreadingHTTPServer((local_ip,0),Handler)
        self.url=f"http://{local_ip}:{self.server.server_port}{self.path}"
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.timer=threading.Timer(35,self.close)
        self.timer.daemon=True
        self.lock=threading.Lock()
        self.closed=False
        self.timer.start()

    def close(self):
        with self.lock:
            if self.closed:
                return
            self.closed=True
            self.timer.cancel()
            self.server.shutdown()
            self.server.server_close()


def evaluate_level(samples):
    """Use loudest three contiguous seconds after the initial noise-floor sample."""
    x=np.asarray(samples,dtype=float)
    if len(x)<RATE*5 or not np.isfinite(x).all():
        raise ValueError("Invalid level capture")
    def db(v):
        return float(20*np.log10(max(float(v),1e-12)))
    background=db(np.sqrt(np.mean(x[:RATE]**2)))
    windows=x[RATE:len(x)//RATE*RATE].reshape(-1,RATE)
    powers=np.mean(windows**2,axis=1)
    i=int(np.argmax(np.convolve(powers,np.ones(3)/3,mode="valid")))
    selected=windows[i:i+3]
    rms=db(np.sqrt(np.mean(selected**2)))
    peak=db(np.max(np.abs(x)))
    result=guidance(rms,peak,background,int(np.count_nonzero(np.abs(x)>=.999999)))
    result["background_dbfs"]=background
    result["window_start_s"]=i+1
    result["timeline_dbfs"]=[db(np.sqrt(p)) for p in powers]
    result["stability_db"]=float(max(db(np.sqrt(p)) for p in powers[i:i+3])-min(db(np.sqrt(p)) for p in powers[i:i+3]))
    if result["state"] in ("ready","acceptable") and result["stability_db"]>3:
        result["state"]="unstable"
        result["quality"]="insufficient"
    return result


class Playback:
    def __init__(self, local_ip, device, kind, level=False, peak_dbfs=-24):
        self.local_ip=local_ip
        self.device=device
        self.peak_dbfs=peak_dbfs
        self.data=noise_wav(kind, peak_dbfs) if level else sweep_wav(kind, peak_dbfs)
        with wave.open(io.BytesIO(self.data)) as w:
            x=np.frombuffer(w.readframes(w.getnframes()),dtype="<i2").reshape(-1,2).astype(float)/32768
        self.signal_stats={"requested_peak_dbfs":peak_dbfs,"channels":[{"peak_dbfs":float(20*np.log10(max(np.max(np.abs(v)),1e-12))),"rms_dbfs":float(20*np.log10(max(np.sqrt(np.mean(v*v)),1e-12)))} for v in x.T]}
        self.offer=None
        self.lock=threading.Lock()
        self.closed=False

    def play(self):
        from acoustic_dlna import play
        with self.lock:
            if self.closed:
                return
            self.offer=AudioOffer(self.local_ip,self.device["peer"],self.data)
            play(self.device,self.offer.url)

    def close(self):
        from acoustic_dlna import stop
        with self.lock:
            self.closed=True
            if self.offer:
                try:
                    stop(self.device)
                finally:
                    self.offer.close()
                    self.offer=None
