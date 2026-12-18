"""Synthetic channel-calibration regression tests (no physical playback)."""
import copy
import io
import sys
import tempfile
import unittest
import wave
from pathlib import Path
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from acoustic_channels import (CHANNELS, analyze_channels, channel_context,
                               library_metadata, profile_identity)
from acoustic_playback import noise_wav, RATE
from acoustic_session import sweep_wav, reference, analyze_capture
from acoustic_library import MeasurementLibrary


def renderer(n):
    return {"peer":f"192.168.10.{n}", "control":f"http://192.168.10.{n}/control",
            "model":"Synthetic", "name":f"Test {n}"}


def fixture(stage="before", levels=(-4,-2,3,-8,0)):
    f = np.geomspace(20,20000,241)
    rows=[]
    for k,output,n,level in zip(CHANNELS,("left","right","mono","left","right"),(1,1,2,3,3),levels):
        ctx=channel_context(dict(speaker=k, stage=stage, output=output,
                                 session="Synthetic", position="MLP", gain="fixed",
                                 eq="OFF", notes="", orientation=90, isolated=True),
                            renderer(n), output, -12)
        response = level + np.zeros_like(f)
        if k=="C":
            # Broad realistic bump outside the trim band.
            response += 5*np.exp(-.5*(np.log2(f/200)/.35)**2)
        rows.append(dict(id=stage+k, kind=output, mic_channel=0, calibration=90,
                         calibration_sha256=profile_identity({"orientation":90}),
                         sweep_peak_dbfs=-18, channel_calibration=ctx,
                         created=1 if stage=="before" else 2,
                         points=np.column_stack((f,response)).tolist(), correlation=.9))
    return rows


