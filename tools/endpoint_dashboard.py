#!/usr/bin/env python3
"""Read-only local OpenSurround dashboard. No root or extra dependencies."""
import argparse
import threading
import time
import hmac
import secrets
import base64
import os
from pathlib import Path

import datetime
import json
import re
import subprocess
import tomllib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from collections import deque

def run(*args):
    try:
        return subprocess.check_output(args, text=True, stderr=subprocess.STDOUT, timeout=3), None
    except (OSError, subprocess.SubprocessError) as exc:
        return "", str(exc) + (": " + str(exc.output).strip() if getattr(exc, "output", None) else "")

POLICY_HELPER = Path("/usr/local/sbin/ows-network-policy")
POLICY_ACTIONS = {"discover", "close", "approve", "revoke", "internet-on", "internet-off"}

def network_policy(action="status", mac=""):
    if not POLICY_HELPER.is_file():
        return {"available": False, "error": "Network policy not installed"}
    if action not in POLICY_ACTIONS | {"status"}:
        raise ValueError("Invalid network action")
    if action in ("approve", "revoke"):
        if not isinstance(mac, str) or not re.fullmatch(r"[0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5}", mac):
            raise ValueError("Invalid MAC address")
    else:
        mac = ""
    result = subprocess.run(["sudo", "-n", str(POLICY_HELPER), action],
                            input=mac + "\n", text=True, capture_output=True, timeout=15)
    if result.returncode:
        raise RuntimeError(result.stderr.strip()[-1000:] or "Network policy command failed")
    if action == "status":
        return {"available": True, **json.loads(result.stdout)}
    return {"ok": True}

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
        stations.append({"mac": mac, "ip": mac_to_ip.get(mac), **{k: fields[k].strip() for k in ("signal", "tx bitrate", "rx bitrate", "tx retries", "tx failed", "tx packets", "associated", "authorized") if k in fields}})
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
:root{color-scheme:dark;font:16px system-ui;background:#10151d;color:#e4e9f1}body{max-width:1100px;margin:32px auto;padding:0 20px}h1{font-size:30px;margin-bottom:4px}h2{font-size:19px;margin-top:30px}small,p{color:#a7b5c8}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}article,pre{background:#1b2431;border:1px solid #344256;border-radius:12px;padding:16px;overflow-wrap:anywhere}pre{white-space:pre-wrap;font-size:12px;max-height:320px;overflow:auto}summary{cursor:pointer;padding:8px 0}button,input{font:inherit;padding:7px 10px;border:1px solid #536478;border-radius:6px;background:#26384a;color:#e4e9f1}button:not(:disabled){cursor:pointer}button:disabled{opacity:.45}input{width:64px}strong{color:#91d8bf}table{width:100%;border-collapse:collapse;font-size:14px}td,th{text-align:left;padding:10px;border-bottom:1px solid #344256}#network{overflow-x:auto}.error{color:#ffb48c}nav{display:flex;flex-wrap:wrap;gap:12px;padding:12px 0}nav a{color:#91d8bf;text-decoration:none}canvas{width:100%;height:160px}#speakerControls{position:relative;display:grid;grid-template-columns:repeat(5,1fr);grid-template-rows:repeat(5,48px);gap:8px;max-width:560px;margin:20px auto;background:#111923;padding:16px;border:1px solid #344256;border-radius:12px}#speakerControls button{width:100%;padding:4px}#speakerControls .roomLabel{text-align:center;align-self:center;color:#a7b5c8}#systemCards article{min-height:75px}#systemCards strong{display:block;font-size:26px}#syncRows{display:flex;flex-direction:column;gap:12px;min-width:0}#syncRows .syncTableWrap{width:100%;overflow-x:auto;min-width:0}#syncRows table{min-width:720px;overflow-wrap:normal}#syncRows th{white-space:normal;word-break:normal;font-size:12px;color:#a7b5c8}#syncRows td{white-space:nowrap;font-variant-numeric:tabular-nums}#syncRows td,#syncRows th{padding:9px 8px}#syncRows p{margin:0;padding:10px 12px;border-left:3px solid #bc9857;background:#202b39;border-radius:4px}#syncRows details{width:100%;min-width:0}#syncRows .syncMetrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px}#syncRows .syncMetrics article{padding:12px}#syncRows .syncMetrics strong{display:block;font-size:22px}#syncRows .syncBar{height:9px;background:#344256;border-radius:4px;overflow:hidden}#syncRows .syncBar span{display:block;height:100%;background:#79bfa8}</style>
<h1>OpenSurround</h1><p>Reference platform / live diagnostics · test monitor</p><p id="status">Connecting…</p><nav><a href="#updates">Updates</a> <a href="#overview">Overview</a> <a href="#speakers">Speakers</a> <a href="#diagnostics">Diagnostics</a> <a href="#access">Network</a> <a href="#history">History</a> <a href="#acoustic">Acoustic Lab</a> <a href="#sync">Synchronisation</a> <a href="#fitAcoustic">DeviceFit Acoustic</a></nav><h2 id="updates">Software updates</h2><article><p>Development channel · feature/reference-platform-512</p><p id="updateState">Checking local status…</p><button id="updateCheck">Check for updates</button> <button id="updateApply" disabled>Install checked update</button><p id="updateMessage"></p><details><summary>Changes and diagnostic output</summary><pre id="updateLog"></pre></details><small>Updates run only while idle. Candidate tests and service health checks run before acceptance. Dependency or installer changes require manual maintenance. Session gain and delay settings reset after restart.</small></article><h2 id="overview">System overview</h2><section id="systemCards"></section><h2 id="speakers">Audio engine</h2><article><p id="engineState">Checking engine…</p><p id="speakerControls"></p><small>Individual speaker tests use the configured channel map. Start with low amplifier volume.</small></article><h2>Calibration</h2><article><p>Session settings (reset after engine restart). Gain and delay apply per endpoint pair.</p><label>Endpoint <select id="calEndpoint"></select></label> <label>Gain dB <input id="calGain" type="number" min="-30" max="0" step="0.5"></label> <label>Delay ms <input id="calDelay" type="number" min="0" max="200" step="0.1"></label> <button id="calApply" onclick="calibrate(false)">Apply</button><p><label>Preroll ms <input id="calLead" type="number" min="100" max="3000" step="100"></label> <button id="leadApply" onclick="calibrate(true)">Apply preroll</button></p><small>Preroll is not measured end-to-end latency. Lower values are experimental.</small><p id="calResult"></p></article><h2>Tests</h2><article><p id="job">No managed test</p><label>Audio cycles <input id="cycles" type="number" min="1" max="20" value="2"></label> <button id="audio" onclick="action('audio')">Start 5.1.2 test</button> <button id="fit" onclick="action('devicefit')">DeviceFit (60 s)</button> <button id="stop" onclick="action('stop')">Stop test</button><p id="actionResult"></p><details><summary>Live test log</summary><pre id="joblog"></pre></details></article><h2>Configured endpoints</h2><section id="nodes"></section><article><h3>Endpoint Manager</h3><p>Replace an existing endpoint with an approved device. Keep channel routing; reset gain and delay.</p><label>Endpoint name <input id="replaceName" style="width:160px" placeholder="center-sub"></label> <label>New client ID <input id="replaceId" style="width:220px"></label> <button id="replaceEndpoint">Replace endpoint</button><p id="replaceResult"></p><small>Approve the new MAC first. Find its client ID in the engine journal after its rejected connection attempt.</small></article><h2 id="access">Network access</h2><article><p id="policyStatus">Loading…</p><p id="policyMacs"></p><div id="policyControls"><button onclick="netAction('discover')">Discovery (120 s)</button> <button onclick="netAction('close')">Close discovery</button> <button onclick="netAction('internet-on')">Internet on</button> <button onclick="netAction('internet-off')">Internet off</button><p><label>MAC <input id="policyMac" style="width:190px" placeholder="aa:bb:cc:dd:ee:ff"></label> <button onclick="netAction('approve')">Approve</button> <button onclick="netAction('revoke')">Revoke</button></p></div><p id="policyResult"></p><small>Packet filtering, not Wi-Fi association control. Discovery allows DHCP only for unknown MACs; audio still requires a registered MAC and configured client ID. Internet is optional public IPv4 forwarding.</small></article><h2 id="diagnostics">Live TCP & Wi-Fi</h2><section><article><strong>RSSI (dBm)</strong><canvas id="rssiChart"></canvas></article><article><strong>TCP Send-Q (bytes)</strong><canvas id="queueChart"></canvas></article></section><p id="chartLegend"></p><small>Recent samples while the dashboard is open. Gaps mean no observation, not zero.</small><div id="network"></div><p>Wi-Fi counters are cumulative; rates are last observed link rates. Endpoint logs are historical, not proof of audible output.</p><h2 id="acoustic">Acoustic Lab</h2><article><p id="micDevice">Checking USB microphone…</p><p><label>Orientation <select id="micAngle"><option value="90">90°</option><option value="0">0°</option></select></label> <input type="file" id="micFile" accept=".txt" style="width:auto;max-width:100%"> <button id="micImport" onclick="micImport()">Import calibration</button></p><p id="micProfiles"></p><canvas id="micCurve"></canvas><p><label>Capture seconds <input id="micSeconds" type="number" min="1" max="30" value="10"></label> <button id="micStart" onclick="micStart()">Capture / noise floor</button></p><p><button id="micMonitor" onclick="micPost('monitor',{})">Start live monitor</button> <button id="micStop" onclick="micPost('stop',{})">Stop monitor</button> <label>Meter range <select id="micRange"><option value="-100,-30">Quiet · −100 to −30 dBFS</option><option value="-80,0">Normal · −80 to 0 dBFS</option><option value="-120,-50">Very quiet · −120 to −50 dBFS</option></select></label></p><section id="micMeters"></section><small>Live monitor stops automatically after five minutes. Range changes display only.</small><p id="micResult"></p><p id="micAction"></p><small>Native USB capture, two hardware channels displayed separately. Levels are dBFS, not SPL. Capture is explicit and bounded; no recorded audio is stored. Calibration curves are stored locally, not yet applied to levels.</small></article><h2>Playback device and level check</h2><article><label>Network <select id="dlnaIp" style="min-width:220px"></select></label> <button id="dlnaScan">Scan DLNA</button> <select id="dlnaDevice"><option value="">Manual playback</option></select><p id="dlnaStatus"></p><p><label>Measurement <select id="stKind"><option value="left">Left</option><option value="right">Right</option><option value="sub">Subwoofer only</option><option value="combined" selected>Combined 2.1</option></select></label> <label>Microphone channel <select id="stChannel"><option value="0">1</option><option value="1">2</option></select></label></p><p><label><input id="stAck" type="checkbox"> I have checked that the amplifier is set to a safe listening volume.</label></p><label>Noise peak <select id="dlnaPeak"><option>-30</option><option selected>-24</option><option>-21</option><option>-18</option><option>-15</option><option>-12</option></select> dBFS</label> <button id="dlnaLevel">Start level check (8 s noise)</button> <button id="dlnaStop">Stop capture / playback</button><details><summary>Measurement diagnostics</summary><pre id="dlnaDiagnostics"></pre><canvas id="dlnaTimeline" style="width:100%;height:160px"></canvas></details><p id="dlnaAdvice">Confirm safe amplifier volume before playback.</p><meter style="width:100%;height:28px" id="dlnaMeter" min="-90" max="0" low="-55" high="-18" optimum="-35" value="-90"></meter><p><small>Digital microphone level, not calibrated SPL. Adjust amplifier manually; repeat level check after adjustment. Green indicates provisional capture quality, not hearing safety.</small></p></article><h2>Stereo / subwoofer measurement (experimental)</h2><article><p>Download the selected WAV and prepare playback through the actual stereo system. Disable repeat, normalization and crossfade. For left/right disable subwoofer; for sub mute both fronts independently. Combined plays both channels. Start at low amplifier volume.</p><a id="stDownload" href="/api/acoustic/sweep/combined.wav" download>Download sweep WAV</a><p><label>Measurement label <input id="stLabel" style="width:min(420px,85%)" maxlength="120" placeholder="Automatic timestamp if empty"></label> <button id="stNewName">Suggest name</button></p><p><label><input id="stReuse" type="checkbox" style="width:auto"> Reuse successful level check for up to 5 minutes. I confirm playback gain, routing, microphone and safe listening level are unchanged.</label></p><p><button id="stStart" disabled>Start measurement</button> <p id="stRequest" role="status" style="color:#e9b55f"></p></p><p>Play WAV once after capture starts, leaving at least one second after the sweep. Calibration uses the orientation selected above. Do not change settings during capture.</p><canvas id="stCurve"></canvas><p id="stStatus"></p><button id="stExport" disabled>Download response JSON</button> <button id="stRename" disabled>Rename measurement</button><small>Provisional relative response, not SPL or synchronized phase. No automatic device changes.</small><h3>Measurement library</h3><button id="stRefresh">Refresh</button> <button id="stLatest">Select latest six</button> <button id="stClear">Deselect all</button> <label>Smoothing <select id="stSmooth"><option value="0">None (binned)</option><option value="12" selected>1/12 octave</option><option value="6">1/6 octave</option><option value="3">1/3 octave</option></select></label><p>Select up to six runs to overlay. Compare only runs with matching playback gain and microphone setup.</p><div id="stHistory"></div><h3>Measurement analysis</h3><p><label>Reference <select id="stRef"></select></label> <label>View <select id="stView"><option value="response">Response</option><option value="difference">Difference vs reference</option></select></label> <label>Range <select id="stRange"><option value="full">20 Hz–20 kHz</option><option value="bass">20–200 Hz</option><option value="mid">200–2000 Hz</option><option value="high">2–20 kHz</option></select></label></p><p><label><input id="stMatch" type="checkbox" style="width:auto"> Match median level (500–8000 Hz)</label> <label><input id="stTarget" type="checkbox" style="width:auto"> Relative house curve</label> <label>Bass lift <input id="stLift" type="number" min="0" max="12" value="6"> dB</label></p><p><button id="stResetZoom">Reset zoom</button> <small>Scroll over chart to zoom; hover to inspect. Level matching is relative, not SPL calibration.</small></p><canvas id="stCompare" style="height:360px;touch-action:pan-y"></canvas><p id="stCursor"></p><p id="stHistoryStatus"></p><div id="stAudit"></div><h3>Subwoofer integration wizard</h3><p>Keep RoomFit and other EQ off, microphone fixed, and main amplifier gain unchanged. Verify the subwoofer is actually audible. Change only one setting per series. Repeat level check whenever a change may raise playback level.</p><p><label>Step <select id="wizStep"><option value="baseline">1. Baseline</option><option value="phase">2. Phase</option><option value="crossover">3. Crossover</option><option value="gain">4. Gain</option><option value="peq">5. PEQ</option><option value="verify">6. Verification</option></select></label> <label>Candidate <select id="wizCandidate"></select></label> <button id="wizName">Prepare measurement label</button></p><p id="wizHelp"></p><p><label>Correction lower Hz <input id="wizLo" type="number" min="20" max="200" value="30"></label> <label>Upper Hz <input id="wizHi" type="number" min="40" max="300" value="200"></label> <label>House curve <select id="wizPreset"><option value="0">Flat</option><option value="3">Gentle +3 dB</option><option value="6" selected>Warm +6 dB</option><option value="9">Strong +9 dB</option><option value="custom">Custom</option></select></label></p><p><button id="wizRank">Rank selected measurements</button> <button id="wizOptimize">Suggest cut-only PEQ for reference</button> <button id="wizExport" disabled>Export analysis JSON</button></p><div id="wizResults"></div><canvas id="wizPrediction" style="height:260px"></canvas><p id="wizStatus"></p><small>Provisional single-position magnitude optimization. No device writes. Do not mix different routing, RoomFit profiles, gain or microphone positions in one candidate series. PEQ prediction assumes a common EQ before both fronts and sub; do not copy it to sub-only EQ.</small></article><h2 id="sync">Synchronisation Lab</h2><article><p>Experimental relative acoustic timing. All seven non-LFE speakers must be audible. Start with low amplifier volume. Keep the microphone stationary and the room quiet.</p><p><label>Cycles <input id="syncCycles" type="number" min="2" max="20" value="5"></label> <label>Microphone channel <select id="syncMic"><option value="0">1</option><option value="1">2</option></select></label> <label>Probe level <select id="syncLevel"><option value="legacy">Original −23.5 dBFS</option><option value="medium">Medium −18 dBFS</option><option value="high">High −12 dBFS</option><option value="maximum">Maximum −6 dBFS</option></select></label> <label><input id="syncVolumeAck" type="checkbox"> Safe listening volume checked</label> <button id="syncStart">Start timing measurement</button> <button id="syncLevelCheck">Check levels (75 s)</button> <button id="syncStop">Cancel measurement</button></p><p id="syncState"></p><p id="syncAction"></p><p id="syncInfo"></p><section id="syncRows"></section><p id="balanceInfo"></p><button id="balanceApply" disabled>Apply suggested level balance</button><small>Matches the quietest endpoint using digital attenuation only. Session settings; repeat level check after applying. LFE excluded.</small><p><label>Saved measurement <select id="syncHistory"></select></label> <button id="syncLoad">View</button> <a id="syncJSON">JSON</a> · <a id="syncCSV">CSV</a></p><small>Relative to FL per cycle, after removing nominal slot offsets. Strongest correlation peak, not necessarily direct arrival. Includes speaker distance and processing. No absolute latency or automatic correction.</small></article><h2 id="fitAcoustic">DeviceFit Acoustic</h2><article><p>Test one registered endpoint channel. Other endpoints may remain disconnected. Use the same probe level and microphone settings as Synchronisation Lab.</p><label>Channel <select id="fitChannel"><option value="0">FL</option><option value="1">FR</option><option value="2">C</option><option value="4">SL</option><option value="5">SR</option><option value="6">HL</option><option value="7">HR</option></select></label> <label>Cycles <input id="fitCycles" type="number" min="5" max="20" value="20"></label> <label>Session <select id="fitPhase"><option value="unlabelled">Normal</option><option value="before_reboot">Before reboot</option><option value="after_reboot">After reboot</option></select></label> <button id="fitAcousticStart">Start endpoint test</button><p id="fitAcousticState"></p><button id="fitRefresh">Refresh qualification</button> <a href="/api/devicefit/acoustic/export" download="devicefit-acoustic.json">Export anonymized profile</a><p><small>Reboot labels are manually assigned. The isolated test measures elapsed timing against the microphone clock, not absolute latency. Results appear in Synchronisation Lab.</small></p><div id="fitProfiles"></div></article><h2 id="history">Test history</h2><article id="historyRows"></article><h2>Recent events</h2><details><summary>Show recent events</summary><pre id="events"></pre></details><p id="errors" class="error"></p>
<script>
const el=id=>document.getElementById(id);
function tag(t,s){const e=document.createElement(t);e.textContent=s;return e}
let token="";
async function micPost(path,data){try{const r=await fetch('/api/acoustic/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify(data)});const d=await r.json();el('micAction').textContent=r.ok?'Accepted':d.error}catch(e){el('micAction').textContent=String(e)}}
async function micImport(){const file=el('micFile').files[0];if(!file||file.size>65536){el('micAction').textContent='Select a calibration text file up to 64 KiB';return}await micPost('import',{orientation:Number(el('micAngle').value),text:await file.text()})}
function micStart(){micPost('capture',{seconds:Number(el('micSeconds').value)})}
let stereoResult=null;
async function dlnaPost(path,data){const r=await fetch('/api/acoustic/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify(data)});const d=await r.json();if(!r.ok)throw Error(d.error||r.status);return d}
el('dlnaScan').onclick=async()=>{try{el('dlnaStatus').textContent='Scanning…';const d=await dlnaPost('discover',{ip:el('dlnaIp').value});const s=el('dlnaDevice');s.replaceChildren(new Option('Manual playback',''));for(const x of d.devices)s.append(new Option(x.name+' · '+x.peer,x.id));el('dlnaStatus').textContent=d.devices.length+' renderer(s) found'}catch(e){el('dlnaStatus').textContent=String(e)}};
el('dlnaLevel').onclick=async()=>{try{if(!el('stAck').checked)throw Error('Confirm safe listening volume using the checkbox above');if(!el('dlnaDevice').value)throw Error('Select renderer');await dlnaPost('level',{renderer:el('dlnaDevice').value,kind:el('stKind').value,channel:Number(el('stChannel').value),volume_ack:true,peak_dbfs:Number(el('dlnaPeak').value)});el('dlnaAdvice').textContent='Checking background and playback…'}catch(e){el('dlnaAdvice').textContent=String(e)}};
el('dlnaStop').onclick=()=>micPost('cancel',{});
function drawLevelTimeline(v){const c=el('dlnaTimeline'),w=Math.max(200,c.clientWidth),h=160;c.width=w;c.height=h;const ctx=c.getContext('2d');const rows=v.microphone_channels||[v];const y=d=>12+(Math.max(-100,Math.min(0,d))/-100)*(h-36);ctx.font='11px system-ui';ctx.fillStyle='#a7b5c8';ctx.strokeStyle='#344256';for(const d of [0,-20,-40,-60,-80,-100]){ctx.beginPath();ctx.moveTo(40,y(d));ctx.lineTo(w-10,y(d));ctx.stroke();ctx.fillText(d+'',4,y(d)+4)}rows.forEach((r,i)=>{const p=[r.background_dbfs,...r.timeline_dbfs];ctx.strokeStyle=i?'#e9b55f':'#78a9ed';ctx.beginPath();p.forEach((d,j)=>{const x=40+j/(p.length-1)*(w-50);j?ctx.lineTo(x,y(d)):ctx.moveTo(x,y(d))});ctx.stroke()});ctx.fillText('Blue: mic 1 · amber: mic 2 · 1 s windows',40,h-3)}
function dlnaView(a,busy){const sel=el('dlnaIp');if(!sel.options.length&&a.interfaces?.length){for(const i of a.interfaces)sel.append(new Option(i.interface+' · '+i.ip,i.ip));if(a.interfaces.some(i=>i.ip===location.hostname))sel.value=location.hostname;}el('dlnaLevel').disabled=!token||busy||a.active||!el('dlnaDevice').value;el('dlnaScan').disabled=!token||a.active;el('dlnaStop').disabled=!token||!a.active;const m=a.meter?.[Number(el('stChannel').value)];if(m)el('dlnaMeter').value=m.rms_dbfs;if(a.mode==='level'){el('dlnaAdvice').textContent='Level check running · '+(m?m.rms_dbfs+' dBFS':'waiting for microphone');return}const v=a.result?.level;if(v){el("dlnaMeter").value=v.rms_dbfs;el("dlnaDiagnostics").textContent=JSON.stringify(v,null,2);drawLevelTimeline(v);el('dlnaAdvice').textContent=({ready:'Green: suitable digital capture level',acceptable:'Acceptable: initial response measurement allowed',lower:'Lower playback volume',raise_or_reduce_noise:'Raise volume gradually if safe, or reduce background noise',unstable:'Repeat check: unstable level'})[v.state]+' · '+v.rms_dbfs.toFixed(1)+' dBFS · '+v.quality+' · SNR '+v.estimated_snr_db.toFixed(1)+' dB';el('dlnaAdvice').style.color=v.state==='ready'?'#70d6b1':'#e9b55f'}}

let stRuns=new Map(), renamedRuns=new Map(), stRows=[];
function suggestName(){const d=new Date();return d.toLocaleDateString('sv-SE')+' '+d.toLocaleTimeString('en-GB')+' | '+el('stKind').selectedOptions[0].textContent}
el('stLabel').value=suggestName();el('stNewName').onclick=()=>{el('stLabel').value=suggestName()};
async function renameRun(run){const label=prompt('Measurement name',renamedRuns.get(run.id)||run.label);if(label===null)return;try{const updated=await dlnaPost('rename',{id:run.id,label});renamedRuns.set(run.id,updated.label);if(stRuns.has(run.id))stRuns.set(run.id,updated);if(stereoResult?.id===run.id)stereoResult=updated;await stRefresh();stDraw()}catch(e){el('stHistoryStatus').textContent=String(e)}}
el('stRename').onclick=()=>{if(stereoResult)renameRun(stereoResult)};
async function stRefresh(){try{const r=await fetch('/api/acoustic/library');if(!r.ok)throw Error(r.status);const rows=await r.json();stRows=rows;const root=el('stHistory');root.replaceChildren();for(const run of rows){const row=tag('p','');const cb=document.createElement('input');cb.type='checkbox';cb.checked=stRuns.has(run.id);cb.onchange=async()=>{try{if(cb.checked){if(stRuns.size>=6){cb.checked=false;return}const r=await fetch('/api/acoustic/library/'+run.id);if(!r.ok)throw Error(r.status);stRuns.set(run.id,await r.json())}else stRuns.delete(run.id);stDraw()}catch(e){cb.checked=false;el('stHistoryStatus').textContent=String(e)}};const link=tag('a','REW text');link.href='/api/acoustic/library/'+run.id+'/text';link.download=run.id+'.txt';const rename=tag('button','Rename');rename.onclick=()=>renameRun(run);const json=tag('a','JSON');json.href='/api/acoustic/library/'+run.id;json.download=(run.label||run.id).replace(/[^a-zA-Z0-9._ -]/g,'_')+'.json';row.append(cb,document.createTextNode(' '+new Date(run.created*1000).toLocaleString()+' · '+run.kind+' · '+run.label+' '),rename,document.createTextNode(' '),json,document.createTextNode(' '),link);root.append(row)}}catch(e){el('stHistoryStatus').textContent=String(e)}}
const stColors=['#78a9ed','#e9b55f','#70d6b1','#c19af5','#f18c8c','#dddddd'];
let stZoom=null,stPlot=null;
function stMedian(a){const s=[...a].sort((a,b)=>a-b),n=s.length;return n?(s[(n-1)>>1]+s[n>>1])/2:null}
function stInterp(p,f){if(!p.length||f<p[0][0]||f>p[p.length-1][0])return null;let lo=0,hi=p.length-1;while(hi-lo>1){const m=(lo+hi)>>1;if(p[m][0]<=f)lo=m;else hi=m}if(lo===hi)return p[lo][1];const t=Math.log(f/p[lo][0])/Math.log(p[hi][0]/p[lo][0]);return p[lo][1]+t*(p[hi][1]-p[lo][1])}
function stDelta(p,q,f){const a=stInterp(p,f),b=stInterp(q,f);return a===null||b===null?null:a-b}
function stDraw(){
 const canvas=el('stCompare'),w=Math.max(200,canvas.clientWidth),h=360,dpr=window.devicePixelRatio||1;canvas.width=w*dpr;canvas.height=h*dpr;const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);
 const raw=[...stRuns.values()],refSelect=el('stRef'),previous=refSelect.value;refSelect.replaceChildren(...raw.map(r=>new Option(r.label||r.kind,r.id)));if(raw.some(r=>r.id===previous))refSelect.value=previous;
 const audit=el('stAudit'),legend=el('stHistoryStatus');audit.replaceChildren();legend.replaceChildren();el('stCursor').textContent='';stPlot=null;if(!raw.length)return;
 const ref=raw.find(r=>r.id===refSelect.value)||raw[0],match=el('stMatch').checked,diff=el('stView').value==='difference',smooth=Number(el('stSmooth').value);
 const compatible=r=>r.kind===ref.kind&&r.mic_channel===ref.mic_channel&&r.calibration===ref.calibration&&r.sweep_peak_dbfs===ref.sweep_peak_dbfs;
 const smoothing=p=>p.map(([f,v])=>[f,smooth?10*Math.log10(p.filter(([g])=>Math.abs(Math.log2(g/f))<=1/(2*smooth)).reduce((a,b,_,arr)=>a+10**(b[1]/10)/arr.length,0)):v]);
 const rp=smoothing(ref.points),runs=raw.map((r,i)=>{const offsets=ref.points.filter(([f])=>f>=500&&f<=8000).map(([f])=>stDelta(r.points,ref.points,f)).filter(v=>v!==null);const offset=compatible(r)&&offsets.length>=10?stMedian(offsets):null;const valid=compatible(r)&&(!match||offset!==null);const p=smoothing(r.points).map(([f,v])=>{const base=diff?stInterp(rp,f):0;return [f,base===null?null:v-base-(match?(offset??0):0)]}).filter(p=>p[1]!==null);return {...r,i,offset,valid,points:p}});
 const bounds={full:[20,20000],bass:[20,200],mid:[200,2000],high:[2000,20000]}[el('stRange').value], [fmin,fmax]=stZoom||bounds;
 const shown=runs.filter(r=>(!diff&&!match)||r.valid);const targetAnchor=stMedian(ref.points.filter(([f])=>f>=500&&f<=8000).map(p=>p[1]));const lift=Math.max(0,Math.min(12,Number(el('stLift').value)||0));const target=f=>targetAnchor+lift*Math.max(0,Math.min(1,Math.log2(200/f)/3));
 const vals=shown.flatMap(r=>r.points.filter(([f])=>f>=fmin&&f<=fmax).map(p=>p[1]));if(diff)vals.push(0);if(!diff&&el('stTarget').checked&&targetAnchor!==null)vals.push(target(fmin),target(fmax));if(!vals.length)return;
 const lo=Math.floor(Math.min(...vals)/5)*5-5,hi=Math.max(lo+10,Math.ceil(Math.max(...vals)/5)*5+5),left=48,right=w-15,top=15,bottom=h-28,x=f=>left+Math.log(f/fmin)/Math.log(fmax/fmin)*(right-left),y=v=>bottom-(v-lo)/(hi-lo)*(bottom-top);
 ctx.font='11px system-ui';ctx.fillStyle='#a7b5c8';ctx.strokeStyle='#344256';for(let i=0;i<=5;i++){const v=lo+(hi-lo)*i/5;ctx.beginPath();ctx.moveTo(left,y(v));ctx.lineTo(right,y(v));ctx.stroke();ctx.fillText(v.toFixed(1),3,y(v)+3)}
 for(const f of [20,30,40,50,60,80,100,150,200,300,500,800,1000,1500,2000,3000,5000,8000,10000,15000,20000]){if(f<fmin||f>fmax)continue;if(x(f)-left<0)continue;ctx.beginPath();ctx.moveTo(x(f),top);ctx.lineTo(x(f),bottom);ctx.stroke();if([20,50,100,200,500,1000,2000,5000,10000,20000].includes(f)||fmax/fmin<12)ctx.fillText(f>=1000?(f/1000)+'k':String(f),Math.min(x(f),right-22),h-7)}
 ctx.save();ctx.beginPath();ctx.rect(left,top,right-left,bottom-top);ctx.clip();
 shown.forEach(r=>{ctx.strokeStyle=stColors[r.i];ctx.lineWidth=r.id===ref.id?2.5:1.5;ctx.beginPath();r.points.forEach(([f,v],i)=>i?ctx.lineTo(x(f),y(v)):ctx.moveTo(x(f),y(v)));ctx.stroke()});
 if(!diff&&el('stTarget').checked&&targetAnchor!==null){ctx.strokeStyle='#ffffff';ctx.setLineDash([6,5]);ctx.beginPath();for(let i=0;i<=100;i++){const f=fmin*(fmax/fmin)**(i/100);i?ctx.lineTo(x(f),y(target(f))):ctx.moveTo(x(f),y(target(f)))}ctx.stroke()}ctx.restore();
 stPlot={fmin,fmax,left,right,runs:shown};
 for(const r of runs){const s=tag('span',(r.label||r.kind)+(r.id===ref.id?' [reference]':'')+(r.valid?'':' [incompatible / no overlap]')+' · ');s.style.color=stColors[r.i];legend.append(s)}
 audit.append(tag('h4','Correction audit — relative to '+(ref.label||ref.kind)));
 const table=tag('table',''),head=tag('tr','');for(const v of ['Measurement','Gain offset','20–40 Hz','40–80 Hz','80–200 Hz','200–500 Hz','500–8000 Hz'])head.append(tag('th',v));table.append(head);
 for(const r of raw){if(r.id===ref.id)continue;const rr=runs.find(v=>v.id===r.id),row=tag('tr','');row.append(tag('td',r.label||r.kind),tag('td',rr.offset===null?'n/a':rr.offset.toFixed(2)+' dB'));for(const [a,b] of [[20,40],[40,80],[80,200],[200,500],[500,8000]]){const ds=ref.points.filter(([f])=>f>=a&&f<b).map(([f])=>stDelta(r.points,ref.points,f)).filter(v=>v!==null);row.append(tag('td',!rr.valid||!ds.length?'n/a':((ds.reduce((s,v)=>s+v,0)/ds.length)-(match?(rr.offset??0):0)).toFixed(2)+' dB'))}table.append(row)}audit.append(table);
 audit.append(tag('small','Band means use unsmoothed log-spaced bins. Positive = higher than reference. Match only equivalent mic placement and playback conditions. Not proof of phase or absolute SPL.'));
 const bass=rp.filter(([f])=>f>=25&&f<=200);if(bass.length&&targetAnchor!==null){const peaks=bass.map(([f,v])=>({f,d:v-target(f)})).sort((a,b)=>b.d-a.d);audit.append(tag('p','Reference vs relative house curve, 25–200 Hz: largest excess '+peaks[0].f.toFixed(1)+' Hz ('+peaks[0].d.toFixed(1)+' dB), lowest point '+peaks.at(-1).f.toFixed(1)+' Hz ('+peaks.at(-1).d.toFixed(1)+' dB). Verify repeatability before EQ.'))}
}
for(const id of ['stRef','stView','stMatch','stTarget','stLift'])el(id).onchange=stDraw;
el('stRange').onchange=()=>{stZoom=null;stDraw()};el('stResetZoom').onclick=()=>{stZoom=null;stDraw()};
el('stCompare').addEventListener('mousemove',e=>{if(!stPlot)return;const p=stPlot,t=Math.max(0,Math.min(1,(e.offsetX-p.left)/(p.right-p.left))),f=p.fmin*(p.fmax/p.fmin)**t;el('stCursor').textContent=f.toFixed(1)+' Hz · '+p.runs.map(r=>{const v=stInterp(r.points,f);return (r.label||r.kind)+': '+(v===null?'n/a':v.toFixed(1)+' dB')}).join(' | ')});
el('stCompare').addEventListener('wheel',e=>{if(!stPlot)return;e.preventDefault();const p=stPlot,t=Math.max(0,Math.min(1,(e.offsetX-p.left)/(p.right-p.left))),center=Math.log(p.fmin)+t*Math.log(p.fmax/p.fmin),span=Math.max(Math.log(1.15),Math.min(Math.log(1000),Math.log(p.fmax/p.fmin)*Math.exp(e.deltaY*.001))),a=Math.max(Math.log(20),Math.min(Math.log(20000)-span,center-t*span));stZoom=[Math.exp(a),Math.exp(a+span)];stDraw()},{passive:false});
window.addEventListener('resize',()=>{if(stRuns.size)stDraw()});
el('stRefresh').onclick=stRefresh;el('stSmooth').onchange=stDraw;
el('stClear').onclick=()=>{stRuns.clear();stRefresh();stDraw()};
el('stLatest').onclick=async()=>{try{const next=new Map();for(const r of stRows.slice(0,6)){const v=await fetch('/api/acoustic/library/'+r.id);if(!v.ok)throw Error(v.status);next.set(r.id,await v.json())}stRuns=next;await stRefresh();stDraw()}catch(e){el('stHistoryStatus').textContent=String(e)}};
stRefresh();
const wizSteps={baseline:{options:['Fronts only','Sub only','Combined'],help:'For fronts only mute the SVS; for sub only independently mute both fronts without changing routing. Combined plays both. Do not rank isolated sources against combined.'},phase:{options:['0°','45°','90°','135°','180°'],help:'Use combined playback with fixed crossover and sub gain. Set SVS phase manually, then measure each candidate. Rank only this phase series.'},crossover:{options:['40 Hz','50 Hz','60 Hz','70 Hz','80 Hz'],help:'Keep the chosen phase and gain fixed. Change only one crossover control; avoid cascading filters unless intentional. Measure each setting.'},gain:{options:['-30 dB','-27 dB','-24 dB','-21 dB','-20 dB'],help:'Keep chosen phase and crossover fixed. Start quiet; recheck level before increases. Measure each candidate.'},peq:{options:['Before PEQ','After PEQ'],help:'Select the winning combined run as reference and request cut-only filters. Apply manually to common WiiM EQ only, then verify.'},verify:{options:['Final verification','Baseline repeat'],help:'Repeat with identical position and gain. Compare against original combined baseline; listen at matched volume.'}};
function wizStep(){const s=wizSteps[el('wizStep').value];el('wizCandidate').replaceChildren(...s.options.map(v=>new Option(v,v)));el('wizHelp').textContent=s.help}
el('wizStep').onchange=wizStep;wizStep();
el('wizName').onclick=()=>{el('stLabel').value='Wizard | '+el('wizStep').value+' | '+el('wizCandidate').value+' | '+suggestName();el('stLabel').scrollIntoView({block:'center'});el('stLabel').focus()};
el('wizPreset').onchange=()=>{if(el('wizPreset').value!=='custom')el('stLift').value=el('wizPreset').value;stDraw()};
let wizReport=null;
function wizInput(){return {ids:[...stRuns.keys()],reference:el('stRef').value,low:Number(el('wizLo').value),high:Number(el('wizHi').value),lift:Number(el('stLift').value)}}
async function wizRun(optimize){const status=el('wizStatus');el('wizRank').disabled=el('wizOptimize').disabled=true;el('wizExport').disabled=true;wizReport=null;el('wizResults').replaceChildren();const canvas=el('wizPrediction');canvas.getContext('2d').clearRect(0,0,canvas.width,canvas.height);status.textContent='Analyzing…';try{const input=wizInput();const report=await dlnaPost('optimize',{...input,optimize});wizReport=report;const root=el('wizResults'),table=tag('table',''),head=tag('tr','');for(const v of ['Candidate','RMS error (dB)','Worst excess (dB)','Deepest deficit (dB)','Relative gain (dB)'])head.append(tag('th',v));table.append(head);for(const r of report.ranking){const row=tag('tr','');for(const v of [r.label,r.rms,r.excess,r.deficit,r.offset])row.append(tag('td',typeof v==='number'?v.toFixed(2):v));table.append(row)}root.append(table);if(report.filters){root.append(tag('h4','Manual common-path PEQ — reference only'));for(const f of report.filters)root.append(tag('p',f.frequency.toFixed(1)+' Hz · '+f.gain_db.toFixed(1)+' dB · Q '+f.q.toFixed(2)));root.append(tag('p','Predicted RMS error '+report.before.toFixed(2)+' → '+report.after.toFixed(2)+' dB. Verify with a new sweep.'));const w=Math.max(200,canvas.clientWidth),h=260;canvas.width=w;canvas.height=h;const ctx=canvas.getContext('2d'),p=report.prediction,lo=Math.floor(Math.min(0,...p.flatMap(v=>v.slice(1)))/5)*5-5,hi=Math.ceil(Math.max(0,...p.flatMap(v=>v.slice(1)))/5)*5+5,x=f=>42+Math.log(f/input.low)/Math.log(input.high/input.low)*(w-55),y=v=>h-22-(v-lo)/(hi-lo)*(h-35);ctx.font='11px system-ui';ctx.fillStyle='#a7b5c8';for(let i=0;i<=5;i++){const v=lo+(hi-lo)*i/5;ctx.strokeStyle='#344256';ctx.beginPath();ctx.moveTo(42,y(v));ctx.lineTo(w-13,y(v));ctx.stroke();ctx.fillText(v.toFixed(0),3,y(v)+3)}for(const [j,color] of [[1,'#e9b55f'],[2,'#70d6b1']]){ctx.strokeStyle=color;ctx.beginPath();p.forEach((v,i)=>i?ctx.lineTo(x(v[0]),y(v[j])):ctx.moveTo(x(v[0]),y(v[j])));ctx.stroke()}root.append(tag('small','Prediction: amber = before, green = after; both relative to target.'))}status.textContent='Analysis complete. Candidate ranking is not a listening preference or proof of phase.';el('wizExport').disabled=false}catch(e){status.textContent=String(e)}finally{el('wizRank').disabled=el('wizOptimize').disabled=false}}
el('wizRank').onclick=()=>wizRun(false);el('wizOptimize').onclick=()=>wizRun(true);el('wizExport').onclick=()=>{if(!wizReport)return;const u=URL.createObjectURL(new Blob([JSON.stringify(wizReport,null,2)],{type:'application/json'})),a=document.createElement('a');a.href=u;a.download='acoustic-analysis.json';a.click();setTimeout(()=>URL.revokeObjectURL(u),1000)};

el('stKind').onchange=()=>{el('stDownload').href='/api/acoustic/sweep/'+el('stKind').value+'.wav'};
let stPending=false;
el('stStart').onclick=async()=>{if(stPending)return;const msg=el('stRequest');if(!el('stAck').checked){msg.textContent='Confirm safe volume in Playback device and level check';return}stPending=true;el('stStart').disabled=true;msg.textContent='Submitting measurement…';try{await dlnaPost('sweep',{kind:el('stKind').value,channel:Number(el('stChannel').value),orientation:Number(el('micAngle').value),volume_ack:true,label:el('stLabel').value,reuse_level:el('stReuse').checked,renderer:el('dlnaDevice').value});msg.textContent='Measurement accepted. Waiting for capture and analysis.';el('stCurve').getContext('2d').clearRect(0,0,el('stCurve').width,el('stCurve').height);el('stExport').disabled=true;el('stRename').disabled=true;el('stLabel').value=suggestName()}catch(e){msg.textContent='Measurement rejected: '+e.message}finally{stPending=false}};
el('stExport').onclick=()=>{if(!stereoResult)return;const u=URL.createObjectURL(new Blob([JSON.stringify(stereoResult,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=u;a.download=(stereoResult.label||'acoustic-'+stereoResult.kind).replace(/[^a-zA-Z0-9._ -]/g,'_')+'.json';a.click();setTimeout(()=>URL.revokeObjectURL(u),1000)};
function stereoView(a,busy){el('stStart').disabled=stPending||!token||busy||a.active||a.devices.length!==1;const r=a.result;if(a.mode==='sweep'){el('stStatus').textContent=el('dlnaDevice').value?'Capture active: automatic DLNA playback':'Capture active: play WAV once now';return}if(!r?.response){if(r?.state==='failed'){el('stStatus').textContent='Capture failed: '+r.error;el('stRequest').textContent='Capture failed: '+r.error;}return}if(stereoResult?.id!==r.response.id){el('stRequest').textContent='Measurement complete';stRefresh()}stereoResult={...r.response,label:renamedRuns.get(r.response.id)||r.response.label};el('stExport').disabled=false;el('stRename').disabled=false;el('stStatus').textContent=stereoResult.kind+' · correlation '+stereoResult.correlation.toFixed(3)+' · '+stereoResult.units;const p=stereoResult.points,c=el('stCurve'),w=Math.max(200,c.clientWidth),h=180;c.width=w;c.height=h;const ctx=c.getContext('2d');const min=Math.floor(Math.min(...p.map(v=>v[1]))/10)*10,max=Math.max(min+10,Math.ceil(Math.max(...p.map(v=>v[1]))/10)*10);const x=f=>42+Math.log(f/p[0][0])/Math.log(p[p.length-1][0]/p[0][0])*(w-54),y=v=>h-22-(v-min)/(max-min)*(h-34);ctx.font='11px system-ui';ctx.fillStyle='#a7b5c8';ctx.strokeStyle='#344256';for(let i=0;i<=4;i++){const v=min+(max-min)*i/4;ctx.beginPath();ctx.moveTo(42,y(v));ctx.lineTo(w-12,y(v));ctx.stroke();ctx.fillText(v.toFixed(0),3,y(v)+3)}for(const f of [20,50,100,200,500,1000,2000,5000,10000,20000]){if(f<p[0][0]||f>p[p.length-1][0])continue;ctx.fillText(String(f),x(f),h-4)}ctx.strokeStyle='#78a9ed';ctx.beginPath();p.forEach(([f,v],i)=>i?ctx.lineTo(x(f),y(v)):ctx.moveTo(x(f),y(v)));ctx.stroke()}
function acousticView(a,busy){if(!a)return;stereoView(a,busy);dlnaView(a,busy);el('micDevice').textContent=a.devices.length?a.devices.map(d=>d.model+' · '+d.device+' · '+d.format+' · '+d.rate+' Hz · '+d.channels+' channels').join(' | '):'No supported USB microphone detected';el('micStart').disabled=!token||busy||a.active||a.devices.length!==1;el('micMonitor').disabled=!token||busy||a.active||a.devices.length!==1;el('micStop').disabled=!token||a.mode!=='monitor';el('micImport').disabled=!token||a.active;el('micProfiles').textContent=a.profiles.map(p=>p.orientation+'° · serial '+p.serial+' · Sens Factor '+p.sensitivity_factor_db+' dB · '+p.points.length+' points').join(' | ')||'No imported calibration';
const canvas=el('micCurve'),w=Math.max(200,canvas.clientWidth),h=160,scale=window.devicePixelRatio||1;canvas.width=w*scale;canvas.height=h*scale;const c=canvas.getContext('2d');c.scale(scale,scale);c.font='11px system-ui';c.fillStyle='#a7b5c8';const left=40,right=w-12,top=10,bottom=h-20;const x=f=>left+Math.log10(f/10)/Math.log10(2000)*(right-left);const low=Math.min(-8,...a.profiles.flatMap(p=>p.points.map(v=>v[1]))),high=Math.max(4,...a.profiles.flatMap(p=>p.points.map(v=>v[1])));const y=v=>bottom-(v-low)/(high-low)*(bottom-top);c.strokeStyle='#344256';for(const f of [10,100,1000,10000,20000]){c.beginPath();c.moveTo(x(f),top);c.lineTo(x(f),bottom);c.stroke();c.fillText(String(f),Math.min(x(f),w-32),h-4)}for(let i=0;i<5;i++){const v=low+(high-low)*i/4;c.beginPath();c.moveTo(left,y(v));c.lineTo(right,y(v));c.stroke();c.fillText(v.toFixed(1),0,y(v)+4)}for(const p of a.profiles){c.strokeStyle=p.orientation===0?'#78a9ed':'#e9b55f';c.beginPath();let first=true;for(const [f,v] of p.points){if(f<10||f>20000)continue;if(first)c.moveTo(x(f),y(v));else c.lineTo(x(f),y(v));first=false}c.stroke()}
renderMic(a);
}
function renderMic(a){
const [low,high]=el('micRange').value.split(',').map(Number);
el('micMeters').replaceChildren();
for(const [i,m] of (a.active?a.meter||[]:a.result?.channels||a.meter||[]).entries()){
const node=tag('article',''),bar=tag('progress','');bar.max=high-low;bar.value=Math.max(0,Math.min(high-low,m.rms_dbfs-low));
node.append(tag('strong','Capture channel '+(i+1)),tag('p','RMS '+m.rms_dbfs+' dBFS · peak '+m.peak_dbfs+' dBFS'),bar,tag('p','Peak hold: '+(m.hold_dbfs??m.peak_dbfs)+' dBFS · clipped samples: '+m.clipped_samples));el('micMeters').append(node)}
el('micResult').textContent=a.active?(a.mode==='monitor'?'Live monitor active':'Capturing…'):a.result?(a.result.state==='failed'?a.result.error:'Capture completed · '+a.result.frames+' frames · stored result'):'Monitor stopped · no completed capture';
el('micStop').disabled=!token||a.mode!=='monitor';
if(a.active)el('micMonitor').disabled=true;
}
async function fastMeter(){try{if(token&&!document.hidden){const r=await fetch('/api/acoustic/meter',{cache:'no-store'});if(!r.ok)throw Error('Meter HTTP '+r.status);const a=await r.json();renderMic(a);}}catch(e){el('micAction').textContent=String(e)}finally{setTimeout(fastMeter,250)}}fastMeter();

let syncSelected=null;
async function syncPost(kind,data){try{const r=await fetch('/api/sync/'+kind,{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify(data)});const d=await r.json();el('syncAction').textContent=r.ok?'Accepted':d.error;if(r.ok&&kind==='start')syncSelected=null}catch(e){el('syncAction').textContent=String(e)}}
function startSync(purpose){const level=el('syncLevel').value;if(level!=='legacy'&&!el('syncVolumeAck').checked){el('syncAction').textContent='Reduce device/amplifier volume and confirm safe level first';return}syncPost('start',{cycles:Number(el('syncCycles').value),mic_channel:Number(el('syncMic').value),level,volume_ack:el('syncVolumeAck').checked,purpose})}
el('syncStart').onclick=()=>startSync('timing');el('syncLevelCheck').onclick=()=>startSync('level');
let balanceId=null;
el('balanceApply').onclick=()=>{if(balanceId&&confirm('Apply measured attenuation to all endpoints? Then repeat the level check.'))syncPost('balance',{run_id:balanceId})};
el('syncStop').onclick=()=>syncPost('stop',{});
el('syncLoad').onclick=async()=>{try{const id=el('syncHistory').value;if(!id)return;const r=await fetch('/api/sync/result/'+id);if(!r.ok)throw Error('History HTTP '+r.status);syncSelected=await r.json();renderSyncResult(syncSelected)}catch(e){el('syncAction').textContent=String(e)}};
el('replaceEndpoint').onclick=async()=>{const endpoint=el('replaceName').value.trim(),client_id=el('replaceId').value.trim();if(!endpoint||!client_id||!confirm('Replace '+endpoint+' and restart audio engine?'))return;try{const r=await fetch('/api/endpoint/replace',{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify({endpoint,client_id})});const d=await r.json();el('replaceResult').textContent=r.ok?'Saved. Connect new endpoint. Backup: '+d.backup:d.error}catch(e){el('replaceResult').textContent=String(e)}};
let fitProfileData=null;
async function loadFitProfiles(){try{const r=await fetch('/api/devicefit/acoustic',{cache:'no-store'});if(!r.ok)throw Error(r.status);fitProfileData=await r.json();renderFitProfiles(fitProfileData)}catch(e){el('fitAcousticState').textContent=String(e)}}
el('fitRefresh').onclick=loadFitProfiles;
el('fitAcousticStart').onclick=()=>{const level=el('syncLevel').value;if(level!=='legacy'&&!el('syncVolumeAck').checked){el('fitAcousticState').textContent='Confirm safe volume in Synchronisation Lab first';return}syncPost('start',{purpose:'fit',cycles:Number(el('fitCycles').value),mic_channel:Number(el('syncMic').value),level,volume_ack:el('syncVolumeAck').checked,fit_channel:Number(el('fitChannel').value),fit_phase:el('fitPhase').value});el('fitAcousticState').textContent='Request sent; follow Synchronisation Lab status'};
function renderFitProfiles(data){const root=el('fitProfiles');root.replaceChildren();if(!data.devices.length)root.append(tag('p','No acoustic timing runs yet'));for(const d of data.devices){const article=tag('article','');article.append(tag('h3',d.player+' · '+d.qualification),tag('p',d.runs.length+' measurement runs'));const table=tag('table',''),head=tag('tr','');for(const h of ['Date / phase','Mode','Channel','Detection','Good','SD ms','Drift ms/min','Range ms','Assessment'])head.append(tag('th',h));table.append(head);for(const run of d.runs){for(const m of run.channels){const tr=tag('tr','');for(const v of [new Date(run.started*1000).toLocaleString()+' / '+run.phase,run.purpose,m.channel,m.valid+'/'+m.expected,m.good+'/'+m.expected,m.jitter_ms??'—',m.drift_ms_per_min??'—',m.range_ms??'—',m.qualification])tr.append(tag('td',typeof v==='number'?v.toFixed(2):v));table.append(tr)}}const wrap=tag('div','');wrap.style.overflowX='auto';wrap.append(table);article.append(wrap);for(const row of d.repeatability)article.append(tag('p',row.channel+' · '+row.level+' · '+row.runs+' runs · relative offset spread '+row.spread_ms+' ms'));for(const row of d.reboot_comparison||[]){const details=tag('details','');details.append(tag('summary',row.channel+' · '+row.level+' · reboot: '+row.before+' → '+row.after));for(const [name,m] of Object.entries(row.metrics))details.append(tag('p',name+': '+(m.before??'—')+' → '+(m.after??'—')+' (change '+(m.change??'—')+')'));article.append(details)}const latest=d.runs[0];if(latest){const chart=tag('canvas','');chart.style.height='240px';article.append(tag('p','Latest run · '+latest.purpose),chart);root.append(article);drawTiming(chart,latest.channels.flatMap(m=>m.series.map(p=>({channel:m.channel,cycle:p.cycle,relative_ms:p.ms}))))}else root.append(article)}}
function drawTiming(canvas,rows){
const w=Math.max(300,canvas.clientWidth),h=240,dpr=window.devicePixelRatio||1;canvas.width=w*dpr;canvas.height=h*dpr;const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);
const points=rows.filter(r=>Number.isFinite(r.relative_ms));if(!points.length)return;
const lo=Math.min(0,...points.map(r=>r.relative_ms)),hi=Math.max(1,...points.map(r=>r.relative_ms)),maxCycle=Math.max(2,...rows.map(r=>r.cycle));
const x=c=>48+(c-1)/(maxCycle-1)*(w-64),y=v=>18+(hi-v)/(hi-lo)*(h-65);
ctx.font='11px system-ui';ctx.fillStyle='#a7b5c8';ctx.strokeStyle='#344256';for(let i=0;i<=4;i++){const v=lo+(hi-lo)*i/4;ctx.beginPath();ctx.moveTo(48,y(v));ctx.lineTo(w-16,y(v));ctx.stroke();ctx.fillText(v.toFixed(1),2,y(v)+4)}
const names=['FL','FR','C','SL','SR','HL','HR'],colors=['#80c9ab','#d6e5ad','#ed907d','#75a9ef','#a1b9ef','#edcc79','#d7a3ef'];names.forEach((name,i)=>{ctx.strokeStyle=ctx.fillStyle=colors[i];ctx.beginPath();let last=null;for(const row of rows.filter(r=>r.channel===name)){if(!Number.isFinite(row.relative_ms)){last=null;continue}if(last===null)ctx.moveTo(x(row.cycle),y(row.relative_ms));else ctx.lineTo(x(row.cycle),y(row.relative_ms));last=row.cycle}ctx.stroke();ctx.fillText(name,48+i*(w-64)/7,h-8)});ctx.fillStyle='#a7b5c8';ctx.fillText('Cycle 1',48,h-28);ctx.fillText(String(maxCycle),w-32,h-28);ctx.fillText('ms',2,10)
}
function renderSyncResult(r){balanceId=null;el('balanceInfo').textContent='';el('balanceApply').disabled=true;el('syncRows').replaceChildren();el('syncInfo').textContent=r?new Date(r.started*1000).toLocaleString()+' · '+r.state+' · '+(r.error||('Preroll '+r.engine_before?.buffer_lead_ms+' ms · background '+(r.background_dbfs??'—')+' dBFS')):'No measurement yet';if(!r)return;
const metrics=tag('div','');metrics.className='syncMetrics';const rows=r.summary||[];if(rows.length){for(const [label,value] of [['Detected',rows.reduce((a,x)=>a+x.valid,0)+' / '+rows.reduce((a,x)=>a+x.expected,0)],['Probe level',r.probe_level||'original'],['Background',(r.background_dbfs??'—')+' dBFS'],['Quality',r.quality_pass===undefined?'Not evaluated':r.quality_pass?'Passed':'Review required']]){const card=tag('article','');card.append(tag('small',label),tag('strong',value));metrics.append(card)}el('syncRows').append(metrics)}const table=tag('table',''),head=tag('tr','');for(const h of ['Channel','Detected','Relative median (ms)','Jitter SD (ms)','Range (ms)','Drift (ms/min)','Est. SNR (dB)','Good quality','Probe RMS (dBFS)'])head.append(tag('th',h));table.append(head);
for(const row of r.summary||[]){const tr=tag('tr','');for(const v of [row.channel,row.valid+'/'+row.expected,row.median_ms??'—',row.jitter_ms??'—',row.range_ms??'—',row.drift_ms_per_min??'—',row.estimated_snr_db??'—',row.good===undefined?'—':row.good+'/'+row.expected,row.probe_rms_dbfs??'—'])tr.append(tag('td',typeof v==='number'?v.toFixed(2):v));table.append(tr)}const wrap=tag('div','');wrap.className='syncTableWrap';wrap.append(table);el('syncRows').append(wrap);if(r.quality_pass!==undefined)el('syncRows').append(tag('p',r.quality_pass?'All probes passed experimental quality thresholds':'Low-confidence or missing probes: do not apply calibration'));if(r.balance){el('balanceInfo').textContent=r.balance.eligible?'Target '+r.balance.target_dbfs+' dBFS · '+r.balance.endpoints.map(x=>x.player+': '+x.level_dbfs+' dBFS → gain '+x.gain_db+' dB').join(' | '):'Balance unavailable: '+r.balance.reason;if(r.balance.eligible&&r.state==='completed'&&Date.now()/1000-r.finished<600)balanceId=r.id}if(r.warning)el('syncRows').append(tag('p',r.warning));if(r.purpose!=='level'&&r.observations?.some(x=>x.relative_ms!==null)){const chart=tag('canvas','');chart.style.height='240px';el('syncRows').append(chart);drawTiming(chart,r.observations)}if(r.pairwise){const details=tag('details','');details.append(tag('summary','All pairwise timing comparisons'));const pairs=tag('table',''),head=tag('tr','');for(const h of ['Reference','Channel','Detected','Median (ms)','SD (ms)'])head.append(tag('th',h));pairs.append(head);for(const row of r.pairwise){const tr=tag('tr','');for(const v of [row.reference,row.channel,row.valid,row.median_ms??'—',row.sd_ms??'—'])tr.append(tag('td',v));pairs.append(tr)}const pairWrap=tag('div','');pairWrap.className='syncTableWrap';pairWrap.append(pairs);details.append(pairWrap);el('syncRows').append(details)}}
function syncView(s,a,e,j){if(!s)return;el('syncState').textContent=s.active?s.stage:'Idle';el('syncStart').disabled=!token||s.active||a.active||e.active||j.active||!e.available;el('syncLevelCheck').disabled=el('syncStart').disabled;el('syncStop').disabled=!token||!s.active;const select=el('syncHistory'),old=select.value;const ids=s.history||[];if(Array.from(select.options).map(o=>o.value).join(',')!==ids.join(',')){select.replaceChildren();for(const id of ids){const option=tag('option',id);option.value=id;select.append(option)}if(ids.includes(old))select.value=old}const id=select.value;for(const [elid,fmt] of [['syncJSON','json'],['syncCSV','csv']]){if(id){el(elid).href='/api/sync/export/'+fmt+'/'+id;el(elid).download='synchronisation-'+id+'.'+fmt}else el(elid).removeAttribute('href')}renderSyncResult(syncSelected||s.result);el('balanceApply').disabled=!token||!balanceId||s.active||a.active||e.active||j.active}
let currentEngine=null;
function fillCalibration(){const n=currentEngine?.endpoints?.find(x=>x.client_id===el("calEndpoint").value);if(n){el("calGain").value=n.gain_db;el("calDelay").value=n.delay_ms}}
el("calEndpoint").onchange=fillCalibration;
async function calibrate(lead){try{const values=lead?{buffer_lead_ms:Number(el("calLead").value)}:{endpoint:el("calEndpoint").value,gain_db:Number(el("calGain").value),delay_ms:Number(el("calDelay").value)};const r=await fetch("/api/calibration",{method:"POST",headers:{"Content-Type":"application/json","X-OWS-Token":token},body:JSON.stringify(values)});const d=await r.json();el("calResult").textContent=r.ok?"Session settings applied":d.error;if(r.ok){currentEngine=d;fillCalibration();el("calLead").value=d.buffer_lead_ms}}catch(e){el("calResult").textContent=String(e)}}
const colors=['#68c8b0','#78a9ed','#e9b55f','#db91c4','#9caf77','#b3a5e8'];
function plot(id,samples,macs,key,min,max){
 const canvas=el(id), w=Math.max(200,canvas.clientWidth),h=160,scale=window.devicePixelRatio||1;
 canvas.width=w*scale;canvas.height=h*scale;const ctx=canvas.getContext('2d');ctx.scale(scale,scale);
 const left=48,top=10,right=w-10,bottom=h-20;
 ctx.font='11px system-ui';ctx.fillStyle='#a7b5c8';ctx.strokeStyle='#344256';
 for(let i=0;i<=4;i++){const y=top+(bottom-top)*i/4;ctx.beginPath();ctx.moveTo(left,y);ctx.lineTo(right,y);ctx.stroke();ctx.fillText(Math.round(max-(max-min)*i/4),0,y+4)}
 if(samples.length<2)return;const start=samples[0].time,end=samples.at(-1).time;
 for(const [i,mac] of macs.entries()){ctx.strokeStyle=colors[i%colors.length];ctx.lineWidth=1.5;ctx.beginPath();let drawing=false,prev=null;
 for(const s of samples){const v=s.stations[mac]?.[key];if(v==null||!Number.isFinite(v)){drawing=false;continue}const x=left+(s.time-start)/Math.max(1,end-start)*(right-left),y=bottom-(v-min)/(max-min)*(bottom-top);if(!drawing||s.time-prev>10)ctx.moveTo(x,y);else ctx.lineTo(x,y);drawing=true;prev=s.time}ctx.stroke()}
}
function telemetry(m){if(!m)return;const s=m.system;el('systemCards').replaceChildren();for(const [label,value] of [['CPU',s.cpu==null?'—':s.cpu+'%'],['RAM',s.ram?s.ram.used_mib+' / '+s.ram.total_mib+' MiB':'—'],['CPU temperature',s.temperature==null?'—':s.temperature+' °C'],['Uptime',s.uptime==null?'—':Math.floor(s.uptime/3600)+' h '+Math.floor(s.uptime%3600/60)+' m']]){const a=tag('article','');a.append(tag('small',label),tag('strong',value));el('systemCards').append(a)}
 const macs=[...new Set(m.samples.flatMap(x=>Object.keys(x.stations)))].slice(0,16);const queues=m.samples.flatMap(x=>Object.values(x.stations).map(n=>n.send_q||0));plot('rssiChart',m.samples,macs,'rssi',-100,-20);plot('queueChart',m.samples,macs,'send_q',0,Math.max(1024,...queues));el('chartLegend').replaceChildren();for(const [i,mac] of macs.entries()){const t=tag('span',mac+'  ');t.style.color=colors[i%colors.length];el('chartLegend').append(t)}
 el('historyRows').replaceChildren();for(const row of m.history){el('historyRows').append(tag('p',new Date(row.time*1000).toLocaleString()+' · '+row.kind+' · '+row.state+(row.test?' · '+row.test.cycles+' cycles'+(row.test.channel==null?' · all channels':' · channel '+row.test.channel):'')+(row.error?' · '+row.error:'')))}if(!m.history.length)el('historyRows').textContent='No recorded results yet';
}

async function netAction(kind){if(!token)return;if(!confirm("Apply network action: "+kind+"?"))return;try{const r=await fetch("/api/network/"+kind,{method:"POST",headers:{"Content-Type":"application/json","X-OWS-Token":token},body:JSON.stringify({mac:el("policyMac").value})});const d=await r.json();el("policyResult").textContent=r.ok?"Network action applied":d.error}catch(e){el("policyResult").textContent=String(e)}}
async function action(kind,channel=null){try{const r=await fetch("/api/test/"+kind,{method:"POST",headers:{"Content-Type":"application/json","X-OWS-Token":token},body:JSON.stringify({cycles:Number(el("cycles").value),channel})});const d=await r.json();el("actionResult").textContent=r.ok?"Command accepted":d.error}catch(e){el("actionResult").textContent=String(e)}}
let updateTarget=null;
async function updateAction(action){try{const r=await fetch('/api/update/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify(action==='apply'?{target:updateTarget}:{})});const d=await r.json();el('updateMessage').textContent=r.ok?'Accepted; follow status below':d.error;if(r.ok){el('updateCheck').disabled=true;el('updateApply').disabled=true}}catch(e){el('updateMessage').textContent=String(e)}}
el('updateCheck').onclick=()=>updateAction('check');
el('updateApply').onclick=()=>{if(updateTarget&&confirm('Install checked commit? Audio endpoints will reconnect and session calibration resets.'))updateAction('apply')};
function updateView(d){const u=d.updater||{},busy=u.running||d.test?.active||d.engine?.active||d.acoustic?.active||d.sync?.active;updateTarget=u.state==='available'&&!u.manual_required?u.target:null;el('updateState').textContent=(u.running?'Running · ':'')+(u.state||'idle')+' · installed '+(u.installed||'unknown').slice(0,12)+(u.target?' · target '+u.target.slice(0,12):'')+(u.manual_required?' · manual maintenance required':'');el('updateLog').textContent=[u.changes,u.tests,u.error].filter(Boolean).join('\n\n');el('updateCheck').disabled=!token||busy||!u.enabled;el('updateApply').disabled=!token||busy||!u.enabled||!updateTarget}
async function refresh(){try{const response=await fetch('/api/status',{cache:'no-store'});if(!response.ok)throw Error(response.status);const d=await response.json();
token=d.token||"";updateView(d);const j=d.test;const e=d.engine||{};currentEngine=e;if(e.available&&el("calEndpoint").options.length===0){for(const n of e.endpoints){const o=tag("option",n.name+" · "+(n.player||n.client_id));o.value=n.client_id;el("calEndpoint").append(o)}fillCalibration();el("calLead").value=e.buffer_lead_ms}el("calApply").disabled=!token||!e.available||e.active||j.active;el("leadApply").disabled=el("calApply").disabled;el('engineState').textContent=e.available?('Persistent engine · '+(e.active?'Playing':'Idle')+' · '+e.connected_count+' connected · '+(e.result?.state||'No completed test')):'Legacy test mode · '+(e.error||'Engine unavailable');el('speakerControls').replaceChildren();for(const [i,name] of ['FL','FR','C','LFE','SL','SR','HL','HR'].entries()){const b=tag('button',name);b.disabled=!token||!e.available||e.active||j.active||!e.endpoints.some(n=>n.connected&&n.channels.includes(i));b.onclick=()=>action('audio',i);const pos=[[1,1],[5,1],[3,1],[5,2],[1,5],[5,5],[2,3],[4,3]][i];b.style.gridColumn=pos[0];b.style.gridRow=pos[1];el('speakerControls').append(b)}const seat=tag('span','Listening position');seat.className='roomLabel';seat.style.gridColumn='2 / 5';seat.style.gridRow='5';el('speakerControls').append(seat);telemetry(d.monitor);acousticView(d.acoustic,j.active||e.active);syncView(d.sync,d.acoustic,e,j);el('fitAcousticStart').disabled=!token||!e.available||e.active||j.active||d.acoustic.active||d.sync.active||d.updater?.running;el('job').textContent=e.active?'Audio engine test running':j.kind?j.kind+' · '+(j.active?(j.stopping?'Stopping':'Running'):'Exit code '+j.exit_code):'No managed test';el('joblog').textContent=e.available&&(!j.active&&j.kind!=='devicefit')?(d.engine_log||''):d.test_log||'';el('audio').disabled=!token||j.active||(e.available?(e.active||!e.connected_count):d.listening!==false);el('fit').disabled=!token||j.active||e.active;el('stop').disabled=!token||(!j.active&&!e.active)||j.stopping;
el('status').textContent=(d.listening===null?'Audio listener unknown':d.listening?'Audio listener online':'Audio listener offline')+' · '+Object.keys(d.sockets).length+' TCP peers · '+d.time;
const p=d.network_policy||{};el('policyStatus').textContent=p.available?(p.active?'Packet filter active':'Packet filter inactive')+' · '+(p.discovery?'Discovery open':'Discovery closed')+' · Internet '+(p.internet?'on':'off'):(p.error||'Policy unavailable');el('policyMacs').textContent=(p.macs||[]).join(' · ');for(const b of el('policyControls').querySelectorAll('button'))b.disabled=!token||!p.available||!p.active||j.active||(e.available?e.active:d.listening!==false);
el('nodes').replaceChildren();for(const n of d.endpoints){const a=tag('article','');const live=e.endpoints?.find(x=>x.client_id===n.client_id);a.append(tag('strong',n.name+' · '+(live?.player||n.player||'Unknown')),tag('p',live?(live.connected?'Connected':'Offline')+' · '+live.connects+' connects / '+live.disconnects+' disconnects':'Historical diagnostics'),tag('p','Channels: '+n.channels.join(', ')+' | ID: '+(n.client_id||'name matching')),tag('p',e.available?'Last connected: '+(live?.last_connected?new Date(live.last_connected*1000).toLocaleTimeString():'—'):'Late chunks: '+n.late_chunks_in_tail+' · disconnects: '+n.disconnects_in_tail+' (log tail)'),tag('small',e.available?'Live connection state from engine; legacy log counters are historical':n.last_summary||'No audio summary in log tail'));el('nodes').append(a)}
const table=tag('table','');const header=tag('tr','');for(const h of ['IP / MAC','TCP','Send-Q (bytes)','RSSI','TX / RX','Retries / failed','Wi-Fi state','Policy'])header.append(tag('th',h));table.append(header);
const rows=[...d.stations];for(const ip of Object.keys(d.sockets))if(!rows.some(s=>s.ip===ip))rows.push({ip});for(const s of rows){const t=d.sockets[s.ip];const tr=tag('tr','');for(const v of [(s.ip||'Unknown IP')+' / '+(s.mac||'—'),t?'Connected':'—',t?t.send_q:'—',s.signal||'—',(s['tx bitrate']||'—')+' / '+(s['rx bitrate']||'—'),(s['tx retries']||'—')+' / '+(s['tx failed']||'—'),s.authorized==='yes'?'Authorized':s.associated==='yes'?'Associated':'Unknown / pending',p.active&&s.mac?((p.macs||[]).includes(s.mac)?'Approved MAC':'Restricted'):'—'])tr.append(tag('td',v));table.append(tr)}el('network').replaceChildren(table);el('events').textContent=d.events.join('\n')||'No matching events';el('errors').textContent=Object.entries(d.errors).filter(([k,v])=>v).map(([k,v])=>k+': '+v).join(' | ');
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
    from engine_client import engine_request, engine_status
    from control_center import Monitor
    from acoustic_lab import AcousticLab
    acoustic = AcousticLab(Path.home() / ".local/share/opensurround/acoustic")
    dlna_devices = {}
    dlna_lock = threading.Lock()
    level_pass = {}
    monitor = Monitor(Path.home() / ".local/share/opensurround/history.sqlite3")
    engine_socket = Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "opensurround" / "engine.sock"
    from synchronisation_lab import SyncLab
    sync = SyncLab(acoustic, engine_socket, acoustic.directory / "measurements")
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
    import dashboard_updater as updater
    update_root = Path(__file__).resolve().parents[1]
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(40)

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
                if not 0 < size <= (150000 if self.path == "/api/acoustic/import" else 1024):
                    raise ValueError("Invalid request length")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Invalid request")
                if self.path in ("/api/update/check","/api/update/apply"):
                    with controller.lock:
                        if not a.password_file or sync.active or acoustic.active or controller.status()["active"]:
                            raise RuntimeError("Updater requires password file and idle services")
                        engine = engine_request(engine_socket)
                        if engine.get("active"):
                            raise RuntimeError("Stop audio first")
                        action = self.path.rsplit("/",1)[1]
                        if action == "apply":
                            checked = updater.status()
                            if checked.get("state")!="available" or checked.get("target")!=data.get("target") or checked.get("manual_required"):
                                raise ValueError("Check for updates first")
                        result = updater.start(update_root,action,data.get("target"),a.host,a.port,a.password_file,engine_socket)
                    self.reply_json(result)
                    return
                if updater.active():
                    raise RuntimeError("Software update in progress")
                if self.path == "/api/endpoint/replace":
                    from endpoint_manager import replace_endpoint
                    with controller.lock:
                        if sync.active or acoustic.active or controller.status()["active"]:
                            raise RuntimeError("Stop all measurements first")
                        result = replace_endpoint(a.config,engine_socket,data.get("endpoint"),data.get("client_id"))
                        with a.config.open("rb") as f:
                            updated = tomllib.load(f)
                        config.clear()
                        config.update(updated)
                    self.reply_json(result)
                    return
                if self.path == "/api/sync/start":
                    with controller.lock:
                        if controller.status()["active"]:
                            raise RuntimeError("Stop diagnostics first")
                        level = data.get("level","legacy")
                        if level != "legacy" and data.get("volume_ack") is not True:
                            raise ValueError("Confirm safe listening volume first")
                        sync.start(data.get("cycles",3),data.get("mic_channel",0),level,data.get("purpose","timing"),data.get("fit_channel"),data.get("fit_phase","unlabelled"))
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/sync/balance":
                    with controller.lock:
                        if controller.status()["active"]:
                            raise RuntimeError("Stop diagnostics first")
                        result = sync.apply_balance(data.get("run_id",""))
                    self.reply_json(result)
                    return
                if self.path == "/api/sync/stop":
                    sync.stop()
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/optimize":
                    from acoustic_stereo import analyze_candidates
                    ids = data.get("ids")
                    if not isinstance(ids, list) or not 1 <= len(ids) <= 6:
                        raise ValueError("Select one to six measurements")
                    self.reply_json(analyze_candidates([acoustic.library.read(i) for i in ids], data.get("reference"), data.get("low"), data.get("high"), data.get("lift"), data.get("optimize") is True))
                    return
                if self.path == "/api/acoustic/rename":
                    self.reply_json(acoustic.library.rename(data.get("id"), data.get("label")))
                    return
                if self.path == "/api/acoustic/import":
                    self.reply_json(acoustic.import_profile(data.get("text"), data.get("orientation")))
                    return
                if self.path == "/api/acoustic/stop":
                    acoustic.stop_monitor()
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/monitor":
                    with controller.lock:
                        engine = engine_status(engine_socket)
                        if controller.status()["active"] or engine.get("active"):
                            raise RuntimeError("Stop audio before starting monitor")
                        acoustic.start_monitor()
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/discover":
                    from acoustic_dlna import discover, interfaces
                    import secrets
                    with dlna_lock:
                        if acoustic.active:
                            raise RuntimeError("Stop capture first")
                        if data.get("ip") not in {i["ip"] for i in interfaces()}:
                            raise ValueError("Select an active local network interface")
                        devices = discover(data["ip"])
                        dlna_devices.clear()
                        level_pass.clear()
                        for device in devices:
                            key = secrets.token_hex(12)
                            dlna_devices[key] = (data["ip"],device)
                        self.reply_json({"devices":[{"id":k,"name":v[1]["name"],"peer":v[1]["peer"]} for k,v in dlna_devices.items()]})
                    return
                if self.path == "/api/acoustic/cancel":
                    with controller.lock, dlna_lock:
                        level_pass.clear()
                        acoustic.stop_capture()
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/level":
                    from acoustic_playback import Playback
                    with controller.lock, dlna_lock:
                        if sync.active or acoustic.active or controller.status()["active"] or engine_status(engine_socket).get("active"):
                            raise RuntimeError("Stop other audio tests first")
                        key = data.get("renderer")
                        channel = data.get("channel")
                        kind = data.get("kind")
                        if key not in dlna_devices or type(channel) is not int or channel not in (0,1) or data.get("volume_ack") is not True:
                            raise ValueError("Select renderer, microphone channel and confirm safe volume")
                        ip, device = dlna_devices[key]
                        playback = Playback(ip,device,kind,level=True,peak_dbfs=data.get("peak_dbfs",-24))
                        level_pass.clear()
                        acoustic.start(20,playback=playback,level_channel=channel)
                        level_pass.update(key=key,channel=channel,kind=kind)
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/sweep":
                    with controller.lock:
                        engine = engine_status(engine_socket)
                        if sync.active or controller.status()["active"] or engine.get("active"):
                            raise RuntimeError("Stop surround playback and diagnostics first")
                        playback = None
                        key = data.get("renderer")
                        if key:
                            from acoustic_playback import Playback
                            with dlna_lock:
                                result = acoustic.result or {}
                                if result.get("state") == "failed":
                                    level_pass.clear()
                                identity = {"key":key,"channel":data.get("channel"),"kind":data.get("kind")}
                                if acoustic.active:
                                    raise RuntimeError("Capture already running")
                                if result.get("level",{}).get("state") in ("ready","acceptable") and all(level_pass.get(k)==v for k,v in identity.items()):
                                    level_pass["validated"] = result
                                verified = level_pass.get("validated", {})
                                if (key not in dlna_devices or not all(level_pass.get(k)==v for k,v in identity.items())
                                    or verified.get("level",{}).get("state") not in ("ready","acceptable")
                                    or time.time()-verified.get("finished",0)>300
                                    or (level_pass.get("used") and data.get("reuse_level") is not True)):
                                    raise ValueError("Complete an acceptable or green level check for this renderer and measurement first")
                                ip,device = dlna_devices[key]
                                peak = verified["level"]["signal"]["requested_peak_dbfs"]
                                # Sine sweep has higher RMS than pink noise at equal peak.
                                # Limit initial sweep to a conservative 6 dB below noise peak.
                                sweep_peak = max(-30, peak-6)
                                if sweep_peak not in (-30,-24,-21,-18,-15,-12):
                                    sweep_peak = -30
                                playback = Playback(ip,device,data.get("kind"),peak_dbfs=sweep_peak)
                        acoustic.start_sweep(data.get("kind"), data.get("channel"),
                                             data.get("orientation"), data.get("volume_ack"), data.get("label",""),playback)
                        if key and data.get("reuse_level") is True:
                            level_pass["used"] = True
                        else:
                            level_pass.clear()
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/acoustic/capture":
                    with controller.lock:
                        engine = engine_status(engine_socket)
                        if controller.status()["active"] or engine.get("active"):
                            raise RuntimeError("Stop audio before noise-floor capture")
                        acoustic.start(data.get("seconds",10))
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/calibration":
                    with controller.lock:
                        if sync.active or controller.status()["active"]:
                            raise RuntimeError("Stop diagnostic and synchronization tests first")
                        result = engine_request(engine_socket, "settings", values=data)
                    self.reply_json(result)
                    return
                if self.path.startswith("/api/network/"):
                    kind = self.path.removeprefix("/api/network/")
                    if kind not in POLICY_ACTIONS:
                        self.reply_json({"error": "Unknown network action"}, 404)
                        return
                    with controller.lock:
                        listener, err = run("ss", "-ltnH", f"( sport = :{config['server']['port']} )")
                        engine = engine_status(engine_socket)
                        if sync.active or controller.status()["active"] or err or (engine.get("active") if engine.get("available") else bool(listener.strip())):
                            raise RuntimeError("Stop audio and diagnostic tests before changing network policy")
                        self.reply_json(network_policy(kind, data.get("mac", "")))
                    return
                kind = self.path.removeprefix("/api/test/")
                if self.path not in ("/api/test/audio", "/api/test/devicefit", "/api/test/stop"):
                    self.reply_json({"error": "Unknown action"}, 404)
                    return
                with controller.lock:
                    engine = engine_status(engine_socket)
                    if sync.active:
                        if kind == "stop":
                            sync.stop()
                            self.reply_json({"accepted":True})
                            return
                        raise RuntimeError("Synchronization in progress")
                    if acoustic.active and kind != "stop":
                        raise RuntimeError("Acoustic capture in progress")
                    if kind == "audio" and engine.get("available"):
                        if controller.status()["active"]:
                            raise RuntimeError("Diagnostic test already running")
                        result = engine_request(engine_socket, "start", cycles=data.get("cycles", 2), channel=data.get("channel"))
                    elif kind == "stop" and engine.get("active"):
                        result = engine_request(engine_socket, "stop")
                    elif kind == "devicefit" and engine.get("active"):
                        raise RuntimeError("Stop audio first")
                    elif kind == "audio" and data.get("channel") is not None:
                        raise RuntimeError("Individual tests require persistent engine")
                    else:
                        result = controller.stop() if kind == "stop" else controller.start(kind, data.get("cycles", 2))
                self.reply_json(result)
            except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
                self.reply_json({"error": str(exc)}, 409)

        def do_GET(self):
            if not self.authorized():
                return
            if self.path == "/":
                body, mime = HTML.encode(), "text/html; charset=utf-8"
            elif self.path in ("/api/devicefit/acoustic","/api/devicefit/acoustic/export"):
                from devicefit_acoustic import profile, public_profile
                result = profile(sync.directory)
                if self.path.endswith("/export"):
                    result = public_profile(result)
                self.reply_json(result)
                return
            elif self.path.startswith("/api/sync/result/"):
                try:
                    self.reply_json(sync.read(self.path.rsplit("/",1)[1]))
                except (ValueError,OSError):
                    self.send_error(404)
                return
            elif self.path.startswith("/api/sync/export/"):
                try:
                    _,_,_,_,fmt,run_id = self.path.split("/")
                    if fmt == "json":
                        body, mime = json.dumps(sync.read(run_id),indent=2).encode(), "application/json"
                    elif fmt == "csv":
                        body, mime = sync.csv(run_id).encode(), "text/csv; charset=utf-8"
                    else:
                        raise ValueError("Invalid export")
                except (ValueError,OSError):
                    self.send_error(404)
                    return
            elif self.path in tuple("/api/acoustic/sweep/"+k+".wav" for k in ("left","right","sub","combined")):
                from acoustic_session import sweep_wav
                body, mime = sweep_wav(self.path.rsplit("/",1)[1][:-4]), "audio/wav"
            elif self.path == "/api/acoustic/library":
                self.reply_json(acoustic.library.list())
                return
            elif self.path.startswith("/api/acoustic/library/"):
                try:
                    parts = self.path.split("/")
                    if len(parts) == 5:
                        self.reply_json(acoustic.library.read(parts[4]))
                        return
                    if len(parts) != 6 or parts[5] != "text":
                        raise ValueError("Invalid export")
                    body, mime = acoustic.library.text_export(parts[4]).encode(), "text/plain; charset=utf-8"
                except (ValueError, OSError):
                    self.send_error(404)
                    return
            elif self.path == "/api/acoustic/meter":
                self.reply_json(acoustic.meter_status())
                return
            elif self.path == "/api/status":
                job = controller.status()
                active_log = Path(job["log"]) if job["kind"] == "audio" and job["log"] else a.log
                data = snapshot(config, active_log, a.interface)
                try:
                    policy = network_policy()
                except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as exc:
                    policy = {"available": False, "error": str(exc)}
                engine = engine_status(engine_socket)
                engine_log = ""
                if engine.get("available"):
                    engine_log, _ = run("journalctl", "--user", "-u", "opensurround-engine.service", "-n", "50", "--no-pager", "-o", "short-iso")
                data.update(test=job, test_log=controller.tail(), token=token if a.enable_tests else None, network_policy=policy, engine=engine, engine_log=engine_log)
                data["monitor"] = monitor.snapshot(data)
                data["acoustic"] = acoustic.status()
                from acoustic_dlna import interfaces
                try:
                    data["acoustic"]["interfaces"] = interfaces()
                except (OSError, ValueError, subprocess.SubprocessError):
                    data["acoustic"]["interfaces"] = []
                data["sync"] = sync.status()
                update_status = updater.status()
                try:
                    installed = updater.git(update_root,"rev-parse","HEAD",timeout=3)
                except Exception:
                    installed = "unknown"
                data["updater"] = {**update_status,"installed":installed,"running":updater.active(),"enabled":bool(a.enable_tests and a.password_file)}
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
            sync.stop()
            acoustic.stop_capture()
            acoustic.stop_monitor()
            controller.stop()

if __name__ == "__main__":
    main()
