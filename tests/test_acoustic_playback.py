import io
import sys
import wave
from pathlib import Path
import numpy as np
import pytest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from acoustic_playback import guidance, noise_wav, evaluate_level, RATE
from acoustic_dlna import endpoint, parse_description


def test_guidance():
    assert guidance(-35,-20,-75)["state"]=="ready"
    assert guidance(-65,-50,-85)["state"]=="acceptable"
    assert guidance(-65,-50,-75)["state"]=="raise_or_reduce_noise"
    assert guidance(-65,-50,-95)["state"]=="ready"
    assert guidance(-12,-2,-70)["state"]=="lower"
    assert guidance(-35,-20,-45)["state"]=="raise_or_reduce_noise"
    assert guidance(-52.1,-40,-71)["state"]=="acceptable"
    assert guidance(-35,-20,-75)["quality"]=="excellent"
    assert guidance(-35,-20,-65)["quality"]=="good"


def test_level():
    rng=np.random.default_rng(42)
    x=rng.normal(0,.0001,RATE*15)
    x[RATE*3:RATE*11]+=rng.normal(0,.015,RATE*8)
    assert evaluate_level(x)["state"]=="ready"
    assert evaluate_level(np.zeros(RATE*10))["state"]!="ready"


def test_noise():
    with wave.open(io.BytesIO(noise_wav("left"))) as w:
        assert w.getnframes()==8*RATE
        samples=np.frombuffer(w.readframes(w.getnframes()),dtype="<i2").reshape(-1,2)
    assert not samples[:,1].any()
    assert np.max(np.abs(samples)) == pytest.approx(32767 * 10**(-12/20),abs=2)


def test_renderer_description():
    raw=b"""<root><device><deviceType>urn:schemas-upnp-org:device:MediaRenderer:1</deviceType>
    <friendlyName>Test renderer</friendlyName><serviceList><service>
    <serviceType>urn:schemas-upnp-org:service:AVTransport:1</serviceType>
    <controlURL>/control</controlURL></service></serviceList></device></root>"""
    d=parse_description(raw,"http://192.168.1.5:8080/desc.xml","192.168.1.5")
    assert d["control"]=="http://192.168.1.5:8080/control"
    with pytest.raises(ValueError):
        endpoint("http://127.0.0.1/control","127.0.0.1")
    with pytest.raises(ValueError):
        endpoint("http://192.168.1.6/control","192.168.1.5")


def test_selectable_noise_level():
    def peak(level):
        with wave.open(io.BytesIO(noise_wav("combined",level))) as w:
            x=np.frombuffer(w.readframes(w.getnframes()),dtype="<i2")
        return float(np.max(np.abs(x)))
    assert peak(-30)<peak(-24)<peak(-21)<peak(-18)
    assert peak(-12)<=8231
    with pytest.raises(ValueError):
        noise_wav("combined",0)


def test_interfaces(monkeypatch):
    import acoustic_dlna
    monkeypatch.setattr(acoustic_dlna.subprocess,"check_output",lambda *a,**kw:
        '[{"ifname":"enp3s0","addr_info":[{"family":"inet","scope":"global","local":"192.168.1.140"}]},'
        '{"ifname":"lo","addr_info":[{"family":"inet","scope":"host","local":"127.0.0.1"}]}]')
    assert acoustic_dlna.interfaces()==[{"interface":"enp3s0","ip":"192.168.1.140"}]


def test_noise_corrected_rms():
    g=guidance(-69.4,-50,-74.3)
    assert g["noise_corrected_rms_dbfs"] == pytest.approx(-71.1,abs=.1)
    assert g["estimated_snr_db"] == pytest.approx(3.2,abs=.1)


def test_matched_sweep_reference():
    from acoustic_session import reference, sweep_wav, analyze_capture
    x=reference("left",-18)
    y=np.r_[np.zeros(RATE),x*.5,np.zeros(2*RATE)]
    result=analyze_capture(np.column_stack((y,y)),"left",0,None,-18)
    assert result["sweep_peak_dbfs"]==-18
    assert np.median(np.asarray(result["points"])[20:-20,1]) == pytest.approx(-6.02,abs=.2)
    with wave.open(io.BytesIO(sweep_wav("left",-18))) as w:
        data=np.frombuffer(w.readframes(w.getnframes()),dtype="<i2").reshape(-1,2)
    assert np.max(np.abs(data[:,0]))/32768 == pytest.approx(10**(-18/20),abs=.001)