class ChannelTests(unittest.TestCase):
    def test_wave_routing(self):
        for kind in ("left","right","mono"):
            for fn,args in ((noise_wav,(-6,)),(sweep_wav,(-12,))):
                with wave.open(io.BytesIO(fn(kind,*args))) as w:
                    self.assertEqual((w.getframerate(),w.getnchannels(),w.getsampwidth()),(RATE,2,2))
                    pcm=np.frombuffer(w.readframes(w.getnframes()),dtype="<i2").reshape(-1,2)
                if kind=="left":
                    self.assertFalse(pcm[:,1].any())
                elif kind=="right":
                    self.assertFalse(pcm[:,0].any())
                else:
                    np.testing.assert_array_equal(pcm[:,0],pcm[:,1])
                self.assertAlmostEqual(np.max(abs(pcm))/32767,10**(args[0]/20), places=4)
        with self.assertRaises(ValueError): noise_wav("mono",-3)
        with self.assertRaises(ValueError): sweep_wav("mono",-6)
        with wave.open(io.BytesIO(noise_wav("left"))) as w:
            pcm=np.frombuffer(w.readframes(w.getnframes()),dtype="<i2")
        self.assertAlmostEqual(np.max(abs(pcm))/32767,10**(-12/20),places=4)

    def test_mono_capture_transfer(self):
        x=reference("mono",-12)
        y=np.r_[np.zeros(RATE),x*.5,np.zeros(2*RATE)]
        result=analyze_capture(np.column_stack((y,y)),"mono",0,None,-12)
        self.assertGreater(result["correlation"], .99)
        self.assertAlmostEqual(np.median(np.asarray(result["points"])[20:-20,1]),-6.02,places=1)

    def test_trim_and_fixed_reference(self):
        d=analyze_channels(fixture(),fixture("after",(-2,-2,-2,-2,-2)),optimize=False)
        self.assertAlmostEqual(d["reference_level_db"],-3,places=6)
        rows={r["speaker"]:r for r in d["channels"]}
        for k,trim in zip(CHANNELS,(1,-1,-6,5,-3)):
            self.assertAlmostEqual(rows[k]["trim_db"],trim,places=2)
            self.assertAlmostEqual(rows[k]["remaining_trim_db"],-1,places=2)
        self.assertTrue(d["has_after"])

    def test_cut_only_peq_and_trim_prediction(self):
        d=analyze_channels(fixture(),optimize=True)
        c=d["channels"][2]
        self.assertTrue(c["peq"])
        self.assertLess(c["predicted_shape_rms_db"],c["shape_rms_db"])
        self.assertTrue(all(-4 <= p["gain_db"] < 0 for p in c["peq"]))
        self.assertEqual(c["trim_after_peq_db"], c["trim_db"]-c["peq_midband_shift_db"])
        self.assertTrue(np.isfinite(c["predicted_db"]).all())

    def test_incompatible_inputs_rejected(self):
        before=fixture()
        for change in (
                lambda r:r[1]["channel_calibration"].update(speaker="FL"),
                lambda r:r[1]["channel_calibration"].update(position="Different"),
                lambda r:r[1]["channel_calibration"].update(session="Different"),
                lambda r:r[1]["channel_calibration"].update(noise_peak_dbfs=-6),
                lambda r:r[1].update(calibration_sha256="changed"),
                lambda r:r[1].update(sweep_peak_dbfs=-12),
                lambda r:r[1].update(kind="left"),
                lambda r:r[2]["channel_calibration"].update(renderer=r[0]["channel_calibration"]["renderer"]),
                lambda r:r[2].update(points=[[500,0],[1000,0],[2000,0]])):
            b=copy.deepcopy(before);change(b)
            with self.assertRaises(ValueError): analyze_channels(b,optimize=False)
        after=fixture("after")
        after[0]["created"]=0
        with self.assertRaises(ValueError): analyze_channels(before,after,optimize=False)

    def test_channel_metadata_is_snapshot_and_old_runs_survive(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib=MeasurementLibrary(tmp)
            old=lib.save({"kind":"combined","correlation":.8,"points":[[20,-5],[100,-2]]},"Old")
            source=fixture()[0];ctx=source["channel_calibration"]
            fresh=lib.save(source,"Channel",library_metadata(ctx))
            lib.set_metadata(fresh["id"],{"notes":"Edited descriptive metadata"})
            lib.rename(fresh["id"],"New label")
            self.assertEqual(lib.read(fresh["id"])["channel_calibration"],ctx)
            self.assertEqual(lib.read(old["id"]),old)
            self.assertEqual(len(lib.list()),2)
            self.assertEqual(lib.list()[0]["channel_calibration"],ctx)

    def test_optional_metadata_does_not_weaken_capture_context(self):
        raw=dict(speaker="SR",stage="before",output="right",orientation=90,isolated=True)
        ctx=channel_context(raw,renderer(3),"right",-12)
        self.assertEqual(ctx["session"],"Unspecified session")
        self.assertEqual(ctx["position"],"Unspecified position")
        self.assertEqual(ctx["gain"],"")
        self.assertEqual(ctx["eq"],"")
        self.assertEqual(ctx["settings_source"],"not-recorded")
        with self.assertRaises(ValueError):
            channel_context(dict(raw,ha_entity="switch.not_a_player"),renderer(3),"right",-12)
        with self.assertRaises(ValueError):
            channel_context(dict(raw,isolated=False),renderer(3),"right",-12)
        with self.assertRaises(ValueError):
            channel_context(dict(raw,gain="x"*161),renderer(3),"right",-12)

    def test_context_cannot_claim_different_route(self):
        input_ctx=dict(speaker="C",stage="before",output="mono",session="A",position="MLP",
                       gain="fixed",eq="OFF",notes="",orientation=90,isolated=True)
        with self.assertRaises(ValueError): channel_context(input_ctx,renderer(1),"left",-12)
        with self.assertRaises(ValueError): channel_context(dict(input_ctx,isolated=False),renderer(1),"mono",-12)


if __name__ == "__main__":
    unittest.main()
