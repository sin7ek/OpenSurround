#!/usr/bin/env python3
"""Read-only local OpenSurround dashboard. No root or extra dependencies."""
import argparse
import hmac
import secrets
import base64
import os

import datetime
import json
import re
import subprocess
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from collections import deque

def run(*args):
    try:
        return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT, timeout=3), None
    except (OSError, subprocess.SubprocessError) as exc:
        return "", str(exc) + (": " + str(exc.output).strip() if getattr(exc, "output", None) else "")

def snapshot(config, log, interface):
    port = config["server"]["port"]
    tcp, tcp_error = run("ss", "-tnH", "state", "established", f"( sport = :{port} )")
    wifi, wifi_error = run("iw", "dev", interface, "station", "dump")
    if wifi_error:
        wifi, wifi_error = run("sudo", "-n", "iw", "dev", interface, "station", "dump")
    neighbors, _ = run("ip", "neigh", "show", "dev", interface)
    mac_to_ip = {}
    for line in neighbors.splitlines():
        fields = line.split()
        if "lladdr" in fields:
            mac_to_ip[fields[fields.index("lladdr")+1].lower()] = fields[0]
    sockets = {}
    for line in tcp.splitlines():
        fields = line.split()
        if len(fields) >= 4:
            ip = fields[-1].rsplit(":", 1)[0].strip("[]")
            sockets[ip] = {"send_q": int(fields[-3]), "peer": fields[-1]}
    stations = []
    for block in re.split(r"(?m)^Station ", wifi)[1:]:
        mac = block.split()[0].lower()
        fields = dict(line.strip().split(":", 1) for line in block.splitlines()[1:] if ":" in line)
        stations.append({"mac": mac, "ip": mac_to_ip.get(mac), **{k: fields[k].strip() for k in ("signal", "tx bitrate", "rx bitrate", "tx retries", "tx failed", "tx packets") if k in fields}})
    try:
        with log.open("rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell()-2_000_000))
            lines = f.read().decode("utf-8", "replace").splitlines()
        log_error = None
    except OSError as exc:
        lines, log_error = [], str(exc)
    # Keep historical observations separate from current socket state.
    endpoints = []
    for name, ep in config.get("endpoints", {}).items():
        cid = ep.get("match_client_id", "")
        relevant = [line for line in lines if cid and f"[{cid}]" in line]
        hello = next((line for line in reversed(relevant) if "Received client/hello:" in line), "")
        match = re.search(r"ClientHelloPayload\(name='([^']*)'", hello)
        summary = next((line for line in reversed(relevant) if "Send summary" in line), "")
        endpoints.append({"name": name, "client_id": cid, "player": match.group(1) if match else ep.get("match_name", ""), "channels": ep["source_channels"], "last_summary": summary, "late_chunks_in_tail": sum("Discarding late chunk" in line for line in relevant), "disconnects_in_tail": sum("Connection disconnected" in line for line in relevant)})
    listener, listener_error = run("ss", "-ltnH", f"( sport = :{port} )")
    return {"time": datetime.datetime.now().astimezone().isoformat(), "listening": bool(listener.strip()) if not listener_error else None, "endpoints": endpoints, "sockets": sockets, "stations": stations, "errors": {"tcp": tcp_error, "wifi": wifi_error, "log": log_error, "listener": listener_error}, "events": list(deque((line for line in lines if any(word in line for word in ("stream/start", "Connection disconnected", "WebSocket error", "Endpoint ", "End of WAV", "TimeoutError", "Rejecting"))), maxlen=40))}

HTML = r"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>OpenSurround · Monitor</title><style>
:root{color-scheme:dark;font:16px system-ui;background:#10151d;color:#e4e9f1}body{max-width:1100px;margin:32px auto;padding:0 20px}h1{font-size:30px;margin-bottom:4px}h2{font-size:19px;margin-top:30px}small,p{color:#a7b5c8}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}article,pre{background:#1b2431;border:1px solid #344256;border-radius:12px;padding:16px;overflow-wrap:anywhere}pre{white-space:pre-wrap;font-size:12px;max-height:320px;overflow:auto}summary{cursor:pointer;padding:8px 0}button,input{font:inherit;padding:7px 10px;border:1px solid #536478;border-radius:6px;background:#26384a;color:#e4e9f1}button:not(:disabled){cursor:pointer}button:disabled{opacity:.45}input{width:64px}strong{color:#91d8bf}table{width:100%;border-collapse:collapse;font-size:14px}td,th{text-align:left;padding:10px;border-bottom:1px solid #344256}#network{overflow-x:auto}.error{color:#ffb48c}</style>
<h1>OpenSurround</h1><p>Reference platform / live diagnostics · test monitor</p><p id="status">Connecting…</p><h2>Tests</h2><article><p id="job">No managed test</p><label>Audio cycles <input id="cycles" type="number" min="1" max="20" value="2"></label> <button id="audio" onclick="action('audio')">Start 5.1.2 test</button> <button id="fit" onclick="action('devicefit')">DeviceFit (60 s)</button> <button id="stop" onclick="action('stop')">Stop test</button><p id="actionResult"></p><details><summary>Live test log</summary><pre id="joblog"></pre></details></article><h2>Configured endpoints</h2><section id="nodes"></section><h2>Live TCP & Wi-Fi</h2><div id="network"></div><p>Wi-Fi counters are cumulative; rates are last observed link rates. Endpoint logs are historical, not proof of audible output.</p><h2>Recent events</h2><details><summary>Show recent events</summary><pre id="events"></pre></details><p id="errors" class="error"></p>
<script>
const el=id=>document.getElementById(id);
function tag(t,s){const e=document.createElement(t);e.textContent=s;return e}
let token="";
async function action(kind){try{const r=await fetch("/api/test/"+kind,{method:"POST",headers:{"Content-Type":"application/json","X-OWS-Token":token},body:JSON.stringify({cycles:Number(el("cycles").value)})});const d=await r.json();el("actionResult").textContent=r.ok?"Command accepted":d.error}catch(e){el("actionResult").textContent=String(e)}}
async function refresh(){try{const response=await fetch('/api/status',{cache:'no-store'});if(!response.ok)throw Error(response.status);const d=await response.json();
token=d.token||"";const j=d.test;el('job').textContent=j.kind?j.kind+' · '+(j.active?(j.stopping?'Stopping':'Running'):'Exit code '+j.exit_code):'No managed test';el('joblog').textContent=d.test_log||'';el('audio').disabled=!token||j.active||d.listening!==false;el('fit').disabled=!token||j.active;el('stop').disabled=!token||!j.active||j.stopping;
el('status').textContent=(d.listening===null?'Audio listener unknown':d.listening?'Audio listener online':'Audio listener offline')+' · '+Object.keys(d.sockets).length+' TCP peers · '+d.time;
el('nodes').replaceChildren();for(const n of d.endpoints){const a=tag('article','');a.append(tag('strong',n.name+' · '+(n.player||'Unknown')),tag('p','Channels: '+n.channels.join(', ')+' | ID: '+(n.client_id||'name matching')),tag('p','Late chunks: '+n.late_chunks_in_tail+' · disconnects: '+n.disconnects_in_tail+' (log tail)'),tag('small',n.last_summary||'No audio summary in log tail'));el('nodes').append(a)}
const table=tag('table','');const header=tag('tr','');for(const h of ['IP / MAC','TCP','Send-Q (bytes)','RSSI','TX / RX','Retries / failed'])header.append(tag('th',h));table.append(header);
const rows=[...d.stations];for(const ip of Object.keys(d.sockets))if(!rows.some(s=>s.ip===ip))rows.push({ip});for(const s of rows){const t=d.sockets[s.ip];const tr=tag('tr','');for(const v of [(s.ip||'Unknown IP')+' / '+(s.mac||'—'),t?'Connected':'—',t?t.send_q:'—',s.signal||'—',(s['tx bitrate']||'—')+' / '+(s['rx bitrate']||'—'),(s['tx retries']||'—')+' / '+(s['tx failed']||'—')])tr.append(tag('td',v));table.append(tr)}el('network').replaceChildren(table);el('events').textContent=d.events.join('\n')||'No matching events';el('errors').textContent=Object.entries(d.errors).filter(([k,v])=>v).map(([k,v])=>k+': '+v).join(' | ');
}catch(e){el('status').textContent='Dashboard refresh failed: '+e}finally{setTimeout(refresh,3000)}}refresh();
</script></html>"""

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--log", type=Path, required=True)
    p.add_argument("--interface", default="wlp2s0")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8098)
    p.add_argument("--enable-tests", action="store_true", help="Requires a password")
    p.add_argument("--password-file", type=Path, help="Private file containing the dashboard password")
    a = p.parse_args()
    with a.config.open("rb") as f:
        config = tomllib.load(f)
    from dashboard_test_controller import TestController
    password = os.environ.get("OWS_DASHBOARD_PASSWORD", "")
    if a.password_file:
        try:
            with a.password_file.open("r", encoding="utf-8") as secret:
                if os.fstat(secret.fileno()).st_mode & 0o077:
                    p.error("Password file must not be accessible to group or other users")
                password = secret.read(4097).rstrip("\n")
                if len(password) > 4096:
                    p.error("Password file too large")
        except OSError as exc:
            p.error(f"Cannot read password file: {exc}")
    import ipaddress
    if a.enable_tests and a.host != "localhost":
        try:
            address = ipaddress.IPv4Address(a.host)
        except ValueError:
            p.error("Test controls require an explicit local IPv4 bind address")
        if not (address.is_loopback or any(address in ipaddress.IPv4Network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))):
            p.error("Test controls require loopback or a private LAN address")
    allowed_hosts = {f"{a.host}:{a.port}"}
    if a.host in ("127.0.0.1", "localhost"):
        allowed_hosts.update((f"127.0.0.1:{a.port}", f"localhost:{a.port}"))
    allowed_origins = {"http://" + host for host in allowed_hosts}
    if a.enable_tests and len(password) < 16:
        p.error("Set a dashboard password of at least 16 characters")
    expected = "Basic " + base64.b64encode(("ows:" + password).encode()).decode()
    token = secrets.token_urlsafe(32)
    controller = TestController(Path(__file__).resolve().parents[1], a.config, config["server"]["port"], Path(__file__).resolve().parents[1] / "dashboard-runs", run)
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def authorized(self):
            if a.enable_tests and self.headers.get("Host") not in allowed_hosts:
                self.send_error(403)
                return False
            if not a.enable_tests or hmac.compare_digest(self.headers.get("Authorization", "").encode(), expected.encode()):
                return True
            self.send_response(401)
            self.send_header("WWW-Authenticate", 'Basic realm="OpenSurround"')
            self.end_headers()
            return False

        def reply_json(self, data, status=200):
            body = json.dumps(data).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            if not self.authorized():
                return
            if self.headers.get("Origin") not in allowed_origins:
                self.reply_json({"error": "Invalid origin"}, 403)
                return
            if not a.enable_tests or not hmac.compare_digest(self.headers.get("X-OWS-Token", "").encode(), token.encode()):
                self.reply_json({"error": "Test controls disabled or invalid token"}, 403)
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= 1024:
                    raise ValueError("Invalid request length")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Invalid request")
                kind = self.path.removeprefix("/api/test/")
                if self.path not in ("/api/test/audio", "/api/test/devicefit", "/api/test/stop"):
                    self.reply_json({"error": "Unknown action"}, 404)
                    return
                result = controller.stop() if kind == "stop" else controller.start(kind, data.get("cycles", 2))
                self.reply_json(result)
            except (ValueError, RuntimeError, OSError) as exc:
                self.reply_json({"error": str(exc)}, 409)

        def do_GET(self):
            if not self.authorized():
                return
            if self.path == "/":
                body, mime = HTML.encode(), "text/html; charset=utf-8"
            elif self.path == "/api/status":
                job = controller.status()
                active_log = Path(job["log"]) if job["kind"] == "audio" and job["log"] else a.log
                data = snapshot(config, active_log, a.interface)
                data.update(test=job, test_log=controller.tail(), token=token if a.enable_tests else None)
                body, mime = json.dumps(data).encode(), "application/json"
            else:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    print(f"OpenSurround dashboard: http://{a.host}:{a.port}", flush=True)
    with ThreadingHTTPServer((a.host, a.port), Handler) as server:
        try:
            server.serve_forever()
        finally:
            controller.stop()

if __name__ == "__main__":
    main()
