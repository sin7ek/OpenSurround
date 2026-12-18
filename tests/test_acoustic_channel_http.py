"""Loopback HTTP integration with a synthetic microphone and DLNA renderer.

Only the hardware I/O thread and discovery are replaced. The real server,
WAV generation, capture analysis, level gate and JSON library are exercised.
No hardware playback or network discovery is performed.
"""
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import time
import unittest
from urllib.request import Request, urlopen
from urllib.error import HTTPError

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
PASSWORD = "synthetic-test-password"


def serve_mock(port, directory):
    import numpy as np
    import acoustic_dlna
    import acoustic_lab
    from acoustic_channels import profile_identity
    from acoustic_session import analyze_capture, reference, RATE
    from acoustic_playback import evaluate_level
    import openacoustic
    acoustic_dlna.interfaces=lambda:[{"ip":"192.168.10.10","interface":"mock"}]
    acoustic_dlna.discover=lambda ip:[{"name":f"Mock {i}","model":"test","peer":f"192.168.10.{i}",
                                    "control":f"http://192.168.10.{i}/control", "service":"test"} for i in (1,2,3)]
    acoustic_lab.detect=lambda:[{"device":"mock","model":"UMIK-1 (mock)","format":"S24_3LE","rate":RATE,"channels":2}]
    original_init=acoustic_lab.AcousticLab.__init__
    def init(self,directory):
        original_init(self,directory, mic_lock_path=Path(directory)/"test-mic.lock")
        if not self.profiles():
            text='"Sens Factor =-1.0dB, SERNO: 123"\n'+"\n".join(f"{f} 0" for f in np.geomspace(10,24000,30))
            self.import_profile(text,90)
    acoustic_lab.AcousticLab.__init__=init
    def capture(self, device, seconds, sweep_request=None, playback=None, level_channel=None, channel_calibration=None):
        # Faithfully return the capture result shape with synthetic, bounded data.
        try:
            result={"state":"completed","seconds":seconds,"frames":seconds*RATE,"finished":time.time()}
            if channel_calibration is not None: result["channel_calibration"]=channel_calibration
            if level_channel is not None:
                rng=np.random.default_rng(42)
                x=rng.normal(0,.0001,RATE*15);x[3*RATE:11*RATE]+=rng.normal(0,.015,8*RATE)
                result["level"]=evaluate_level(x)
                result["level"]["signal"]=playback.signal_stats
                result["level"]["microphone_channels"]=[evaluate_level(x),evaluate_level(x)]
            if sweep_request:
                kind,channel,profile,label,metadata=sweep_request
                x=reference(kind,playback.peak_dbfs)
                y=np.r_[np.zeros(RATE),x*.5,np.zeros(2*RATE)]
                response=analyze_capture(np.column_stack((y,y)),kind,channel,profile,playback.peak_dbfs)
                response["signal"]=playback.signal_stats
                if channel_calibration is not None:
                    response["channel_calibration"]=channel_calibration
                    response["calibration_sha256"]=profile_identity(profile)
                result["response"]=self.library.save(response,label,metadata)
        except Exception as e:
            result={"state":"failed","error":str(e),"finished":time.time()}
        finally:
            with self.lock:
                self.result=result;self.active=False;self.mode=None
    acoustic_lab.AcousticLab.capture=capture
    os.environ["OWS_DASHBOARD_PASSWORD"]=PASSWORD
    sys.argv=["openacoustic.py","--host","127.0.0.1","--port",str(port),"--data-dir",directory]
    openacoustic.main()


class ChannelHttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1",0));port=sock.getsockname()[1]
        self.base=f"http://127.0.0.1:{port}"
        self.auth="Basic "+base64.b64encode(("ows:"+PASSWORD).encode()).decode()
        # Minimal read-only HA mock, separate from the actual OpenAcoustic process.
        from test_acoustic_channel_ha import STATES
        class HAHandler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                if self.path!="/api/states" or self.headers.get("Authorization")!="Bearer mock-ha-token":
                    self.send_error(403);return
                if self.server.fail:
                    self.send_error(503);return
                body=json.dumps(STATES).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
        self.ha=ThreadingHTTPServer(("127.0.0.1",0),HAHandler)
        self.ha.fail=False
        thread=threading.Thread(target=self.ha.serve_forever,daemon=True);thread.start()
        self.addCleanup(self.ha.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.ha.shutdown)
        token_file=Path(self.tmp.name)/"ha.token";token_file.write_text("mock-ha-token");token_file.chmod(0o600)
        env=dict(os.environ,OPENACOUSTIC_HA_URL=f"http://127.0.0.1:{self.ha.server_port}",
                 OPENACOUSTIC_HA_TOKEN_FILE=str(token_file),
                 OPENACOUSTIC_HA_CONFIG_FILE=str(Path(self.tmp.name)/"ha-settings.json"))
        self.proc=subprocess.Popen([sys.executable,__file__,"--mock",str(port),self.tmp.name],
                                   stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env)
        self.addCleanup(self.stop)
        self.token=""
        for _ in range(100):
            try:
                self.token=self.call("/api/status")["token"];break
            except OSError: time.sleep(.05)
        if not self.token: self.fail("Server failed to start")
    def stop(self):
        self.proc.terminate()
        try:self.proc.wait(timeout=4)
        except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait()
    def call(self,path,data=None):
        headers={"Authorization":self.auth,"Origin":self.base,
                 "X-OWS-Token":self.token,"Content-Type":"application/json"}
        req=Request(self.base+path,data=None if data is None else json.dumps(data).encode(),headers=headers)
        with urlopen(req,timeout=5) as res:return json.load(res)
    def wait_result(self):
        for _ in range(100):
            s=self.call("/api/status")["acoustic"]
            if not s["active"] and s["result"]:
                self.assertEqual(s["result"]["state"],"completed",s["result"])
                return s["result"]
            time.sleep(.05)
        self.fail("Capture did not complete")
    def test_ha_settings_http_save_test_disable_and_secret_redaction(self):
        path="/api/acoustic/ha/settings"
        old=self.call(path)
        self.assertEqual(old["source"],"command_line")
        self.assertTrue(old["has_token"])
        self.assertNotIn("mock-ha-token",json.dumps(old))
        # Non-admin/cross-origin requests cannot change credentials.
        for headers in (
            {"Content-Type":"application/json"},
            {"Authorization":self.auth,"Origin":"http://example.test","X-OWS-Token":self.token,"Content-Type":"application/json"},
            {"Authorization":self.auth,"Origin":self.base,"X-OWS-Token":"wrong","Content-Type":"application/json"}):
            req=Request(self.base+path,data=json.dumps({"url":old["url"],"token":""}).encode(),headers=headers)
            with self.assertRaises(HTTPError):urlopen(req,timeout=5)
        with self.assertRaises(HTTPError):self.call(path,{"url":old["url"]+"1","token":""})
        with self.assertRaises(HTTPError):self.call(path,{"url":old["url"],"token":"wrong-token"})
        self.assertEqual(self.call(path),old)
        saved=self.call(path,{"url":old["url"],"token":""})
        self.assertEqual(saved["source"],"saved")
        self.assertEqual(saved["player_count"],1)
        self.assertNotIn("mock-ha-token",json.dumps(saved))
        self.assertNotIn("mock-ha-token",json.dumps(self.call("/api/status")))
        self.assertEqual(self.call("/api/acoustic/ha/test",{})["player_count"],1)
        private=Path(self.tmp.name)/"ha-settings.json"
        self.assertEqual(private.stat().st_mode & 0o777,0o600)
        self.assertEqual(json.loads(private.read_text())["token"],"mock-ha-token")
        disabled=self.call("/api/acoustic/ha/disable",{})
        self.assertFalse(disabled["enabled"])
        self.assertFalse(self.call("/api/status")["acoustic"]["ha_enabled"])
        self.assertNotIn("token",json.loads(private.read_text()))
        with self.assertRaises(HTTPError):self.call("/api/acoustic/ha/players",{})
        # Save a newly entered token without any prior configured connection.
        enabled=self.call(path,{"url":old["url"],"token":"mock-ha-token"})
        self.assertTrue(enabled["enabled"])
        self.assertEqual(enabled["player_count"],1)

    def test_channel_gate_and_storage(self):
        d=self.call("/api/acoustic/discover",{"ip":"192.168.10.10"})["devices"][0]
        self.assertIn("identity",d)
        ctx=dict(speaker="FL",stage="before",output="left",session="HTTP",position="MLP",
                 orientation=90,isolated=True,gain="fixed",eq="OFF",notes="")
        req=dict(renderer=d["id"],kind="left",channel=0,orientation=90,volume_ack=True,
                 peak_dbfs=-6,channel_calibration=ctx)
        with self.assertRaises(HTTPError): self.call("/api/acoustic/sweep",req)
        self.call("/api/acoustic/level",req);self.wait_result()
        with self.assertRaises(HTTPError):
            self.call("/api/acoustic/sweep",dict(req,channel_calibration=dict(ctx,gain="changed")))
        self.call("/api/acoustic/sweep",req)
        run=self.wait_result()["response"]
        self.assertEqual(run["sweep_peak_dbfs"],-12)
        self.assertEqual(run["channel_calibration"]["renderer"]["identity"],d["identity"])
        self.assertEqual(run["channel_calibration"]["level_check"]["state"],"ready")
        self.assertEqual(self.call("/api/acoustic/library")[0]["id"],run["id"])
        with self.assertRaises(HTTPError):self.call("/api/acoustic/sweep",req)
        self.assertEqual(self.call("/api/acoustic/library/"+run["id"])["channel_calibration"],run["channel_calibration"])

    def test_optional_fields_and_ha_snapshot_failure_fallback(self):
        self.assertTrue(self.call("/api/status")["acoustic"]["ha_enabled"])
        self.assertEqual(self.call("/api/acoustic/ha/players",{})["players"][0]["entity_id"],"media_player.wiim_pro")
        d=self.call("/api/acoustic/discover",{"ip":"192.168.10.10"})["devices"][0]
        ctx=dict(speaker="SR",stage="before",output="right",orientation=90,isolated=True,
                 ha_entity="media_player.wiim_pro")
        req=dict(renderer=d["id"],kind="right",channel=0,orientation=90,volume_ack=True,
                 peak_dbfs=-12,channel_calibration=ctx)
        self.call("/api/acoustic/level",req);self.wait_result()
        self.call("/api/acoustic/sweep",req)
        c=self.wait_result()["response"]["channel_calibration"]
        self.assertEqual(c["gain"],"")
        self.assertEqual(c["eq"],"")
        self.assertEqual(c["settings_source"],"home-assistant-reported")
        self.assertEqual(c["home_assistant"]["attributes"]["volume_level"],.43)
        self.assertEqual(c["home_assistant"]["related_entities"]["select.wiim_pro_parametric_eq_preset"]["state"],"Reference")
        self.ha.fail=True
        self.call("/api/acoustic/level",req);self.wait_result()
        self.call("/api/acoustic/sweep",req)
        c=self.wait_result()["response"]["channel_calibration"]
        self.assertEqual(c["home_assistant"]["status"],"read_failed")
        self.assertEqual(len(self.call("/api/acoustic/library")),2)


    def test_complete_before_after_report_and_ui_assets(self):
        for path,marker in (("/",b"Channel Calibration"),
                            ("/channel-calibration.js",b"channel_calibration"),
                            ("/ha-settings.js",b"haSave")):
            req=Request(self.base+path,headers={"Authorization":self.auth})
            with urlopen(req,timeout=5) as res:self.assertIn(marker,res.read())
        devices=self.call("/api/acoustic/discover",{"ip":"192.168.10.10"})["devices"]
        rounds={}
        for stage in ("before","after"):
            ids=[]
            for speaker,output,idx in zip(("FL","FR","C","SL","SR"),
                                          ("left","right","mono","left","right"),(0,0,1,2,2)):
                ctx=dict(speaker=speaker,stage=stage,output=output,session="Complete",position="MLP",
                         orientation=90,isolated=True,gain="fixed",eq="OFF",notes="")
                req=dict(renderer=devices[idx]["id"],kind=output,channel=0,orientation=90,
                         volume_ack=True,peak_dbfs=-12,channel_calibration=ctx)
                self.call("/api/acoustic/level",req);self.wait_result()
                self.call("/api/acoustic/sweep",req)
                ids.append(self.wait_result()["response"]["id"])
            rounds[stage]=ids
        report=self.call("/api/acoustic/channels",dict(rounds,optimize=True))
        self.assertTrue(report["has_after"])
        self.assertEqual(len(report["channels"]),5)
        for row in report["channels"]:
            self.assertAlmostEqual(row["trim_db"],0,places=5)
            self.assertAlmostEqual(row["remaining_trim_db"],0,places=5)
        self.assertEqual(len(self.call("/api/acoustic/library")),10)


if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]=="--mock":
        serve_mock(int(sys.argv[2]),sys.argv[3])
    else: unittest.main()
