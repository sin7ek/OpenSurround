"""Finite test audio served only to the selected renderer."""
import io
import secrets
import threading
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import numpy as np
from acoustic_session import sweep_wav

RATE = 48000


def noise_wav(kind):
    if kind not in ("left","right","sub","combined"):
        raise ValueError("Invalid channel selection")
    n = RATE * 8
    rng = np.random.default_rng(42)
    f = np.fft.rfftfreq(n, 1/RATE)
    band = (f >= (25 if kind=="sub" else 40)) & (f <= (120 if kind=="sub" else 10000))
    spec = np.zeros(len(f), dtype=complex)
    spec[band] = np.exp(1j*rng.uniform(0,2*np.pi,band.sum())) / np.sqrt(f[band])
    x = np.fft.irfft(spec,n)
    x *= 10**(-24/20)/np.max(np.abs(x))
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
    snr = rms-background
    if clipped or peak > -6 or rms > -18:
        state = "lower"
    elif rms < -55 or snr < 25:
        state = "raise_or_reduce_noise"
    else:
        state = "ready"
    return {"state":state,"rms_dbfs":rms,"peak_dbfs":peak,"estimated_snr_db":snr,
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
