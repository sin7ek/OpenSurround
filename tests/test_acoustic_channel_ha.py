"""HA metadata filtering, HTTP read-only contract and optional-state tests."""
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from acoustic_ha import HomeAssistant, HASettings, list_players, snapshot

STATES = [
    {"entity_id":"media_player.wiim_pro","state":"idle","last_updated":"2026-01-01T00:00:00Z",
     "attributes":{"friendly_name":"WiiM Pro","volume_level":.43,"sound_mode":"Flat",
                   "is_volume_muted":False,"media_title":"PRIVATE TRACK","access_token":"NEVER"}},
    {"entity_id":"media_player.wiim_pro_group_master","state":"idle","attributes":{}},
    {"entity_id":"select.wiim_pro_parametric_eq_preset","state":"Reference",
     "last_updated":"2026-01-01T00:00:00Z","attributes":{"options":["PRIVATE"]}},
    {"entity_id":"number.wiim_pro_channel_balance","state":"-0.1",
     "attributes":{"unit_of_measurement":"ratio"}},
    {"entity_id":"number.wiim_pro_other_channel_balance","state":"0.8","attributes":{}},
    {"entity_id":"sensor.private_sensor","state":"PRIVATE","attributes":{}}
]


class HAStateTests(unittest.TestCase):
    def test_only_selected_audio_fields(self):
        self.assertEqual([x["entity_id"] for x in list_players(STATES)],["media_player.wiim_pro"])
        result=snapshot(STATES,"media_player.wiim_pro",10)
        self.assertEqual(result["status"],"reported")
        self.assertEqual(result["attributes"]["volume_level"],.43)
        self.assertEqual(result["retrieved_at"],10)
        self.assertEqual(result["related_entities"]["number.wiim_pro_channel_balance"]["state"],"-0.1")
        self.assertEqual(result["related_entities"]["select.wiim_pro_parametric_eq_preset"]["state"],"Reference")
        encoded=json.dumps(result)
        for excluded in ("PRIVATE","NEVER","other_channel_balance","access_token","media_title"):
            self.assertNotIn(excluded,encoded)
        self.assertEqual(snapshot(STATES,"media_player.missing")["status"],"unavailable")
        with self.assertRaises(ValueError):snapshot(STATES,"../api/config")

    def test_fixed_read_only_origin_and_token_permissions(self):
        seen=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_GET(self):
                seen.append((self.path,self.headers.get("Authorization")))
                if self.server.fail:
                    self.send_response(302);self.send_header("Location","http://127.0.0.1:1/other");self.end_headers();return
                raw=json.dumps(STATES).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
            server.fail=False
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    token=Path(tmp)/"secret";token.write_text("test-only-token");os.chmod(token,0o600)
                    url=f"http://127.0.0.1:{server.server_port}"
                    ha=HomeAssistant(url,token)
                    self.assertEqual(ha.players()[0]["name"],"WiiM Pro")
                    self.assertEqual(ha.snapshot("media_player.wiim_pro")["attributes"]["volume_level"],.43)
                    server.fail=True
                    with self.assertRaises(RuntimeError):ha.players()
                    self.assertEqual(seen,[("/api/states","Bearer test-only-token")]*3)
                    with self.assertRaises(ValueError):HomeAssistant(url+"/api",token)
                    os.chmod(token,0o644)
                    with self.assertRaises(ValueError):HomeAssistant(url,token)
            finally:server.shutdown();thread.join()

    def test_persisted_settings_restart_precedence_and_no_secret_echo(self):
        with tempfile.TemporaryDirectory() as tmp:
            token=Path(tmp)/"legacy";token.write_text("test-only-token");token.chmod(0o600)
            path=Path(tmp)/"settings.json"
            origin="http://127.0.0.1:8123"
            from unittest.mock import patch
            cfg=HASettings(path,origin,token)
            self.assertEqual(cfg.status()["source"],"command_line")
            self.assertFalse(path.exists())
            with patch.object(HomeAssistant,"players",return_value=[{}]) as read:
                with self.assertRaises(ValueError):cfg.save("http://127.0.0.1:8124","")
                read.assert_not_called()
                cfg.save(origin,"")
            self.assertEqual(path.stat().st_mode & 0o777,0o600)
            self.assertNotIn("test-only-token",json.dumps(cfg.status()))
            reopened=HASettings(path,"http://127.0.0.1:8124",token)
            self.assertEqual(reopened.status()["url"],origin)
            self.assertEqual(reopened.status()["source"],"saved")
            with patch.object(HomeAssistant,"players",side_effect=RuntimeError("test failed")):
                with self.assertRaises(RuntimeError):reopened.save(origin,"new-token")
            self.assertEqual(json.loads(path.read_text())["token"],"test-only-token")
            reopened.disable()
            self.assertFalse(HASettings(path,origin,token).status()["enabled"])
            self.assertNotIn("token",json.loads(path.read_text()))
            self.assertEqual(token.read_text(),"test-only-token") # legacy file untouched
            path.chmod(0o644)
            self.assertEqual(HASettings(path,origin,token).status()["source"],"error")
            # Repair an unreadable config without reusing its token.
            broken=HASettings(path,origin,token)
            with patch.object(HomeAssistant,"players",return_value=[]):
                broken.save(origin,"replacement")
            self.assertEqual(path.stat().st_mode & 0o777,0o600)


if __name__=="__main__":
    unittest.main()
