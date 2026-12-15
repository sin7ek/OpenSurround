#!/usr/bin/env python3
"""Read-only local OpenSurround dashboard. No root or extra dependencies."""
import argparse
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
POLICY_ACTIONS = {"discover", "close", "approve", "revoke", "internet-on", "internet-off", "native-on", "native-off"}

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

HTML = r"""<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>OpenSurround · Dashboard</title><link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg%20xmlns%3D%22http%3A%2F%2Fwww.w3.org%2F2000%2Fsvg%22%20viewBox%3D%220%200%20108%20108%22%3E%3Crect%20width%3D%22108%22%20height%3D%22108%22%20rx%3D%2222%22%20fill%3D%22%23081c24%22%2F%3E%3Ccircle%20cx%3D%2254%22%20cy%3D%2254%22%20r%3D%2229%22%20fill%3D%22%23103b40%22%20stroke%3D%22%2320d9cc%22%20stroke-width%3D%223%22%2F%3E%3Cpath%20d%3D%22M54%2054L54%2025%22%20stroke%3D%22%2320d9cc%22%20stroke-width%3D%222.5%22%2F%3E%3Cpath%20d%3D%22M54%2054L79%2039%22%20stroke%3D%22%2320d9cc%22%20stroke-width%3D%222.5%22%2F%3E%3Cpath%20d%3D%22M54%2054L79%2069%22%20stroke%3D%22%2320d9cc%22%20stroke-width%3D%222.5%22%2F%3E%3Cpath%20d%3D%22M54%2054L54%2083%22%20stroke%3D%22%2320d9cc%22%20stroke-width%3D%222.5%22%2F%3E%3Cpath%20d%3D%22M54%2054L29%2069%22%20stroke%3D%22%2320d9cc%22%20stroke-width%3D%222.5%22%2F%3E%3Cpath%20d%3D%22M54%2054L29%2039%22%20stroke%3D%22%2320d9cc%22%20stroke-width%3D%222.5%22%2F%3E%3Crect%20x%3D%2247.5%22%20y%3D%2218.5%22%20width%3D%2213%22%20height%3D%2213%22%20rx%3D%223.5%22%20fill%3D%22%23081c24%22%20stroke%3D%22%23f4ffff%22%20stroke-width%3D%222.5%22%2F%3E%3Crect%20x%3D%2272.5%22%20y%3D%2232.5%22%20width%3D%2213%22%20height%3D%2213%22%20rx%3D%223.5%22%20fill%3D%22%23081c24%22%20stroke%3D%22%23f4ffff%22%20stroke-width%3D%222.5%22%2F%3E%3Crect%20x%3D%2272.5%22%20y%3D%2262.5%22%20width%3D%2213%22%20height%3D%2213%22%20rx%3D%223.5%22%20fill%3D%22%23081c24%22%20stroke%3D%22%23f4ffff%22%20stroke-width%3D%222.5%22%2F%3E%3Crect%20x%3D%2247.5%22%20y%3D%2276.5%22%20width%3D%2213%22%20height%3D%2213%22%20rx%3D%223.5%22%20fill%3D%22%23081c24%22%20stroke%3D%22%23f4ffff%22%20stroke-width%3D%222.5%22%2F%3E%3Crect%20x%3D%2222.5%22%20y%3D%2262.5%22%20width%3D%2213%22%20height%3D%2213%22%20rx%3D%223.5%22%20fill%3D%22%23081c24%22%20stroke%3D%22%23f4ffff%22%20stroke-width%3D%222.5%22%2F%3E%3Crect%20x%3D%2222.5%22%20y%3D%2232.5%22%20width%3D%2213%22%20height%3D%2213%22%20rx%3D%223.5%22%20fill%3D%22%23081c24%22%20stroke%3D%22%23f4ffff%22%20stroke-width%3D%222.5%22%2F%3E%3Ccircle%20cx%3D%2254%22%20cy%3D%2254%22%20r%3D%2212%22%20fill%3D%22%23081c24%22%20stroke%3D%22%23fff%22%20stroke-width%3D%223%22%2F%3E%3Ccircle%20cx%3D%2254%22%20cy%3D%2254%22%20r%3D%224%22%20fill%3D%22%23fff%22%2F%3E%3Cpath%20d%3D%22M45%2013Q54%205%2063%2013M45%2095Q54%20103%2063%2095M13%2045Q5%2054%2013%2063M95%2045Q103%2054%2095%2063%22%20fill%3D%22none%22%20stroke%3D%22%2320d9cc%22%20stroke-width%3D%223%22%20stroke-linecap%3D%22round%22%2F%3E%3C%2Fsvg%3E"><style>
.os-brand{display:flex;align-items:center;gap:14px;margin-bottom:12px}.os-brand svg{width:64px;height:64px;flex:none}.os-brand h1{margin:0;line-height:1.15}.os-brand p{margin:4px 0 0;font-size:13px}.os-brand .os-subtitle{color:#52d9c7;font-weight:600}@media(max-width:480px){.os-brand svg{width:48px;height:48px}.os-brand h1{font-size:24px}}
:root{color-scheme:dark;font:16px system-ui;background:#10151d;color:#e4e9f1}body{max-width:1100px;margin:32px auto;padding:0 20px}h1{font-size:30px;margin-bottom:4px}h2{font-size:19px;margin-top:30px}small,p{color:#a7b5c8}section{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:12px}article,pre{background:#1b2431;border:1px solid #344256;border-radius:12px;padding:16px;overflow-wrap:anywhere}pre{white-space:pre-wrap;font-size:12px;max-height:320px;overflow:auto}summary{cursor:pointer;padding:8px 0}button,input{font:inherit;padding:7px 10px;border:1px solid #536478;border-radius:6px;background:#26384a;color:#e4e9f1}button:not(:disabled){cursor:pointer}button:disabled{opacity:.45}input{width:64px}strong{color:#91d8bf}table{width:100%;border-collapse:collapse;font-size:14px}td,th{text-align:left;padding:10px;border-bottom:1px solid #344256}#network{overflow-x:auto}.error{color:#ffb48c}nav{display:flex;flex-wrap:wrap;gap:12px;padding:12px 0}nav a{color:#91d8bf;text-decoration:none}canvas{width:100%;height:160px}#speakerControls{position:relative;display:grid;grid-template-columns:repeat(5,1fr);grid-template-rows:repeat(5,48px);gap:8px;max-width:560px;margin:20px auto;background:#111923;padding:16px;border:1px solid #344256;border-radius:12px}#speakerControls button{width:100%;padding:4px}#speakerControls .roomLabel{text-align:center;align-self:center;color:#a7b5c8}#systemCards article{min-height:75px}#systemCards strong{display:block;font-size:26px}#syncRows{display:flex;flex-direction:column;gap:12px;min-width:0}#syncRows .syncTableWrap{width:100%;overflow-x:auto;min-width:0}#syncRows table{min-width:720px;overflow-wrap:normal}#syncRows th{white-space:normal;word-break:normal;font-size:12px;color:#a7b5c8}#syncRows td{white-space:nowrap;font-variant-numeric:tabular-nums}#syncRows td,#syncRows th{padding:9px 8px}#syncRows p{margin:0;padding:10px 12px;border-left:3px solid #bc9857;background:#202b39;border-radius:4px}#syncRows details{width:100%;min-width:0}#syncRows .syncMetrics{display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:10px}#syncRows .syncMetrics article{padding:12px}#syncRows .syncMetrics strong{display:block;font-size:22px}#syncRows .syncBar{height:9px;background:#344256;border-radius:4px;overflow:hidden}#syncRows .syncBar span{display:block;height:100%;background:#79bfa8}nav{position:sticky;top:0;background:#10151d;z-index:10;border-bottom:1px solid #344256}nav a{padding:8px 10px;border-radius:6px}nav a[aria-current="page"]{background:#26384a;color:#fff}[hidden]{display:none!important}
@font-face{font-family:"Manrope";src:local("Manrope"),url("/fonts/manrope.ttf") format("truetype");font-weight:100 900;font-display:swap}
@font-face{font-family:"Inter";src:local("Inter"),url("/fonts/inter.ttf") format("truetype");font-weight:100 900;font-display:swap}
@font-face{font-family:"IBM Plex Mono";src:local("IBM Plex Mono"),url("/fonts/ibm-plex-mono.ttf") format("truetype");font-weight:400;font-display:swap}
@font-face{font-family:"JetBrains Mono";src:local("JetBrains Mono"),url("/fonts/jetbrains-mono.ttf") format("truetype");font-weight:100 800;font-display:swap}
:root{--ui-font:Manrope,system-ui,sans-serif;--mono-font:"IBM Plex Mono",ui-monospace,monospace;--space:16px;background:#10151d}
body{font-family:var(--ui-font);line-height:1.55;max-width:1260px}
button,input,select{font-family:inherit}pre,code,#systemCards strong,.metricValue,td:nth-child(2){font-family:var(--mono-font);font-variant-numeric:tabular-nums}
article{padding:var(--space);margin-bottom:12px;background:#1b2431f5}article article{margin-bottom:0}h2{font-size:23px}h3{font-size:17px}
nav{background:#10151df5;gap:6px;backdrop-filter:blur(12px)}nav a{font-size:14px}nav a:hover{background:#26384a}
body[data-nav="left"],body[data-nav="right"]{max-width:1500px}
body[data-nav="left"]{padding-left:250px}body[data-nav="right"]{padding-right:250px}
body[data-nav="left"] nav,body[data-nav="right"] nav{position:fixed;top:24px;bottom:24px;width:210px;overflow:auto;display:flex;flex-direction:column;flex-wrap:nowrap;align-items:stretch;padding:12px;border:1px solid #344256;border-radius:12px}
body[data-nav="left"] nav{left:12px}body[data-nav="right"] nav{right:12px}
body[data-nav="bottom"]{padding-bottom:120px}body[data-nav="bottom"] nav{position:fixed;top:auto;bottom:0;left:0;right:0;max-height:35vh;overflow:auto;justify-content:center;padding:12px;border-top:1px solid #344256}
html[data-bg="gradient"]{background:radial-gradient(ellipse at 75% 0%,#20364a,#10151d 65%) fixed}
html[data-bg="grid"]{background:radial-gradient(circle,#49798a33 1px,transparent 1.5px) 0 0/24px 24px,linear-gradient(140deg,#172c36,#10151d 65%) fixed}
html[data-bg="blueprint"]{background:linear-gradient(#638caa12 1px,transparent 1px) 0 0/32px 32px,linear-gradient(90deg,#638caa12 1px,transparent 1px) 0 0/32px 32px,#101e2b}
html[data-bg="cinematic"]{background:radial-gradient(ellipse at 10% 70%,#1d3343,transparent 60%),radial-gradient(ellipse at 90% 15%,#283047,transparent 55%),#0b1017}
.choiceRow{display:flex;flex-wrap:wrap;gap:8px;margin:8px 0 20px}.choiceRow button[aria-pressed="true"]{border-color:#91d8bf;background:#24453f;color:#c5f8e8}.choiceRow button{min-width:80px}.bgPreview{display:block;width:110px;height:58px;border-radius:5px;margin-bottom:6px;border:1px solid #536478}.bgPreview.gradient{background:linear-gradient(140deg,#20364a,#10151d)}.bgPreview.grid{background:radial-gradient(circle,#49798a88 1px,transparent 1.5px) 0 0/12px 12px,#172c36}.bgPreview.blueprint{background:linear-gradient(#638caa55 1px,transparent 1px) 0 0/14px 14px,linear-gradient(90deg,#638caa55 1px,transparent 1px) 0 0/14px 14px,#101e2b}.bgPreview.cinematic{background:radial-gradient(ellipse at 10% 70%,#34536a,transparent 60%),radial-gradient(ellipse at 90% 15%,#454c71,transparent 55%),#0b1017}
#thermalCards .metricValue{display:block;font-size:26px;margin:6px 0}#thermalCards small{display:block}.hardwareTable{overflow-x:auto}.hardwareTable td:first-child{color:#c5d2df}.hardwareTable td:nth-child(2){white-space:nowrap}.hardwareTable td:last-child{color:#a7b5c8}.hardwareTable .warn{color:#ffb48c}.hardwareTable .good{color:#91d8bf}.storageSummary{margin-bottom:12px}.storageSummary strong{display:block;font-size:23px}
@media(max-width:850px){body[data-nav="left"],body[data-nav="right"]{padding-left:16px;padding-right:16px}body[data-nav="left"] nav,body[data-nav="right"] nav{position:sticky;top:0;bottom:auto;left:auto;right:auto;width:auto;max-height:30vh;flex-direction:row;flex-wrap:wrap}body[data-nav="bottom"]{padding-bottom:35vh}}

/* Keep sidebar and content separated even at full browser zoom. */
:root{--content-width:75%;--nav-width:236px;--layout-gap:28px}
*,*::before,*::after{box-sizing:border-box}
body{width:100%;margin:24px auto;padding:0 24px;min-width:0}
body[data-nav="left"]{padding-left:calc(var(--nav-width) + var(--layout-gap) + 12px)}
body[data-nav="right"]{padding-right:calc(var(--nav-width) + var(--layout-gap) + 12px)}
body[data-nav="left"] nav,body[data-nav="right"] nav{width:var(--nav-width)}
body > :not(nav):not(script):not(style){max-width:100%;min-width:0}
body > h1,body > h2,body > p,body > article,body > section,body > details,body > div,body > small{width:var(--content-width);max-width:100%;margin-left:auto;margin-right:auto}
section{grid-template-columns:repeat(auto-fit,minmax(min(230px,100%),1fr))}
article{min-width:0;overflow-wrap:anywhere}
@media(max-width:1100px){body > h1,body > h2,body > p,body > article,body > section,body > details,body > div,body > small{width:100%}}
@media(max-width:850px){body[data-nav="left"],body[data-nav="right"]{padding-left:16px;padding-right:16px}body[data-nav="left"] nav,body[data-nav="right"] nav{width:auto}}
#hardwareLegend{display:flex;flex-wrap:wrap;gap:8px 18px;align-items:center;margin-top:12px;justify-content:center;text-align:center;margin-left:7.111111%;margin-right:1.666667%}.historyLegendItem{display:inline-flex;align-items:center;gap:7px;font-size:13px}.historyLegendDot{width:10px;height:10px;border-radius:50%;flex:none}#hardwareLegend>p{flex-basis:100%;margin:0;text-align:center}</style>
<div class="os-brand"><span aria-hidden="true"><svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 108 108"><rect width="108" height="108" rx="22" fill="#081c24"/><circle cx="54" cy="54" r="29" fill="#103b40" stroke="#20d9cc" stroke-width="3"/><path d="M54 54L54 25" stroke="#20d9cc" stroke-width="2.5"/><path d="M54 54L79 39" stroke="#20d9cc" stroke-width="2.5"/><path d="M54 54L79 69" stroke="#20d9cc" stroke-width="2.5"/><path d="M54 54L54 83" stroke="#20d9cc" stroke-width="2.5"/><path d="M54 54L29 69" stroke="#20d9cc" stroke-width="2.5"/><path d="M54 54L29 39" stroke="#20d9cc" stroke-width="2.5"/><rect x="47.5" y="18.5" width="13" height="13" rx="3.5" fill="#081c24" stroke="#f4ffff" stroke-width="2.5"/><rect x="72.5" y="32.5" width="13" height="13" rx="3.5" fill="#081c24" stroke="#f4ffff" stroke-width="2.5"/><rect x="72.5" y="62.5" width="13" height="13" rx="3.5" fill="#081c24" stroke="#f4ffff" stroke-width="2.5"/><rect x="47.5" y="76.5" width="13" height="13" rx="3.5" fill="#081c24" stroke="#f4ffff" stroke-width="2.5"/><rect x="22.5" y="62.5" width="13" height="13" rx="3.5" fill="#081c24" stroke="#f4ffff" stroke-width="2.5"/><rect x="22.5" y="32.5" width="13" height="13" rx="3.5" fill="#081c24" stroke="#f4ffff" stroke-width="2.5"/><circle cx="54" cy="54" r="12" fill="#081c24" stroke="#fff" stroke-width="3"/><circle cx="54" cy="54" r="4" fill="#fff"/><path d="M45 13Q54 5 63 13M45 95Q54 103 63 95M13 45Q5 54 13 63M95 45Q103 54 95 63" fill="none" stroke="#20d9cc" stroke-width="3" stroke-linecap="round"/></svg></span><div><h1>OpenSurround</h1><p><span class="os-subtitle">Dashboard</span> · Wireless multichannel audio</p><p>Reference platform / live diagnostics</p></div></div><p id="status">Connecting…</p><p><label><input type="checkbox" id="quietBenchmark"> Benchmark mode (reduced dashboard polling)</label> <span id="pollingStatus"></span></p><nav><a href="#overview">Overview</a> <a href="#speakers">Audio & Speakers</a> <a href="#access">Network</a> <a href="#stress">Protocol & Stress Lab</a> <a href="#acoustic">Acoustic Lab</a> <a href="#sync">Synchronisation</a> <a href="#fitAcoustic">DeviceFit</a> <a href="#energy">Hardware Health</a> <a href="#history">History</a> <a href="#maintenance">Maintenance</a> <a href="#appearance">Appearance</a></nav><h2 id="appearance">Appearance</h2><article id="appearancePanel"><p>Preferences are saved in this browser. Changes apply immediately.</p><div id="appearanceOptions"></div><button id="appearanceReset">Reset appearance</button><p id="fontNotice"></p></article><h2 id="stress">Realtime Stress Lab</h2><article><p>Local PCM pipeline benchmark, no speakers or network playback. Stop all audio before starting.</p><p><label>Duration <select id="stressSeconds"><option value="1">1 second</option><option value="60" selected>1 minute</option><option value="300">5 minutes</option><option value="900">15 minutes</option><option value="3600">60 minutes</option></select></label> <label>Channels <select id="stressChannels"><option>2</option><option>6</option><option selected>8</option></select></label> <label>Buffer ms <select id="stressBuffer"><option>100</option><option>250</option><option selected>500</option><option>1000</option><option>2000</option></select></label> <label>Producer delay ms <select id="stressDelay"><option>0</option><option>20</option><option>50</option><option>100</option><option>200</option><option>400</option></select></label> <label>Delay every N chunks <input id="stressEvery" type="number" min="1" max="10000" value="100" style="width:80px"></label></p><details id="networkSim"><summary>Virtual network simulation (no real Sendspin traffic)</summary><p><label>Endpoints <input id="netEndpoints" type="number" min="1" max="8" value="4"></label> <label>Latency ms <input id="netLatency" type="number" min="0" max="1000" value="5"></label> <label>Jitter ms <input id="netJitter" type="number" min="0" max="1000" value="10"></label> <label>Playback lead ms <input id="netLead" type="number" min="20" max="2000" value="100"></label> <label>Clock drift ppm <input id="netDrift" type="number" min="0" max="1000" value="100"></label> <label>Ideal resync seconds (0 = off) <input id="netSync" type="number" min="0" max="60" value="5"></label> <label>Endpoint 1 outage ms <input id="netOutage" type="number" min="0" max="10000" value="0"></label> <label>Seed <input id="netSeed" type="number" min="0" max="2147483647" value="42"></label></p><button id="netStart" disabled>Run virtual network model</button><p>Uses the duration above in simulated time. Results are theoretical, not hardware qualification.</p></details><details id="protocolLab"><summary>Sendspin Protocol Lab — real authenticated SDK loopback</summary><p><label>Virtual stereo endpoints <select id="protocolEndpoints"><option>1</option><option>2</option><option>3</option><option selected>4</option></select></label> <label>Render mode <select id="protocolRender"><option value="live">Live</option><option value="prerender">Prerender</option><option value="buffered" selected>Buffered</option></select></label> <label>Source <select id="protocolSeconds"><option value="1.5">1.5 s original tone</option><option value="10" selected>10 s multichannel</option><option value="60">1 min</option><option value="300">5 min</option><option value="900">15 min</option><option value="3600">60 min</option></select></label> <label>Prerender PCM budget <select id="protocolBudget"><option value="256">256 MiB (default)</option><option value="768">768 MiB</option><option value="1024">1 GiB</option><option value="3072">3 GiB</option></select></label> <label><input id="protocolEnergy" type="checkbox" checked> Record energy</label></p><details id="protocolTuning"><summary>Pipeline tuning</summary><p><label>Producer buffer <select id="protocolProducerBuffer"><option value="100">100 ms</option><option value="200">200 ms</option><option value="500" selected>500 ms</option><option value="1000">1000 ms</option><option value="2000">2000 ms</option><option value="4000">4000 ms</option></select></label> <label>Producer prefill <select id="protocolPrefill"><option value="20">20 ms</option><option value="100">100 ms</option><option value="200">200 ms</option><option value="250" selected>250 ms</option><option value="500">500 ms</option><option value="1000">1000 ms</option><option value="2000">2000 ms</option><option value="4000">4000 ms</option></select></label> <label>Send-ahead <select id="protocolLead"><option value="20">20 ms (experimental)</option><option value="30">30 ms (experimental)</option><option value="40">40 ms (experimental)</option><option value="50">50 ms (experimental)</option><option value="75">75 ms (experimental)</option><option value="150">150 ms (experimental)</option><option value="300">300 ms (experimental)</option><option value="100">100 ms</option><option value="200">200 ms</option><option value="500">500 ms</option><option value="1000" selected>1000 ms</option><option value="1500">1500 ms</option><option value="2000">2000 ms</option><option value="3000">3000 ms</option></select></label> <label>Catch-up burst <select id="protocolBurst"><option value="1">1 chunk</option><option value="2">2 chunks</option><option value="4" selected>4 chunks</option><option value="8">8 chunks</option><option value="16">16 chunks</option></select></label> <label>Injected delay <select id="protocolInject"><option value="0">0 ms</option><option value="20">20 ms</option><option value="50">50 ms</option><option value="100">100 ms</option><option value="250">250 ms</option><option value="500">500 ms</option><option value="1000">1000 ms</option></select></label> <label>At chunk <input id="protocolInjectChunk" type="number" min="1" max="179999" value="3"></label> <label>Repetitions <select id="protocolRepeat"><option>1</option><option>2</option><option>3</option><option>4</option><option>5</option></select></label> <label><input type="checkbox" id="protocolSweep"> Automatic latency sweep (10 s, one pipeline, max 3 repetitions; experimental mode uses leads 20–300 ms and delays 0/20/50 ms)</label> <label><input type="checkbox" id="protocolLowLatency"> Experimental Low Latency Lab (Live multichannel only)</label> <label>Deadline reserve <select id="protocolReserve"><option>5</option><option>10</option><option>20</option><option selected>50</option></select> ms</label> <label>PCM chunk <select id="protocolChunk"><option>5</option><option>10</option><option>15</option><option selected>20</option><option>25</option><option>40</option></select> ms</label> <label><input type="checkbox" id="protocolWarmup"> PyAV import warm-up</label> <label><input type="checkbox" id="protocolCapture"> Realtime capture simulation</label> <button id="protocolTuningReset" type="button">Reset defaults</button></p><p id="protocolTuningInfo"></p><small>Producer buffer and prefill apply to Buffered. Send-ahead is the master timeline horizon for all pipelines. Catch-up burst is retained for legacy pacing but inactive in explicit timeline lab mode. Isolated benchmark only; production settings unchanged.</small></details><button id="protocolStart" disabled>Run protocol benchmark</button> <button id="protocolAll" disabled>Run all pipeline benchmarks</button><p>Original 1.5 s tone or deterministic multichannel PCM with exact expected SHA256 per stereo route. 20 ms chunks, configurable send-ahead, anchored pacing. All-mode comparisons skip Prerender if the selected PCM budget or available RAM is insufficient. Live and Buffered still run. Separate localhost server; no physical speaker output. Energy is approximate whole-processor consumption, including setup and drain.</p><div id="protocolCompare"></div></details><button id="stressStart" disabled>Start local benchmark</button> <button id="stressStop" disabled>Cancel</button><p id="stressMessage"></p><p id="stressLive"></p><progress id="stressFill" max="100" value="0" style="width:100%"></progress><pre id="stressResult"></pre><p><a id="stressDownload" hidden download>Download JSON result</a></p><button id="stressHistory">Refresh benchmark history</button><div id="stressRuns"></div></article><h2 id="maintenance">Maintenance Center</h2><article><p>Optional web terminal · separate HTTPS client certificate required. Never bypass certificate warnings.</p><p id="terminalState">Checking…</p><button id="terminalStart" disabled>Start terminal</button> <button id="terminalStop" disabled>Stop terminal</button> <a id="terminalLink" target="_blank" rel="noopener noreferrer" hidden>Open secure terminal</a><p id="terminalMessage"></p><details><summary>Manual maintenance / first installation</summary><p>Stop audio first. Run these commands over SSH as the normal OpenSurround user.</p><pre id="maintenanceCommands">cd ~/opensurround-dev
git status --short
git pull --ff-only origin feature/reference-platform-512
.venv/bin/python -m pytest -q
bash tools/install_terminal_service.sh MANAGEMENT_IP
systemctl --user restart opensurround-dashboard.service</pre><p>Only pull a reviewed branch; install the terminal only if wanted. Import the generated CA and client identity securely on your browser device. Certificate files remain private. Terminal expires after 30 minutes or disconnect.</p></details></article><h2 id="energy">System &amp; Hardware Health</h2><article><h3>Thermal sensors</h3><section id="thermalCards"></section><p id="diskSpace"></p></article><article><h3>Storage health</h3><div id="storageCards"></div><small>SMART life indicators are vendor-specific; historical error counters are not proof of current data loss.</small></article><article><p id="energyLive">Waiting for optional monitor</p><p><label>History <select id="energyHours"><option value="1">1 hour</option><option value="24">24 hours</option><option value="168">7 days</option></select></label> <button id="energyRefresh">Refresh history</button></p><canvas id="energyChart" width="800" height="220" style="width:100%;height:auto"></canvas><small id="energyLegend">RAPL processor domains, not wall power. Core is included in package; do not sum them.</small></article><article><h3>Service resources</h3><div id="serviceResources"></div><small>cgroup v2 accounting; CPU 100% = one logical core. Protocol Lab runs inside the dashboard service, so its resources are included there.</small></article><article><h3>Disk I/O</h3><div id="diskResources"></div><small>Average completed-request latency over the sample interval, not instantaneous latency.</small><p id="idleBaseline"></p></article><article><h3>Hardware alert settings</h3><div id="alertSettings"></div><div id="hardwareAlerts"></div><small>Browser-local thresholds; warnings are evaluated while the dashboard is open. Not a shutdown or protection mechanism.</small></article><article><h3>Hardware history</h3><label>Metric <select id="hardwareMetric"><option value="thermal">Temperature</option><option value="cpu">CPU usage</option><option value="memory">Memory</option><option value="frequency">CPU frequency</option><option value="throttle">Throttle counters</option><option value="storage">SSD temperature</option><option value="space">Free disk space</option><option value="servicecpu">Service CPU</option><option value="serviceram">Service memory</option><option value="diskrate">Disk throughput</option><option value="disklatency">Disk latency</option></select></label> <label>History <select id="hardwareHours"><option value="1">1 hour</option><option value="24">24 hours</option><option value="168">7 days</option><option value="720">30 days</option></select></label> <label>Scale <select id="hardwareScale"><option value="auto" selected>Auto</option><option value="linear">Linear (zero)</option><option value="log">Logarithmic</option></select></label> <button id="hardwareRefresh">Refresh</button><canvas id="hardwareChart" width="900" height="300" style="width:100%;height:auto"></canvas><div id="hardwareLegend"></div><h3>SMART trend warnings</h3><div id="smartWarnings"></div><small>15-second hardware samples, SMART every five minutes. Missing sensors are not zero. Shaded regions mark saved benchmark windows.</small></article><h2 id="updates">Software updates</h2><article><p><label>Update channel <select id="updateChannel"><option value="development">Development</option><option value="main">Main</option></select></label> <button id="updateChannelSave">Save channel</button></p><p id="updateSource"></p><small>Main is the integrated experimental branch, not a certified stable release. Channel changes do not downgrade installed software; updates require the selected branch to contain the installed commit.</small><p id="updateState">Checking local status…</p><button id="updateCheck">Check for updates</button> <button id="updateApply" disabled>Install checked update</button><p id="updateMessage"></p><details><summary>Changes and diagnostic output</summary><pre id="updateLog"></pre></details><small>Updates run only while idle. Candidate tests and service health checks run before acceptance. Dependency or installer changes require manual maintenance. Session gain and delay settings reset after restart.</small></article><h2 id="overview">System overview</h2><section id="systemCards"></section><article><h3>Hardware alerts</h3><div id="overviewAlerts"></div></article><h2 id="hostPower">Host power</h2><article><h3>Host power</h3><p>Restart or shut down the OpenSurround server (not the Android endpoints).</p><button id="hostReboot" disabled>Reboot server</button> <button id="hostShutdown" disabled>Shut down server</button><p id="hostPowerState"></p><small>Requires restricted host permissions. Shutdown requires physical power-on or separately configured Wake-on-LAN.</small></article><h2 id="speakers">Audio engine</h2><article><p id="engineState">Checking engine…</p><p id="speakerControls"></p><small>Individual speaker tests use the configured channel map. Start with low amplifier volume.</small></article><h2>Calibration</h2><article><p>Session settings (reset after engine restart). Gain and delay apply per endpoint pair.</p><label>Endpoint <select id="calEndpoint"></select></label> <label>Gain dB <input id="calGain" type="number" min="-30" max="0" step="0.5"></label> <label>Delay ms <input id="calDelay" type="number" min="0" max="200" step="0.1"></label> <button id="calApply" onclick="calibrate(false)">Apply</button><p><label>Preroll ms <input id="calLead" type="number" min="100" max="3000" step="100"></label> <button id="leadApply" onclick="calibrate(true)">Apply preroll</button></p><small>Preroll is not measured end-to-end latency. Lower values are experimental.</small><p id="calResult"></p></article><h2>Tests</h2><article><p id="job">No managed test</p><label>Audio cycles <input id="cycles" type="number" min="1" max="20" value="2"></label> <button id="audio" onclick="action('audio')">Start 5.1.2 test</button> <button id="fit" onclick="action('devicefit')">DeviceFit (60 s)</button> <button id="stop" onclick="action('stop')">Stop test</button><p id="actionResult"></p><details><summary>Live test log</summary><pre id="joblog"></pre></details></article><h2>Configured endpoints</h2><section id="nodes"></section><article><h3>Endpoint Manager</h3><p>Replace an existing endpoint with an approved device. Keep channel routing; reset gain and delay.</p><label>Endpoint name <input id="replaceName" style="width:160px" placeholder="center-sub"></label> <label>New client ID <input id="replaceId" style="width:220px"></label> <button id="replaceEndpoint">Replace endpoint</button><p id="replaceResult"></p><small>Approve the new MAC first. Find its client ID in the engine journal after its rejected connection attempt.</small></article><h2 id="access">Network access</h2><article><p id="policyStatus">Loading…</p><p id="policyMacs"></p><div id="policyControls"><button onclick="netAction('discover')">Discovery (120 s)</button> <button onclick="netAction('close')">Close discovery</button> <button onclick="netAction('internet-on')">Internet on</button> <button onclick="netAction('internet-off')">Internet off</button> <button onclick="netAction('native-on')">Native RTP on</button> <button onclick="netAction('native-off')">Native RTP off</button><p><label>MAC <input id="policyMac" style="width:190px" placeholder="aa:bb:cc:dd:ee:ff"></label> <button onclick="netAction('approve')">Approve</button> <button onclick="netAction('revoke')">Revoke</button></p></div><p id="policyResult"></p><small>Packet filtering, not Wi-Fi association control. Discovery allows DHCP only for unknown MACs; audio still requires a registered MAC and configured client ID. Internet is optional public IPv4 forwarding.</small></article><article><h3>Native Transport Lab</h3><p>Start the master, then open Native Lab on the Android node and connect to 10.77.0.1:5005. Keep sound off for the baseline.</p><label>Node AP IPv4 <input id="nativePeer" style="width:160px" placeholder="10.77.0.x"></label> <label>Duration <select id="nativeSeconds"><option>60</option><option>10</option><option>300</option></select></label> <label>Profile <select id="nativeProfile"><option value="5000,40">5 ms / 40 ms</option><option value="2500,20">2.5 ms / 20 ms</option><option value="1000,10">1 ms / 10 ms</option></select></label><p><button id="nativeStart" onclick="nativeAction('start')">Start native test</button> <button id="nativeStop" onclick="nativeAction('stop')">Stop</button> <button onclick="nativeExport()">Download server report</button></p><p id="nativeResult"></p><p id="nativeBlockers"></p><div id="nativeDiagnostics"></div><details><summary>Raw diagnostic log</summary><pre id="nativeLog"></pre></details><small>Server result is not proof of receiver or DAC timing. Export receiver JSON separately.</small></article><article><h3>Node Management</h3><p>Download a signed release from GitHub, then select nodes for managed OTA. Nodes must have opted in to local managed updates and be disconnected from audio.</p><label>Channel <select id="nodeChannel"><option value="development">Development</option><option value="beta">Beta</option><option value="stable">Stable</option></select></label> <button onclick="nodeAction('fetch')">Check &amp; download APK</button><p id="nodeUpdateState"></p><div id="nodeTargets"></div><p><button onclick="nodeSelectAll()">Select all</button> <button onclick="nodeAction('distribute')">Install on selected nodes</button> <button onclick="nodeAction('stop')">Stop distribution</button></p><p id="nodeUpdateAction"></p><pre id="nodeProgress"></pre><small>APK transfer is not installation confirmation. Nodes verify the installed signing identity and version before installing.</small></article><h2 id="diagnostics">Live TCP & Wi-Fi</h2><section><article><strong>RSSI (dBm)</strong><canvas id="rssiChart"></canvas></article><article><strong>TCP Send-Q (bytes)</strong><canvas id="queueChart"></canvas></article></section><p id="chartLegend"></p><small>Recent samples while the dashboard is open. Gaps mean no observation, not zero.</small><div id="network"></div><p>Wi-Fi counters are cumulative; rates are last observed link rates. Endpoint logs are historical, not proof of audible output.</p><h2 id="acoustic">Acoustic Lab</h2><article><p id="micDevice">Checking USB microphone…</p><p><label>Orientation <select id="micAngle"><option value="90">90°</option><option value="0">0°</option></select></label> <input type="file" id="micFile" accept=".txt" style="width:auto;max-width:100%"> <button id="micImport" onclick="micImport()">Import calibration</button></p><p id="micProfiles"></p><canvas id="micCurve"></canvas><p><label>Capture seconds <input id="micSeconds" type="number" min="1" max="30" value="10"></label> <button id="micStart" onclick="micStart()">Capture / noise floor</button></p><p><button id="micMonitor" onclick="micPost('monitor',{})">Start live monitor</button> <button id="micStop" onclick="micPost('stop',{})">Stop monitor</button> <label>Meter range <select id="micRange"><option value="-100,-30">Quiet · −100 to −30 dBFS</option><option value="-80,0">Normal · −80 to 0 dBFS</option><option value="-120,-50">Very quiet · −120 to −50 dBFS</option></select></label></p><section id="micMeters"></section><small>Live monitor stops automatically after five minutes. Range changes display only.</small><p id="micResult"></p><p id="micAction"></p><small>Native USB capture, two hardware channels displayed separately. Levels are dBFS, not SPL. Capture is explicit and bounded; no recorded audio is stored. Calibration curves are stored locally, not yet applied to levels.</small></article><h2 id="sync">Synchronisation Lab</h2><article><p>Experimental relative acoustic timing. All seven non-LFE speakers must be audible. Start with low amplifier volume. Keep the microphone stationary and the room quiet.</p><p><label>Cycles <input id="syncCycles" type="number" min="2" max="20" value="5"></label> <label>Microphone channel <select id="syncMic"><option value="0">1</option><option value="1">2</option></select></label> <label>Probe level <select id="syncLevel"><option value="legacy">Original −23.5 dBFS</option><option value="medium">Medium −18 dBFS</option><option value="high">High −12 dBFS</option><option value="maximum">Maximum −6 dBFS</option></select></label> <label><input id="syncVolumeAck" type="checkbox"> Safe listening volume checked</label> <button id="syncStart">Start timing measurement</button> <button id="syncLevelCheck">Check levels (75 s)</button> <button id="syncStop">Cancel measurement</button></p><p id="syncState"></p><p id="syncAction"></p><p id="syncInfo"></p><section id="syncRows"></section><p id="balanceInfo"></p><button id="balanceApply" disabled>Apply suggested level balance</button><small>Matches the quietest endpoint using digital attenuation only. Session settings; repeat level check after applying. LFE excluded.</small><p><label>Saved measurement <select id="syncHistory"></select></label> <button id="syncLoad">View</button> <a id="syncJSON">JSON</a> · <a id="syncCSV">CSV</a></p><small>Relative to FL per cycle, after removing nominal slot offsets. Strongest correlation peak, not necessarily direct arrival. Includes speaker distance and processing. No absolute latency or automatic correction.</small></article><h2 id="fitAcoustic">DeviceFit Acoustic</h2><article><p>Test the physical outputs of one registered stereo endpoint. Other endpoints may remain disconnected. Start with low volume.</p><label>Endpoint <select id="fitEndpoint"></select></label> <label>Pattern <select id="fitPattern"><option value="left">Left only</option><option value="right">Right only</option><option value="alternating">Alternating L/R</option><option value="simultaneous">Simultaneous L/R</option><option value="continuous">Continuous L/R</option></select></label><p><label><input id="fitBroadband" type="checkbox"> LFE subwoofer disconnected; full-range output safe (required for LFE output tests)</label></p><p><label>Probe level <select id="fitLevel"><option value="legacy">Original −23.5 dBFS</option><option value="medium" selected>Medium −18 dBFS</option><option value="high">High −12 dBFS</option><option value="maximum">Maximum −6 dBFS</option></select></label> <label><input id="fitVolumeAck" type="checkbox"> Safe listening volume checked</label></p> <p><label>PCM generation <select id="fitRender"><option value="prerender">Pre-rendered (recommended)</option><option value="live">Live generation (control)</option><option value="buffered">Buffered producer (experimental)</option></select></label> <label>Pacing <select id="fitPacing"><option value="legacy">Original adaptive (control)</option><option value="anchored">Fixed timeline (experimental)</option></select></label></p><label>Cycles <input id="fitCycles" type="number" min="5" max="20" value="20"></label> <label>Session <select id="fitPhase"><option value="unlabelled">Normal</option><option value="before_reboot">Before reboot</option><option value="after_reboot">After reboot</option></select></label> <button id="fitAcousticStart">Start endpoint test</button><p id="fitAcousticState"></p><button id="fitRefresh">Refresh qualification</button> <a href="/api/devicefit/acoustic/export" download="devicefit-acoustic.json">Export anonymized profile</a><p><small>Reboot labels are manually assigned. The isolated test measures elapsed timing against the microphone clock, not absolute latency. Results appear in Synchronisation Lab.</small></p><div id="fitProfiles"></div></article><h2 id="history">Test history</h2><article id="historyRows"></article><h2>Recent events</h2><details><summary>Show recent events</summary><pre id="events"></pre></details><p id="errors" class="error"></p>
<script>
const el=id=>document.getElementById(id);
function tag(t,s){const e=document.createElement(t);e.textContent=s;return e}
let token="";
async function micPost(path,data){try{const r=await fetch('/api/acoustic/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify(data)});const d=await r.json();el('micAction').textContent=r.ok?'Accepted':d.error}catch(e){el('micAction').textContent=String(e)}}
async function micImport(){const file=el('micFile').files[0];if(!file||file.size>65536){el('micAction').textContent='Select a calibration text file up to 64 KiB';return}await micPost('import',{orientation:Number(el('micAngle').value),text:await file.text()})}
function micStart(){micPost('capture',{seconds:Number(el('micSeconds').value)})}
function acousticView(a,busy){if(!a)return;el('micDevice').textContent=a.devices.length?a.devices.map(d=>d.model+' · '+d.device+' · '+d.format+' · '+d.rate+' Hz · '+d.channels+' channels').join(' | '):'No supported USB microphone detected';el('micStart').disabled=!token||busy||a.active||a.devices.length!==1;el('micMonitor').disabled=!token||busy||a.active||a.devices.length!==1;el('micStop').disabled=!token||a.mode!=='monitor';el('micImport').disabled=!token||a.active;el('micProfiles').textContent=a.profiles.map(p=>p.orientation+'° · serial '+p.serial+' · Sens Factor '+p.sensitivity_factor_db+' dB · '+p.points.length+' points').join(' | ')||'No imported calibration';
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
async function fastMeter(){try{if(token&&!document.hidden&&!el('quietBenchmark').checked&&['#acoustic','#sync','#fitAcoustic'].includes(location.hash)){const r=await fetch('/api/acoustic/meter',{cache:'no-store'});if(!r.ok)throw Error('Meter HTTP '+r.status);const a=await r.json();renderMic(a);}}catch(e){el('micAction').textContent=String(e)}finally{setTimeout(fastMeter,250)}}fastMeter();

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
el('fitRender').onchange=()=>{const buffered=el('fitRender').value==='buffered';if(buffered)el('fitPacing').value='anchored';el('fitPacing').disabled=buffered};
el('fitAcousticStart').onclick=async()=>{const level=el('fitLevel').value;if(!el('fitVolumeAck').checked){el('fitAcousticState').textContent='Confirm safe volume first';return}try{const r=await fetch('/api/sync/start',{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify({purpose:'stereo_fit',cycles:Number(el('fitCycles').value),mic_channel:Number(el('syncMic').value),level,volume_ack:true,fit_endpoint:el('fitEndpoint').value,fit_mode:el('fitPattern').value,broadband_ack:el('fitBroadband').checked,fit_phase:el('fitPhase').value,render_mode:el('fitRender').value,pacing:el('fitRender').value==='buffered'?'anchored':el('fitPacing').value})});const d=await r.json();el('fitAcousticState').textContent=r.ok?'Accepted; follow Synchronisation Lab status':d.error;if(r.ok){syncSelected=null;el('fitBroadband').checked=false;el('fitVolumeAck').checked=false}}catch(e){el('fitAcousticState').textContent=String(e)}};
function fitOptions(e){const select=el('fitEndpoint'),previous=select.value;const rows=(e.endpoints||[]).filter(n=>n.connected&&n.channels.length===2);const signature=JSON.stringify(rows.map(n=>[n.client_id,n.player,n.channels]));if(select.dataset.signature!==signature){select.replaceChildren();for(const n of rows){const o=tag('option',(n.player||n.name)+' · '+n.channels.map(c=>['FL','FR','C','LFE','SL','SR','HL','HR'][c]).join(' / '));o.value=n.client_id;select.append(o)}if(rows.some(n=>n.client_id===previous))select.value=previous;select.dataset.signature=signature;el('fitBroadband').checked=false;el('fitVolumeAck').checked=false}}
function renderFitProfiles(data){const root=el('fitProfiles');root.replaceChildren();if(!data.devices.length)root.append(tag('p','No acoustic timing runs yet'));for(const d of data.devices){const article=tag('article','');article.append(tag('h3',d.player),tag('p',d.runs.length+' measurement runs'));const score=tag('section','');for(const [k,v] of Object.entries(d.scorecard||{})){const item=tag('article','');item.append(tag('small',k.replaceAll('_',' ')),tag('strong',Array.isArray(v)?v.join(', ')||'none':v));score.append(item)}article.append(score);const history=tag('details','');history.append(tag('summary','Measurement history · '+d.runs.length+' runs'));const table=tag('table',''),head=tag('tr','');for(const h of ['Date / phase','Mode','Channel','Detection','Good','SD ms','Drift ms/min','Range ms','Assessment'])head.append(tag('th',h));table.append(head);for(const run of d.runs){for(const m of run.channels){const tr=tag('tr','');for(const v of [new Date(run.started*1000).toLocaleString()+' / '+run.phase,run.purpose+(run.fit_mode&&run.fit_mode!=='single'?' / '+run.fit_mode:''),m.channel,m.valid+'/'+m.expected,m.good+'/'+m.expected,m.jitter_ms??'—',m.drift_ms_per_min??'—',m.range_ms??'—',m.qualification])tr.append(tag('td',typeof v==='number'?v.toFixed(2):v));table.append(tr)}}const wrap=tag('div','');wrap.style.overflowX='auto';wrap.append(table);history.append(wrap);article.append(history);for(const row of d.repeatability)article.append(tag('p',row.channel+' · '+row.level+' · '+row.runs+' runs · relative offset spread '+row.spread_ms+' ms'));for(const row of d.reboot_comparison||[]){const details=tag('details','');details.append(tag('summary',row.channel+' · '+row.level+' · reboot: '+row.before+' → '+row.after));for(const [name,m] of Object.entries(row.metrics))details.append(tag('p',name+': '+(m.before??'—')+' → '+(m.after??'—')+' (change '+(m.change??'—')+')'));article.append(details)}const latest=d.runs[0];if(latest?.stereo_delta)article.append(tag('p','Stereo R−L: '+(latest.stereo_delta.median_ms??'—')+' ms · '+latest.stereo_delta.valid+'/'+latest.stereo_delta.expected+' pairs · '+(latest.stereo_delta.quality_pass?'quality passed':'review quality')));if(latest){const chart=tag('canvas','');chart.style.height='240px';article.append(tag('p','Latest run · '+latest.purpose),chart);root.append(article);drawTiming(chart,latest.channels.flatMap(m=>m.series.map(p=>({channel:m.channel,cycle:p.cycle,relative_ms:p.ms}))))}else root.append(article)}}
function drawTiming(canvas,rows){
const w=Math.max(300,canvas.clientWidth),h=240,dpr=window.devicePixelRatio||1;canvas.width=w*dpr;canvas.height=h*dpr;const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);
const points=rows.filter(r=>Number.isFinite(r.relative_ms));if(!points.length)return;
const lo=Math.min(0,...points.map(r=>r.relative_ms)),hi=Math.max(1,...points.map(r=>r.relative_ms)),maxCycle=Math.max(2,...rows.map(r=>r.cycle));
const x=c=>48+(c-1)/(maxCycle-1)*(w-64),y=v=>18+(hi-v)/(hi-lo)*(h-65);
ctx.font='11px system-ui';ctx.fillStyle='#a7b5c8';ctx.strokeStyle='#344256';for(let i=0;i<=4;i++){const v=lo+(hi-lo)*i/4;ctx.beginPath();ctx.moveTo(48,y(v));ctx.lineTo(w-16,y(v));ctx.stroke();ctx.fillText(v.toFixed(1),2,y(v)+4)}
const names=['FL','FR','C','LFE','SL','SR','HL','HR'].filter(n=>rows.some(r=>r.channel===n)),colors=['#80c9ab','#d6e5ad','#ed907d','#75a9ef','#a1b9ef','#edcc79','#d7a3ef','#f0b0c0'];names.forEach((name,i)=>{ctx.strokeStyle=ctx.fillStyle=colors[i];ctx.beginPath();let last=null;for(const row of rows.filter(r=>r.channel===name)){if(!Number.isFinite(row.relative_ms)){last=null;continue}if(last===null)ctx.moveTo(x(row.cycle),y(row.relative_ms));else ctx.lineTo(x(row.cycle),y(row.relative_ms));last=row.cycle}ctx.stroke();ctx.fillText(name,48+i*(w-64)/Math.max(1,names.length),h-8)});ctx.fillStyle='#a7b5c8';ctx.fillText('Cycle 1',48,h-28);ctx.fillText(String(maxCycle),w-32,h-28);ctx.fillText('ms',2,10)
}
function renderSyncResult(r){balanceId=null;el('balanceInfo').textContent='';el('balanceApply').disabled=true;el('syncRows').replaceChildren();el('syncInfo').textContent=r?new Date(r.started*1000).toLocaleString()+' · '+r.state+' · '+(r.error||('Preroll '+r.engine_before?.buffer_lead_ms+' ms · background '+(r.background_dbfs??'—')+' dBFS')):'No measurement yet';if(!r)return;
const metrics=tag('div','');metrics.className='syncMetrics';const rows=r.summary||[];if(rows.length){for(const [label,value] of [['Detected',rows.reduce((a,x)=>a+x.valid,0)+' / '+rows.reduce((a,x)=>a+x.expected,0)],['Probe level',r.probe_level||'original'],['Background',(r.background_dbfs??'—')+' dBFS'],['Quality',r.quality_pass===undefined?'Not evaluated':r.quality_pass?'Passed':'Review required']]){const card=tag('article','');card.append(tag('small',label),tag('strong',value));metrics.append(card)}el('syncRows').append(metrics)}const table=tag('table',''),head=tag('tr','');for(const h of ['Channel','Detected','Relative median (ms)','Jitter SD (ms)','Range (ms)','Drift (ms/min)','Est. SNR (dB)','Good quality','Probe RMS (dBFS)'])head.append(tag('th',h));table.append(head);
for(const row of r.summary||[]){const tr=tag('tr','');for(const v of [row.channel,row.valid+'/'+row.expected,row.median_ms??'—',row.jitter_ms??'—',row.range_ms??'—',row.drift_ms_per_min??'—',row.estimated_snr_db??'—',row.good===undefined?'—':row.good+'/'+row.expected,row.probe_rms_dbfs??'—'])tr.append(tag('td',typeof v==='number'?v.toFixed(2):v));table.append(tr)}const wrap=tag('div','');wrap.className='syncTableWrap';wrap.append(table);el('syncRows').append(wrap);if(r.quality_pass!==undefined)el('syncRows').append(tag('p',r.quality_pass?'All probes passed experimental quality thresholds':'Low-confidence or missing probes: do not apply calibration'));if(r.balance){el('balanceInfo').textContent=r.balance.eligible?'Target '+r.balance.target_dbfs+' dBFS · '+r.balance.endpoints.map(x=>x.player+': '+x.level_dbfs+' dBFS → gain '+x.gain_db+' dB').join(' | '):'Balance unavailable: '+r.balance.reason;if(r.balance.eligible&&r.state==='completed'&&Date.now()/1000-r.finished<600)balanceId=r.id}if(r.warning)el('syncRows').append(tag('p',r.warning));renderServerTiming(r);if(r.purpose!=='level'&&r.observations?.some(x=>x.relative_ms!==null)){const chart=tag('canvas','');chart.style.height='240px';el('syncRows').append(chart);drawTiming(chart,r.observations)}if(r.pairwise){const details=tag('details','');details.append(tag('summary','All pairwise timing comparisons'));const pairs=tag('table',''),head=tag('tr','');for(const h of ['Reference','Channel','Detected','Median (ms)','SD (ms)'])head.append(tag('th',h));pairs.append(head);for(const row of r.pairwise){const tr=tag('tr','');for(const v of [row.reference,row.channel,row.valid,row.median_ms??'—',row.sd_ms??'—'])tr.append(tag('td',v));pairs.append(tr)}const pairWrap=tag('div','');pairWrap.className='syncTableWrap';pairWrap.append(pairs);details.append(pairWrap);el('syncRows').append(details)}}
function renderServerTiming(r){const root=el('syncRows'),t=r.server_timing;if(!t){if(r.server_timing_error)root.append(tag('p','Server timing: '+r.server_timing_error));return}const panel=tag('article','');panel.append(tag('h3','Server Timing Monitor'),tag('p',t.render_mode+' · '+t.pacing+' pacing'));const metrics=tag('div','');metrics.className='syncMetrics';for(const [name,value] of [['Pre-render time',t.render?.duration_ms??'—'],['Chunks',t.summary.chunks],['Maximum commit duration (ms)',t.summary.max_commit_ms],['Maximum commit gap (ms)',t.summary.max_commit_gap_ms],['Final pacing slip (ms)',t.summary.final_pacing_slip_ms],['Maximum pacing slip (ms)',t.summary.max_pacing_slip_ms]]){const box=tag('article','');box.append(tag('small',name),tag('strong',value));metrics.append(box)}panel.append(metrics);if(t.buffer)panel.append(tag('p','PCM buffer: '+JSON.stringify(t.buffer)),tag('p','Timestamp guard: '+JSON.stringify(t.timestamp_guard)),tag('p','Scheduler: '+JSON.stringify(t.scheduler)));const points=r.server_acoustic?.points||[];if(points.length){const chart=tag('canvas','');chart.style.height='260px';panel.append(tag('p','Acoustic delay vs server pacing slip (same PCM position, relative to first post-preroll probe)'),chart);root.append(panel);const w=Math.max(300,chart.clientWidth),h=260,scale=window.devicePixelRatio||1;chart.width=w*scale;chart.height=h*scale;const c=chart.getContext('2d');c.scale(scale,scale);const names=[...new Set(points.map(p=>p.channel))];const series=[{name:'Server slip',color:'#e9b55f',rows:points.filter(p=>p.channel===names[0]).map(p=>[p.pcm_ms,p.server_slip_ms])},...names.map((name,i)=>({name:'Acoustic '+name,color:['#68c8b0','#78a9ed'][i%2],rows:points.filter(p=>p.channel===name).map(p=>[p.pcm_ms,p.acoustic_since_anchor_ms])}))];const vals=series.flatMap(s=>s.rows.map(p=>p[1])).filter(Number.isFinite),min=Math.min(0,...vals),max=Math.max(1,...vals),end=Math.max(1,...points.map(p=>p.pcm_ms));const x=v=>50+v/end*(w-65),y=v=>h-40-(v-min)/(max-min)*(h-70);c.font='11px sans-serif';c.fillStyle=getComputedStyle(panel).color;c.strokeStyle='#888';for(let i=0;i<5;i++){const v=min+(max-min)*i/4;c.fillText(v.toFixed(1),2,y(v));c.beginPath();c.moveTo(50,y(v));c.lineTo(w-15,y(v));c.stroke()}for(const s of series){c.strokeStyle=s.color;c.lineWidth=2;c.beginPath();let started=false;for(const [a,b] of s.rows){if(!Number.isFinite(b)){started=false;continue}if(started)c.lineTo(x(a),y(b));else c.moveTo(x(a),y(b));started=true}c.stroke()}c.fillStyle=getComputedStyle(panel).color;c.fillText('PCM elapsed seconds · y: ms',50,h-10);panel.append(tag('p',series.map(s=>s.name).join(' / ')));}else root.append(panel);const cpu=tag('table',''),head=tag('tr','');for(const h of ['Elapsed s','Engine CPU % of one core','System CPU %'])head.append(tag('th',h));cpu.append(head);for(const row of t.cpu||[]){const tr=tag('tr','');for(const v of [(row.elapsed_ms/1000).toFixed(1),row.process_pct_one_core??'—',row.system_pct??'—'])tr.append(tag('td',v));cpu.append(tr)}const details=tag('details','');details.append(tag('summary','CPU samples'),cpu);panel.append(details,tag('small',t.limitations),tag('p','Full per-chunk trace included in saved JSON.'))}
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
function telemetry(m,central){if(!m)return;const s={...(m?.system||{})};if(central?.available){s.cpu=central.cpu_percent==null?null:Number(central.cpu_percent.toFixed(1));s.ram={used_mib:Math.round(central.memory_used/1048576),total_mib:Math.round(central.memory_total/1048576)};s.temperature=central.temperature_c;s.uptime=central.uptime_s;}el('systemCards').replaceChildren();for(const [label,value] of [['CPU',s.cpu==null?'—':s.cpu+'%'],['RAM',s.ram?s.ram.used_mib+' / '+s.ram.total_mib+' MiB':'—'],['CPU temperature',s.temperature==null?'—':s.temperature+' °C'],['Uptime',s.uptime==null?'—':Math.floor(s.uptime/3600)+' h '+Math.floor(s.uptime%3600/60)+' m']]){const a=tag('article','');a.append(tag('small',label),tag('strong',value));el('systemCards').append(a)}
 const macs=[...new Set(m.samples.flatMap(x=>Object.keys(x.stations)))].slice(0,16);const queues=m.samples.flatMap(x=>Object.values(x.stations).map(n=>n.send_q||0));plot('rssiChart',m.samples,macs,'rssi',-100,-20);plot('queueChart',m.samples,macs,'send_q',0,Math.max(1024,...queues));el('chartLegend').replaceChildren();for(const [i,mac] of macs.entries()){const t=tag('span',mac+'  ');t.style.color=colors[i%colors.length];el('chartLegend').append(t)}
 el('historyRows').replaceChildren();for(const row of m.history){el('historyRows').append(tag('p',new Date(row.time*1000).toLocaleString()+' · '+row.kind+' · '+row.state+(row.test?' · '+row.test.cycles+' cycles'+(row.test.channel==null?' · all channels':' · channel '+row.test.channel):'')+(row.error?' · '+row.error:'')))}if(!m.history.length)el('historyRows').textContent='No recorded results yet';
}

let nativeReport=null;
const nodeSelected=new Set();
function nodeSelectAll(){for(const b of el('nodeTargets').querySelectorAll('input')){b.checked=true;nodeSelected.add(b.value)}}
function nodeUpdateView(d){const u=d.node_updates||{};el('nodeUpdateState').textContent=(u.phase||'idle')+' · '+(u.manifest?.version||'')+' '+(u.error||'')+(u.serving?' · distributing':'');const root=el('nodeTargets');root.replaceChildren();for(const n of d.stations||[]){if(!n.ip||!(d.network_policy?.macs||[]).includes(n.mac))continue;const l=document.createElement('label'),b=document.createElement('input');b.type='checkbox';b.value=n.ip;b.checked=nodeSelected.has(n.ip);b.onchange=()=>b.checked?nodeSelected.add(n.ip):nodeSelected.delete(n.ip);l.append(b,document.createTextNode(n.ip+' · '+n.mac+(u.reports?.[n.ip]?' · '+u.reports[n.ip].version+' · '+u.reports[n.ip].status:' · version unknown')));root.append(l,document.createElement('br'))}el('nodeProgress').textContent=JSON.stringify({transfer:u.requests||{},node_reports:u.reports||{}},null,2)}
async function nodeAction(kind){try{if(kind==='distribute'&&!confirm('Offer the staged APK to selected idle managed nodes?'))return;const targets=Array.from(el('nodeTargets').querySelectorAll('input:checked')).map(b=>b.value);const r=await fetch('/api/node-updates/'+kind,{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify({channel:el('nodeChannel').value,targets})});const d=await r.json();el('nodeUpdateAction').textContent=r.ok?'Accepted':d.error}catch(e){el('nodeUpdateAction').textContent=String(e)}}

async function nativeAction(kind){try{const [packet_us,lead_ms]=el('nativeProfile').value.split(',').map(Number);const r=await fetch('/api/native/'+kind,{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify({peer:el('nativePeer').value.trim(),seconds:Number(el('nativeSeconds').value),packet_us,lead_ms})});const d=await r.json();el('nativeResult').textContent=r.ok?'Accepted; follow status below':d.error;}catch(e){el('nativeResult').textContent=String(e)}}
function nativeExport(){if(!nativeReport)return;const u=URL.createObjectURL(new Blob([JSON.stringify(nativeReport,null,2)],{type:'application/json'}));const a=document.createElement('a');a.href=u;a.download='opensurround-native-server.json';a.click();URL.revokeObjectURL(u)}
async function netAction(kind){if(!token)return;if(!confirm("Apply network action: "+kind+"?"))return;try{const r=await fetch("/api/network/"+kind,{method:"POST",headers:{"Content-Type":"application/json","X-OWS-Token":token},body:JSON.stringify({mac:el("policyMac").value})});const d=await r.json();el("policyResult").textContent=r.ok?"Network action applied":d.error}catch(e){el("policyResult").textContent=String(e)}}
async function action(kind,channel=null){try{const r=await fetch("/api/test/"+kind,{method:"POST",headers:{"Content-Type":"application/json","X-OWS-Token":token},body:JSON.stringify({cycles:Number(el("cycles").value),channel})});const d=await r.json();el("actionResult").textContent=r.ok?"Command accepted":d.error}catch(e){el("actionResult").textContent=String(e)}}
let updateTarget=null;
async function updateAction(action){try{const r=await fetch('/api/update/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify(action==='apply'?{target:updateTarget}:action==='channel'?{channel:el('updateChannel').value}:{})});const d=await r.json();el('updateMessage').textContent=r.ok?'Accepted; follow status below':d.error;if(r.ok){el('updateCheck').disabled=true;el('updateApply').disabled=true}}catch(e){el('updateMessage').textContent=String(e)}}
el('updateCheck').onclick=()=>updateAction('check');
el('updateChannelSave').onclick=()=>updateAction('channel');
let shownUpdateChannel=null;
el('updateApply').onclick=()=>{if(updateTarget&&confirm('Install checked commit? Audio endpoints will reconnect and session calibration resets.'))updateAction('apply')};
function updateView(d){const u=d.updater||{},busy=u.running||d.test?.active||d.engine?.active||d.acoustic?.active||d.sync?.active;if(shownUpdateChannel!==u.selected_channel){shownUpdateChannel=u.selected_channel;el('updateChannel').value=u.selected_channel||'development'}el('updateSource').textContent='Selected source: '+(u.source_branch||'unknown');el('updateChannelSave').disabled=!token||busy||!u.enabled;el('updateChannel').disabled=!token||busy||!u.enabled;updateTarget=u.state==='available'&&!u.manual_required&&u.channel===u.selected_channel?u.target:null;el('updateState').textContent=(u.running?'Running · ':'')+(u.state||'idle')+' · installed '+(u.installed||'unknown').slice(0,12)+(u.target?' · target '+u.target.slice(0,12):'')+(u.manual_required?' · manual maintenance required':'');el('updateLog').textContent=[u.changes,u.tests,u.error].filter(Boolean).join('\n\n');el('updateCheck').disabled=!token||busy||!u.enabled;el('updateApply').disabled=!token||busy||!u.enabled||!updateTarget}
let powerPending=false;
async function hostPower(action){if(powerPending||!window.confirm(action==="reboot"?"Restart the OpenSurround server?":"Shut down the OpenSurround server? You may need to switch it on physically."))return;powerPending=true;el("hostReboot").disabled=el("hostShutdown").disabled=true;try{const r=await fetch("/api/host/power",{method:"POST",headers:{"Content-Type":"application/json","X-OWS-Token":token},body:JSON.stringify({action,confirmation:action})});const d=await r.json();if(!r.ok){powerPending=false;throw Error(d.error||r.status)}el("hostPowerState").textContent="Request accepted: "+action+". Connection will close."}catch(e){el("hostPowerState").textContent="Power request status: "+String(e)+" — refresh to verify.";}}
el("hostReboot").onclick=()=>hostPower("reboot");el("hostShutdown").onclick=()=>hostPower("shutdown");
function thermalLabel(t){const d=t.driver||'',l=t.label||'';if(d==='coretemp')return 'CPU '+l;if(d==='k10temp'||d==='zenpower')return 'CPU '+l;if(d==='acpitz')return 'ACPI thermal zone';if(d.startsWith('iwlwifi'))return 'Wi-Fi radio temperature';if(d==='drivetemp'||d==='nvme')return 'Storage '+l;return d+' · '+l;}
let historySensorLabels=new Map();
function hardwareView(d){const v=d.system_energy||{},root=el('thermalCards');for(const t of v.thermal_sensors||[]){historySensorLabels.set('thermal:'+(t.sensor_id||t.driver+':'+t.label),thermalLabel(t))}root.replaceChildren();if(v.temperature_c!=null){const a=tag('article','');const n=tag('strong',v.temperature_c+' °C');n.className='metricValue';a.append(tag('small','CPU temperature'),n,tag('small','Package or hottest CPU sensor'));root.append(a)}for(const t of v.thermal_sensors||[]){const a=tag('article',''),n=tag('strong',t.temperature_c+' °C');n.className='metricValue';a.append(tag('small',thermalLabel(t)),n,tag('small',t.driver+' · '+t.label));root.append(a)}if(!root.children.length)root.textContent='Thermal sensor inventory unavailable';el('diskSpace').textContent=v.disk_total?'Root filesystem free: '+(v.disk_free/1073741824).toFixed(1)+' / '+(v.disk_total/1073741824).toFixed(1)+' GiB':'';const storage=d.storage_health||{},out=el('storageCards');out.replaceChildren();if(!storage.available){out.textContent=storage.reason||'SMART unavailable';return}const fmt=x=>typeof x==='number'?x.toLocaleString():x??'—';const names={Reported_Uncorrect:['Reported uncorrectable errors','Historical vendor-specific counter'],Unexpect_Power_Loss_Ct:['Unexpected power losses','Monitor increases'],Retired_Block_Count:['Retired blocks','Monitor increases'],Reallocated_Event_Count:['Reallocation events','Monitor increases'],Reallocated_Sector_Ct:['Reallocated sectors','Monitor increases'],Current_Pending_Sector:['Pending sectors','Investigate nonzero counts'],Offline_Uncorrectable:['Offline uncorrectable','Investigate nonzero counts'],Lifetime_Writes_GiB:['Lifetime writes','GiB'],Lifetime_Reads_GiB:['Lifetime reads','GiB'],media_errors:['Media errors','Monitor increases'],unsafe_shutdowns:['Unsafe shutdowns','Monitor increases']};for(const disk of storage.devices||[]){const a=tag('article','');a.append(tag('h3',(disk.model||disk.device)+' · '+disk.device));if(!disk.available){a.append(tag('p','SMART data unavailable'));out.append(a);continue}const summary=tag('section','');summary.className='storageSummary';for(const [k,val] of [['SMART status',disk.passed===true?'PASSED':disk.passed===false?'FAILED':'Unknown'],['Temperature',disk.temperature_c==null?'—':disk.temperature_c+' °C'],['Life indicator',disk.life_indicator==null?'—':disk.life_indicator+'%'],['Power-on hours',fmt(disk.power_on_hours)]]){const card=tag('article',''),strong=tag('strong',val);if(k==='SMART status'&&disk.passed===false)strong.style.color='#ffb48c';card.append(tag('small',k),strong);summary.append(card)}a.append(summary);const wrap=tag('div','');wrap.className='hardwareTable';const table=tag('table',''),head=tag('tr','');for(const h of ['Attribute','Value','Meaning'])head.append(tag('th',h));table.append(head);const values=[['Capacity',disk.capacity_bytes==null?'—':(disk.capacity_bytes/1e9).toFixed(1)+' GB','Physical capacity'],['Power cycles',fmt(disk.power_cycles),'Lifetime count'],...Object.entries(disk.counters||{}).map(([k,val])=>[names[k]?.[0]||k,fmt(val),names[k]?.[1]||'Vendor-specific value',typeof val==='number'&&val>0&&['Reported_Uncorrect','Unexpect_Power_Loss_Ct','Retired_Block_Count','Reallocated_Event_Count','Reallocated_Sector_Ct','Current_Pending_Sector','Offline_Uncorrectable','media_errors','unsafe_shutdowns'].includes(k)])];for(const [k,val,meaning,warn] of values){const row=tag('tr',''),cell=tag('td',String(val));if(warn)cell.className='warn';row.append(tag('td',k),cell,tag('td',meaning));table.append(row)}wrap.append(table);a.append(wrap,tag('small','Last sampled: '+new Date(disk.timestamp*1000).toLocaleString()));out.append(a)}if(!out.children.length)out.textContent='No supported disks discovered';}
function energyView(d){hardwareView(d);resourceView(d);const v=d.system_energy||{};el('energyLive').textContent=!v.available?(v.reason||'Monitor unavailable'):[`CPU ${v.cpu_percent?.toFixed(1)??'—'}% · RAM ${(v.memory_used/1073741824).toFixed(2)} / ${(v.memory_total/1073741824).toFixed(2)} GiB · ${v.temperature_c??'—'} °C · uptime ${(v.uptime_s/3600).toFixed(1)} h`,...Object.values(v.zones||{}).map(z=>z.name+': '+z.watts.toFixed(3)+' W · '+z.total_kwh.toFixed(6)+' kWh recorded')].join(' | ');}
async function energyHistory(){try{const hours=Number(el('energyHours').value),r=await fetch('/api/energy/history/'+hours,{cache:'no-store'});if(!r.ok)throw Error(r.status);const d=await r.json(),c=el('energyChart'),g=c.getContext('2d');g.clearRect(0,0,c.width,c.height);const rows=d.rows||[],vals=rows.flatMap(row=>row.slice(1)).filter(x=>typeof x==='number');if(!vals.length){g.fillStyle='#a7b5c8';g.fillText('No RAPL history available yet',20,30);return}const max=Math.max(0.1,...vals)*1.1,end=Date.now()/1000,start=end-hours*3600;g.fillStyle='#a7b5c8';g.fillText(max.toFixed(2)+' W',4,15);g.fillText('0 W',4,205);for(const [idx,color] of [[1,'#60a5fa'],[2,'#34d399']]){g.strokeStyle=color;g.lineWidth=2;g.beginPath();let prev=null;for(const row of rows){const val=row[idx];if(val===null){prev=null;continue}const x=40+Math.max(0,Math.min(1,(row[0]-start)/(end-start)))*750,y=200-val/max*180;if(prev===null||row[0]-prev>({1:15,24:300,168:1800}[hours])*2)g.moveTo(x,y);else g.lineTo(x,y);prev=row[0]}g.stroke()}el('energyLegend').textContent='Blue: package · Green: core · RAPL processor power, not wall power.';}catch(e){el('energyLegend').textContent='History unavailable: '+e.message}}
el('energyRefresh').onclick=energyHistory;el('energyHours').onchange=energyHistory;if(location.hash==='#energy')energyHistory();setInterval(()=>{if(!document.hidden&&location.hash==='#energy'&&!el('quietBenchmark').checked)energyHistory()},60000);window.addEventListener('hashchange',()=>{if(location.hash==='#energy'&&!el('quietBenchmark').checked)energyHistory()});
async function terminalAction(action){try{const r=await fetch('/api/terminal/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:'{}'});const d=await r.json();if(!r.ok)throw Error(d.error||r.status);el('terminalMessage').textContent='Terminal '+action+' requested';await refresh()}catch(e){el('terminalMessage').textContent=e.message}}
el('terminalStart').onclick=()=>{if(confirm('Start a certificate-protected maintenance shell for up to 30 minutes?'))terminalAction('start')};
el('terminalStop').onclick=()=>terminalAction('stop');
function terminalView(d){const t=d.terminal||{},e=d.engine||{};el('terminalState').textContent=t.installed?(t.active?'Active · secure client certificate required':'Installed · stopped'):'Not installed';el('terminalStart').disabled=!token||!t.installed||t.active||!e.available||e.active||d.test?.active||d.sync?.active||d.acoustic?.active||d.updater?.running;el('terminalStop').disabled=!token||!t.active;el('terminalLink').hidden=!t.active;if(t.active)el('terminalLink').href='https://'+location.hostname+':7681/';}
let stressCapacity=500;
async function stressAction(action,mode='local'){try{const payload=action==='start'&&mode.startsWith('protocol')?{mode:'protocol',endpoints:Number(el('protocolEndpoints').value),render_mode:mode==='protocol-all'?'all':el('protocolRender').value,record_energy:el('protocolEnergy').checked,prerender_budget_mib:Number(el('protocolBudget').value),producer_buffer_ms:Number(el('protocolProducerBuffer').value),producer_prefill_ms:Number(el('protocolPrefill').value),send_ahead_ms:Number(el('protocolLead').value),catchup_burst:Number(el('protocolBurst').value),injected_delay_ms:Number(el('protocolInject').value),injected_delay_chunk:Number(el('protocolInjectChunk').value),repetitions:Number(el('protocolRepeat').value),sweep:el('protocolSweep').checked,experimental_low_latency:el('protocolLowLatency').checked,minimum_lead_ms:Number(el('protocolReserve').value),pcm_chunk_ms:Number(el('protocolChunk').value),sdk_warmup:el('protocolWarmup').checked,realtime_capture:el('protocolCapture').checked,seconds:Number(el('protocolSeconds').value),pattern:el('protocolSeconds').value==='1.5'?'tone':'multichannel'}:action==='start'&&mode==='network'?{mode:'network',seconds:Number(el('stressSeconds').value),endpoints:Number(el('netEndpoints').value),latency_ms:Number(el('netLatency').value),jitter_ms:Number(el('netJitter').value),lead_ms:Number(el('netLead').value),drift_ppm:Number(el('netDrift').value),sync_seconds:Number(el('netSync').value),outage_ms:Number(el('netOutage').value),seed:Number(el('netSeed').value)}:action==='start'?{seconds:Number(el('stressSeconds').value),channels:Number(el('stressChannels').value),buffer_ms:Number(el('stressBuffer').value),delay_ms:Number(el('stressDelay').value),delay_every:Number(el('stressEvery').value)}:{};if(action==='start'&&mode==='local')stressCapacity=payload.buffer_ms;const r=await fetch('/api/stress/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-OWS-Token':token},body:JSON.stringify(payload)});const d=await r.json();if(!r.ok)throw Error(d.error||r.status);el('stressMessage').textContent=action+' requested';await refresh()}catch(e){el('stressMessage').textContent=e.message}}
function protocolTuningInfo(){const capacity=Number(el('protocolProducerBuffer').value),prefill=el('protocolPrefill');for(const opt of prefill.options)opt.disabled=Number(opt.value)>capacity;if(Number(prefill.value)>capacity){const allowed=[...prefill.options].filter(o=>!o.disabled);prefill.value=allowed[allowed.length-1].value}el('protocolTuningInfo').textContent='Buffer: '+(capacity/20)+' chunks · '+(capacity*768/1024).toFixed(1)+' KiB PCM · effective prefill '+(Math.ceil(Number(prefill.value)/20)*20)+' ms · send-ahead '+el('protocolLead').value+' ms'}
for(const id of ['protocolProducerBuffer','protocolPrefill','protocolLead','protocolBurst'])el(id).onchange=protocolTuningInfo;
el('protocolTuningReset').onclick=()=>{for(const [id,value] of Object.entries({protocolProducerBuffer:500,protocolPrefill:250,protocolLead:1000,protocolBurst:4,protocolInject:0,protocolInjectChunk:3,protocolRepeat:1,protocolReserve:50,protocolChunk:20}))el(id).value=value;for(const id of ['protocolSweep','protocolLowLatency','protocolWarmup','protocolCapture'])el(id).checked=false;protocolTuningInfo()};protocolTuningInfo();
el('protocolStart').onclick=()=>stressAction('start','protocol');el('protocolAll').onclick=()=>stressAction('start','protocol-all');el('netStart').onclick=()=>stressAction('start','network');el('stressStart').onclick=()=>stressAction('start');el('stressStop').onclick=()=>stressAction('stop');
async function stressHistory(){try{const r=await fetch('/api/stress/history',{cache:'no-store'});if(!r.ok)throw Error(r.status);const rows=await r.json(),wrap=el('stressRuns');wrap.replaceChildren();for(const row of rows){const p=document.createElement('p'),a=document.createElement('a');a.href='/api/stress/result/'+row.id;a.download=row.id+'.json';a.textContent='JSON';p.textContent=new Date(row.finished*1000).toLocaleString()+' · '+row.state+' · '+(row.mode==='protocol'?'Protocol · '+(row.config?.endpoints??'—')+' endpoints · '+(row.config?.render_mode??'—'):row.mode==='network'?(row.config?.endpoints??'—')+' virtual endpoints · max skew '+(row.max_skew_ms?.toFixed(3)??'—')+' ms':(row.config?.channels??'—')+' ch · '+(row.config?.buffer_ms??'—')+' ms buffer · max slip '+(row.max_slip_ms?.toFixed(2)??'—')+' ms')+' · ';p.append(a);wrap.append(p)}}catch(e){el('stressMessage').textContent=e.message}}
el('stressHistory').onclick=stressHistory;
function protocolDiagnostics(result,wrap){
 const root=tag('div','');root.className='protocolDiagnostics';
 const number=v=>Number.isFinite(v)?v.toFixed(3):'—';
 function table(headers,rows){const t=tag('table',''),head=tag('tr','');for(const h of headers)head.append(tag('th',h));t.append(head);for(const row of rows){const tr=tag('tr','');for(const cell of row)tr.append(tag('td',String(cell)));t.append(tr)}const scroll=tag('div','');scroll.style.overflowX='auto';scroll.append(t);return scroll}
 for(const run of result.runs||[]){
  const details=tag('details','');details.append(tag('summary',run.render_mode+' · run '+(run.repetition||1)+' — timing & timestamp diagnostics'));
  const tuning=run.pipeline_tuning;if(tuning)details.append(tag('p','Send-ahead '+tuning.send_ahead_ms+' ms'+(run.render_mode==='buffered'?' · producer buffer '+tuning.producer_buffer_ms+' ms · effective prefill '+run.effective_prefill_ms+' ms · catch-up burst '+tuning.catchup_burst:'') ));
  const metrics=run.server_timing?.summary?.metrics||{};
  if(Object.keys(metrics).length){details.append(table(['Metric (ms)','Samples','Mean','P50','P95','P99','P99.9','Max'],Object.entries(metrics).map(([k,v])=>[k.replaceAll('_',' '),v.count,number(v.mean),number(v.p50),number(v.p95),number(v.p99),number(v.p99_9),number(v.max)])))}
  const stages={...(run.server_timing?.stage_metrics||{})};
  const buffer=run.server_timing?.buffer||{};
  if(buffer.generation_ms)stages.producer_generation_ms=buffer.generation_ms;
  if(buffer.enqueue_wait_ms)stages.producer_enqueue_wait_ms=buffer.enqueue_wait_ms;
  if(Object.keys(stages).length){
   details.append(tag('h4','Pipeline stage instrumentation'),table(['Stage (ms)','Samples','Mean','P50','P95','P99','P99.9','Max'],Object.entries(stages).map(([k,v])=>[k.replace(/_ms$/,'').replaceAll('_',' '),v.count,number(v.mean),number(v.p50),number(v.p95),number(v.p99),number(v.p99_9),number(v.max)])));
   details.append(tag('small','Stage times are not additive: producer and consumer may overlap. Buffer residence and requested sleep are intentional delays; SDK commit is not wire transmission.'));
   const peaks=Object.entries(run.server_timing?.stage_spikes||{}).flatMap(([k,events])=>events.slice(0,3).map(e=>[k.replaceAll('_',' '),e.chunk,number(e.source_ms/1000),number(e.ms)]));
   if(peaks.length)details.append(tag('h4','Largest stage delays (top 3 per stage)'),table(['Stage','Chunk','Source s','Duration ms'],peaks));
  }
  const spikes=run.server_timing?.summary?.top_pacing_spikes||[];
  if(spikes.length){details.append(tag('h4','Largest pacing spikes'),table(['Chunk','Source s','Slip ms','Commit ms'],spikes.map(r=>[r[0],number(r[1]/1000),number(r[7]),number(r[5]-r[4])])));}
  const master=run.server_timing?.master_timeline;
  if(master){
   details.append(tag('h4','OpenSurround Master Timeline'));
   details.append(table(['Metric','Value'],[['Mode',master.mode],['Target lead (ms)',number(master.target_lead_us/1000)],['Minimum reserve (ms)',number(master.minimum_lead_us/1000)],['Minimum before commit (ms)',number(master.min_before_us==null?null:master.min_before_us/1000)],['Minimum after commit (ms)',number(master.min_after_us==null?null:master.min_after_us/1000)],['Accepted commits',master.commits],['Accepted PCM frames',master.frames]]));
   const lead=master.lead_metrics_ms||{};
   if(Object.keys(lead).length)details.append(table(['Lead (ms)','Samples','Mean','P1','P5','P50','P95','P99','Minimum'],Object.entries(lead).map(([k,v])=>[k,v.count,number(v.mean),number(v.p1),number(v.p5),number(v.p50),number(v.p95),number(v.p99),number(master['min_'+k+'_us']/1000)])));
   if(master.injected_delay)details.append(tag('p','Injected delay at chunk '+master.injected_delay.chunk+': '+number(master.injected_delay.actual_ms)+' ms (requested '+master.injected_delay.requested_ms+' ms)'));
   const windows=master.lead_windows||[];
   if(windows.length){
    const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
    svg.setAttribute('viewBox','0 0 900 220');svg.style.width='100%';
    const values=windows.flatMap(w=>[w.before_min_us,w.after_min_us,w.before_max_us,w.after_max_us]).filter(Number.isFinite);
    const lo=Math.min(0,...values),hi=Math.max(master.target_lead_us,...values,1);
    const x=w=>55+w.second/Math.max(1,windows[windows.length-1].second)*830;
    const y=v=>195-(v-lo)/(hi-lo)*175;
    function line(x1,y1,x2,y2,color){const l=document.createElementNS(svg.namespaceURI,'line');for(const [k,v] of Object.entries({x1,y1,x2,y2,stroke:color}))l.setAttribute(k,v);svg.append(l)}
    for(let i=0;i<=4;i++){const v=lo+(hi-lo)*i/4;line(55,y(v),885,y(v),'#536174');const label=document.createElementNS(svg.namespaceURI,'text');label.setAttribute('x','2');label.setAttribute('y',y(v)+4);label.setAttribute('fill','currentColor');label.setAttribute('font-size','12');label.textContent=(v/1000).toFixed(0)+' ms';svg.append(label)}
    line(55,y(master.minimum_lead_us),885,y(master.minimum_lead_us),'#e87c7c');
    for(const [key,color] of [['before_min_us','#60a5fa'],['after_min_us','#79bfa8']]){const p=document.createElementNS(svg.namespaceURI,'polyline');p.setAttribute('points',windows.filter(w=>Number.isFinite(w[key])).map(w=>x(w)+','+y(w[key])).join(' '));p.setAttribute('stroke',color);p.setAttribute('fill','none');p.setAttribute('stroke-width','2');svg.append(p)}
    details.append(tag('h4','Lead reserve over source time'),svg,tag('small','Blue: before commit minimum; green: after commit minimum; red: safety threshold. One-second bins, 0–'+windows[windows.length-1].second+' s.'));
   }
   if(master.recovery)details.append(tag('p','Recovery to 95% target (five consecutive commits): '+(master.recovery.elapsed_ms==null?'Not reached':number(master.recovery.elapsed_ms)+' ms')));
   if(master.failure){details.open=true;details.append(tag('pre',JSON.stringify(master.failure,null,2)))}
   details.append(tag('small','Server clock reserve at SDK handoff; not measured client playback latency. Master timeline uses horizon pacing instead of legacy preroll and catch-up burst.'));
  }
  const guard=run.server_timing?.timestamp_guard;
  if(guard){
   details.append(tag('h4','Sender timestamp guard'));
   details.append(tag('p','Exact step '+(guard.step_us??'—')+' µs · '+guard.checked_intervals+' intervals checked · '+guard.discontinuities+' discontinuities'));
   const fields=e=>[e.chunk,e.phase,e.previous_us??'—',e.expected_us??'—',e.actual_us??'—',e.delta_us??'—',number(e.commit_ms)];
   const headers=['Chunk (0-based)','Phase','Previous µs','Expected µs','Actual µs','Δ µs','Commit ms'];
   if(guard.failure){const warning=tag('p','Guard stopped playback: '+guard.failure.reason);warning.className='error';details.open=true;details.append(warning,table(headers,[fields(guard.failure)]))}
   if(guard.startup?.length){const startup=tag('details','');startup.append(tag('summary','First '+guard.startup.length+' sender timestamps'),table(headers,guard.startup.map(fields)));details.append(startup)}
  }
  const endpoints=run.endpoints||[];
  details.append(tag('h4','Receiver timestamp diagnostics'));
  if(!endpoints.some(r=>r.timestamp_diagnostics)){details.append(tag('p','Detailed timestamp records unavailable for this run.'))}
  else{
   details.append(table(['Endpoint','Comparisons','Errors','Gaps','Overlaps','Max abs Δ ms','Omitted'],endpoints.map(r=>{const d=r.timestamp_diagnostics||{};return [r.endpoint,d.comparisons??'—',r.timestamp_errors??'—',d.gaps??'—',d.overlaps??'—',number(d.max_abs_delta_us/1000),d.omitted_events??'—']})));
   const events=[];for(const r of endpoints){const d=r.timestamp_diagnostics||{},list=[...(d.events||[])];if(d.worst_event&&!list.some(e=>e.callback===d.worst_event.callback))list.push(d.worst_event);for(const e of list)events.push([r.endpoint,e.callback,number(e.source_ms/1000),e.kind,e.expected_us,e.actual_us,number(e.delta_us/1000)])}
   if(events.length)details.append(table(['Endpoint','Callback','Source s','Kind','Expected µs','Actual µs','Δ ms'],events));else details.append(tag('p','No timestamp discontinuities recorded.'));
  }
  details.append(tag('small','Receiver timestamps and server pacing are distinct measurements; no physical playback timing is inferred.'));root.append(details);
 }
 wrap.append(root);
}
let lastProtocolRendered=null;
function protocolCompare(result){const wrap=el('protocolCompare');const signature=result?.mode==='protocol'?JSON.stringify(result):null;if(signature===lastProtocolRendered)return;lastProtocolRendered=signature;wrap.replaceChildren();if(result?.mode!=='protocol')return;const table=document.createElement('table');const headers=['Pipeline','Result','Frames received','PCM match','Timestamp errors','Elapsed s','Package W','Package J'];const head=document.createElement('tr');for(const h of headers)head.append(tag('th',h));table.append(head);for(const run of result.runs||[]){const rows=run.endpoints||[],energy=Object.values(run.system_energy?.zones||{}).filter(z=>z.name?.startsWith('package-'));const number=v=>typeof v==='number'?v.toFixed(3):'—';const cells=[run.render_mode+(run.sweep_case?' · '+run.sweep_case.lead_ms+'/'+run.sweep_case.delay_ms+' ms':'')+' · #'+(run.repetition||1),run.experiment_outcome?.toUpperCase()||(run.qualified?'PASS':('FAIL '+(run.error||run.engine?.error||''))),rows.length?rows.map(r=>r.frames).join(' / '):'—',rows.some(r=>r.pcm_match!==undefined)?(rows.every(r=>r.pcm_match)?'Exact':'Mismatch'):'—',rows.length?rows.reduce((a,r)=>a+r.timestamp_errors,0):'—',number(run.elapsed_s),energy.length?number(energy.reduce((a,z)=>a+z.mean_w,0)):'—',energy.length?number(energy.reduce((a,z)=>a+z.joules,0)):'—'];const tr=document.createElement('tr');for(const cell of cells)tr.append(tag('td',String(cell)));table.append(tr)}for(const skip of result.skipped||[]){const tr=document.createElement('tr');for(const cell of [skip.render_mode,'SKIPPED · '+skip.reason,'—','—','—','—','—','—'])tr.append(tag('td',cell));table.append(tr)}const scroll=document.createElement('div');scroll.style.overflowX='auto';scroll.append(table);wrap.append(scroll);
if(result.sweep){
 const matrix=document.createElement('table'),head=document.createElement('tr'),delays=[...new Set((result.runs||[]).map(r=>r.sweep_case?.delay_ms).filter(Number.isFinite))].sort((a,b)=>a-b);head.append(tag('th','Lead / delay (ms)'));for(const delay of delays)head.append(tag('th',String(delay)));matrix.append(head);
 for(const lead of [...new Set((result.runs||[]).map(r=>r.sweep_case?.lead_ms).filter(Number.isFinite))].sort((a,b)=>a-b)){const tr=document.createElement('tr');tr.append(tag('th',String(lead)));for(const delay of delays){const cases=(result.runs||[]).filter(r=>r.sweep_case?.lead_ms===lead&&r.sweep_case?.delay_ms===delay);const good=cases.filter(r=>['pass','expected_fail'].includes(r.experiment_outcome)).length;const cell=tag('td',cases.length?good+'/'+cases.length+' '+(cases.every(r=>r.experiment_outcome==='expected_fail')?'EXPECTED FAIL':cases.every(r=>r.experiment_outcome==='pass')?'PASS':'CHECK'):'—');tr.append(cell)}matrix.append(tr)}wrap.append(tag('h3','Latency qualification matrix'),matrix);
}protocolDiagnostics(result,wrap);}
function stressView(d){const s=d.stress||{},e=d.engine||{},p=s.latest||{};el('stressStart').disabled=!token||s.active||!e.available||e.active||d.test?.active||d.sync?.active||d.acoustic?.active||d.updater?.running||d.terminal?.active;el('protocolStart').disabled=el('protocolAll').disabled=el('netStart').disabled=el('stressStart').disabled;el('stressStop').disabled=!token||!s.active;el('stressLive').textContent=s.active?(p.protocol_mode?'Protocol · '+p.protocol_mode+' · '+p.completed+'/'+p.total+' completed · '+(p.frames_received??0)+' / '+(p.expected_frames??'—')+' frames per endpoint':p.skew_ms!==undefined?'Virtual model · '+p.chunks+' chunks · skew '+p.skew_ms+' ms · late '+p.late+' · outage '+p.outage:'Running · '+(p.chunks??0)+' chunks · buffer '+(p.buffer_ms??0)+' ms · slip '+(p.slip_ms??0)+' ms'):'Idle';el('stressFill').value=p.protocol_mode?100*(p.completed+(p.expected_frames&&p.completed<p.total?Math.min(1,p.frames_received/p.expected_frames):0))/p.total:Math.min(100,100*(p.buffer_ms??0)/stressCapacity);el('stressResult').textContent=s.result?JSON.stringify(s.result,null,2):'';protocolCompare(s.result);const link=el('stressDownload'),id=s.result?.id;const valid=!s.active&&typeof id==='string'&&/^[a-f0-9]{32}$/.test(id);link.hidden=!valid;if(valid){link.href='/api/stress/result/'+id;link.download='opensurround-benchmark-'+id+'.json';}else{link.removeAttribute('href');}}
let refreshTimer=null,refreshBusy=false,refreshAgain=false,lastFullRefresh=0,lastStressActive=false;
const quietControl=el('quietBenchmark');
try{quietControl.checked=localStorage.getItem('opensurround.quietBenchmark')==='true'}catch(e){}
function scheduleRefresh(){clearTimeout(refreshTimer);refreshTimer=setTimeout(refresh,document.hidden?30000:quietControl.checked?10000:3000)}
quietControl.onchange=()=>{try{localStorage.setItem('opensurround.quietBenchmark',String(quietControl.checked))}catch(e){}refresh()};
document.addEventListener('visibilitychange',()=>{if(!document.hidden)refresh()});
window.addEventListener('hashchange',()=>refresh());
async function refresh(){clearTimeout(refreshTimer);if(refreshBusy){refreshAgain=true;return}refreshBusy=true;try{
const page=location.hash||'#overview';
const light=quietControl.checked&&['#stress','#energy','#overview'].includes(page)&&lastFullRefresh>0&&lastStressActive;
const response=await fetch(light?'/api/status/light':'/api/status',{cache:'no-store'});if(!response.ok)throw Error(response.status);const d=await response.json();
el('pollingStatus').textContent=(light?'Light telemetry':quietControl.checked?'Full status':'Normal')+' · '+(document.hidden?'30':quietControl.checked?'10':'3')+' s';
if(light){token=d.token||'';energyView(d);lastStressActive=!!d.stress?.active;
 // Never enable start controls from a partial response. Refresh full status on completion.
 stressView({...d,engine:{available:false}});
 if(!lastStressActive){lastFullRefresh=0;refreshAgain=true}
 return}

lastFullRefresh=Date.now();lastStressActive=!!d.stress?.active;
energyView(d);token=d.token||"";terminalView(d);stressView(d);updateView(d);const j=d.test;const e=d.engine||{};currentEngine=e;el("hostReboot").disabled=el("hostShutdown").disabled=powerPending||!token||!d.host_power?.enabled||d.host_power?.pending||!e.available||e.active||j.active||d.sync.active||d.acoustic.active||d.updater?.running;if(e.available&&el("calEndpoint").options.length===0){for(const n of e.endpoints){const o=tag("option",n.name+" · "+(n.player||n.client_id));o.value=n.client_id;el("calEndpoint").append(o)}fillCalibration();el("calLead").value=e.buffer_lead_ms}el("calApply").disabled=!token||!e.available||e.active||j.active;el("leadApply").disabled=el("calApply").disabled;el('engineState').textContent=e.available?('Persistent engine · '+(e.active?'Playing':'Idle')+' · '+e.connected_count+' connected · '+(e.result?.state||'No completed test')):'Legacy test mode · '+(e.error||'Engine unavailable');el('speakerControls').replaceChildren();for(const [i,name] of ['FL','FR','C','LFE','SL','SR','HL','HR'].entries()){const b=tag('button',name);b.disabled=!token||!e.available||e.active||j.active||!e.endpoints.some(n=>n.connected&&n.channels.includes(i));b.onclick=()=>action('audio',i);const pos=[[1,1],[5,1],[3,1],[5,2],[1,5],[5,5],[2,3],[4,3]][i];b.style.gridColumn=pos[0];b.style.gridRow=pos[1];el('speakerControls').append(b)}const seat=tag('span','Listening position');seat.className='roomLabel';seat.style.gridColumn='2 / 5';seat.style.gridRow='5';el('speakerControls').append(seat);telemetry(d.monitor,d.system_energy);acousticView(d.acoustic,j.active||e.active);syncView(d.sync,d.acoustic,e,j);fitOptions(e);el('fitAcousticStart').disabled=!token||!e.available||e.active||j.active||d.acoustic.active||d.sync.active||d.updater?.running||!el('fitEndpoint').value;el('job').textContent=e.active?'Audio engine test running':j.kind?j.kind+' · '+(j.active?(j.stopping?'Stopping':'Running'):'Exit code '+j.exit_code):'No managed test';el('joblog').textContent=e.available&&(!j.active&&j.kind!=='devicefit')?(d.engine_log||''):d.test_log||'';el('audio').disabled=!token||j.active||(e.available?(e.active||!e.connected_count):d.listening!==false);el('fit').disabled=!token||j.active||e.active;el('stop').disabled=!token||(!j.active&&!e.active)||j.stopping;
el('status').textContent=(d.listening===null?'Audio listener unknown':d.listening?'Audio listener online':'Audio listener offline')+' · '+Object.keys(d.sockets).length+' TCP peers · '+d.time;
nodeUpdateView(d);const p=d.network_policy||{};if(j.kind==='native'){nativeReport={job:j,server_log:d.native_report||d.test_log};el('nativeLog').textContent=(j.active?'Waiting / streaming':'Exit code '+j.exit_code)+'\n'+(d.test_log||'');}const nativeBlockers=[!token&&'Sign in as administrator',!p.active&&'Network policy inactive',!p.native_rtp&&'Enable Native RTP in Network Access',j.active&&'Dashboard test running',e.active&&'Audio engine active',d.sync.active&&'Synchronization test active',d.acoustic.active&&'Acoustic test active',d.stress?.active&&'Stress test active',d.updater?.running&&'Server update running',d.node_updates?.serving&&'Stop node update distribution'].filter(Boolean);el('nativeStart').disabled=nativeBlockers.length>0;el('nativeBlockers').textContent=nativeBlockers.join(' · ');if(j.kind==='native'){const events=(d.native_report||d.test_log||'').split('\n').flatMap(line=>{try{return [JSON.parse(line)]}catch{return []}});const stats={};for(const ev of events)Object.assign(stats,ev);if(!j.active&&j.exit_code!==0&&stats.event!=='negotiation_timeout'&&stats.event!=='socket_error')stats.event='failed';const labels={listening:'Listening for node',waiting:'Waiting for clock / session',clock_exchange:'Clock exchange received',session_offer:'Session offer sent',ready_ack:'Node ready',streaming:'Streaming PCM',stream_progress:'Streaming PCM',complete:'Sender complete',negotiation_timeout:'Negotiation timed out',socket_error:'UDP socket error',failed:'Master exited with error'};el('nativeDiagnostics').textContent=[labels[stats.event]||'Starting master',stats.bind?'Bind '+stats.bind+' → '+stats.peer:'', 'Clock requests: '+(stats.clock_requests??0),'Clock responses: '+(stats.clock_responses??0),'Session offers: '+(stats.session_offers??0),'Ready ACK: '+(stats.ready??0),stats.sent_packets!==undefined?'Packets sent: '+stats.sent_packets:'',stats.reason||stats.error||'',!j.active?'Exit code: '+j.exit_code:''].filter(Boolean).join(' · ')}else{el('nativeDiagnostics').textContent='No native test yet'}el('nativeStop').disabled=!token||!j.active||j.kind!=='native';el('policyStatus').textContent=p.available?(p.active?'Packet filter active':'Packet filter inactive')+' · '+(p.discovery?'Discovery open':'Discovery closed')+' · Internet '+(p.internet?'on':'off')+' · Native RTP '+(p.native_rtp?'on':'off'):(p.error||'Policy unavailable');el('policyMacs').textContent=(p.macs||[]).join(' · ');for(const b of el('policyControls').querySelectorAll('button'))b.disabled=!token||!p.available||!p.active||j.active||(e.available?e.active:d.listening!==false);
el('nodes').replaceChildren();for(const n of d.endpoints){const a=tag('article','');const live=e.endpoints?.find(x=>x.client_id===n.client_id);a.append(tag('strong',n.name+' · '+(live?.player||n.player||'Unknown')),tag('p',live?(live.connected?'Connected':'Offline')+' · '+live.connects+' connects / '+live.disconnects+' disconnects':'Historical diagnostics'),tag('p','Channels: '+n.channels.join(', ')+' | ID: '+(n.client_id||'name matching')),tag('p',e.available?'Last connected: '+(live?.last_connected?new Date(live.last_connected*1000).toLocaleTimeString():'—'):'Late chunks: '+n.late_chunks_in_tail+' · disconnects: '+n.disconnects_in_tail+' (log tail)'),tag('small',e.available?'Live connection state from engine; legacy log counters are historical':n.last_summary||'No audio summary in log tail'));el('nodes').append(a)}
const table=tag('table','');const header=tag('tr','');for(const h of ['IP / MAC','TCP','Send-Q (bytes)','RSSI','TX / RX','Retries / failed','Wi-Fi state','Policy'])header.append(tag('th',h));table.append(header);
const rows=[...d.stations];for(const ip of Object.keys(d.sockets))if(!rows.some(s=>s.ip===ip))rows.push({ip});for(const s of rows){const t=d.sockets[s.ip];const tr=tag('tr','');for(const v of [(s.ip||'Unknown IP')+' / '+(s.mac||'—'),t?'Connected':'—',t?t.send_q:'—',s.signal||'—',(s['tx bitrate']||'—')+' / '+(s['rx bitrate']||'—'),(s['tx retries']||'—')+' / '+(s['tx failed']||'—'),s.authorized==='yes'?'Authorized':s.associated==='yes'?'Associated':'Unknown / pending',p.active&&s.mac?((p.macs||[]).includes(s.mac)?'Approved MAC':'Restricted'):'—'])tr.append(tag('td',v));table.append(tr)}el('network').replaceChildren(table);el('events').textContent=d.events.join('\n')||'No matching events';el('errors').textContent=Object.entries(d.errors).filter(([k,v])=>v).map(([k,v])=>k+': '+v).join(' | ');
}catch(e){el('status').textContent='Dashboard refresh failed: '+e}finally{refreshBusy=false;if(refreshAgain){refreshAgain=false;refreshTimer=setTimeout(refresh,0)}else scheduleRefresh()}}refresh();

function navigateDashboard(){const groups={overview:['overview'],speakers:['speakers','Calibration','Tests','Configured endpoints'],access:['access','diagnostics'],stress:['stress'],acoustic:['acoustic'],sync:['sync'],fitAcoustic:['fitAcoustic'],energy:['energy'],history:['history','Recent events'],maintenance:['maintenance','updates','hostPower'],appearance:['appearance']};const requested=location.hash.slice(1);const page=Object.keys(groups).find(k=>groups[k].includes(requested))||'overview';for(const heading of document.querySelectorAll('body > h2')){const show=groups[page].includes(heading.id||heading.textContent);heading.hidden=!show;for(let n=heading.nextElementSibling;n&&n.tagName!=='H2'&&n.tagName!=='SCRIPT'&&n.id!=='errors';n=n.nextElementSibling)n.hidden=!show;}for(const link of document.querySelectorAll('nav a')){if(link.hash==='#'+page)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current');}window.scrollTo(0,0);}

const appearanceDefaults={nav:'left',ui:'Manrope',mono:'IBM Plex Mono',bg:'grid',density:'comfortable',width:'75%'};
const appearanceChoices={nav:['top','left','right','bottom'],ui:['Manrope','Inter'],mono:['IBM Plex Mono','JetBrains Mono'],bg:['gradient','grid','blueprint','cinematic'],density:['comfortable','compact'],width:['75%','85%','100%']};
let appearance={...appearanceDefaults};
try{const stored=JSON.parse(localStorage.getItem('opensurround.appearance.v1')||'{}');for(const key of Object.keys(appearanceChoices))if(appearanceChoices[key].includes(stored?.[key]))appearance[key]=stored[key]}catch(e){}
function applyAppearance(){document.body.dataset.nav=appearance.nav;document.documentElement.dataset.bg=appearance.bg;document.documentElement.style.setProperty('--ui-font','"'+appearance.ui+'",system-ui,sans-serif');document.documentElement.style.setProperty('--mono-font','"'+appearance.mono+'",ui-monospace,monospace');document.documentElement.style.setProperty('--space',appearance.density==='compact'?'10px':'16px');document.documentElement.style.setProperty('--content-width',appearance.width);try{localStorage.setItem('opensurround.appearance.v1',JSON.stringify(appearance))}catch(e){}renderAppearance();}
function renderAppearance(){const root=el('appearanceOptions');root.replaceChildren();for(const [key,choices] of Object.entries(appearanceChoices)){root.append(tag('h3',({nav:'Navigation position',ui:'Interface font',mono:'Technical font',bg:'Background',density:'Layout density',width:'Content width'})[key]));const row=tag('div','');row.className='choiceRow';for(const choice of choices){const b=tag('button',choice);b.type='button';b.setAttribute('aria-pressed',String(appearance[key]===choice));if(key==='bg'){const swatch=tag('span','');swatch.className='bgPreview '+choice;b.prepend(swatch)}if(key==='ui'||key==='mono')b.style.fontFamily='"'+choice+'",'+(key==='ui'?'sans-serif':'monospace');b.onclick=()=>{appearance[key]=choice;applyAppearance();};row.append(b)}root.append(row)}el('fontNotice').textContent='Fonts are served locally when installed on the server, or use locally installed browser fonts and system fallbacks. No third-party browser requests.';}
el('appearanceReset').onclick=()=>{appearance={...appearanceDefaults};applyAppearance()};applyAppearance();

window.addEventListener('hashchange',navigateDashboard);navigateDashboard();

function historyMetricLabel(key){
 const fixed={temperature_c:'CPU temperature',cpu_percent:'CPU usage',memory_used:'Memory used',memory_total:'Total memory',disk_free:'Free disk space'};
 if(fixed[key])return fixed[key];
 if(historySensorLabels.has(key))return historySensorLabels.get(key);
 if(key.startsWith('thermal:')){
  const parts=key.split(':'),driver=parts[1],label=parts[parts.length-1];
  if(driver==='acpitz')return 'ACPI thermal zone';
  if(driver.startsWith('iwlwifi'))return 'Wi-Fi radio temperature';
  if(driver==='coretemp'&&label==='temp2_input')return 'CPU temperature sensor 2';
  if(driver==='coretemp'&&label==='temp4_input')return 'CPU temperature sensor 4';
  return thermalLabel({driver,label});
 }
 if(key.startsWith('service:')){const parts=key.split(':');return parts[1].split('/').pop().replace('opensurround-','').replace('.service','')+' · '+(parts[2]==='memory_bytes'?'memory':'CPU')}
 if(key.startsWith('diskio:'))return key.slice(7).replaceAll(':',' · ').replaceAll('_',' ');
 if(key.startsWith('frequency:'))return 'CPU '+key.slice(10).replace(/^cpu/,'')+' frequency';
 if(key.startsWith('throttle:'))return key.slice(9).replaceAll('_',' ');
 return key;
}

const alertDefaults={cpu:80,wifi:75,ssd:60,ram:90,disk:10};
let alertLimits={...alertDefaults},lastHealth=null;
try{const stored=JSON.parse(localStorage.getItem('opensurround.alerts.v1')||'{}');for(const k of Object.keys(alertDefaults))if(Number.isFinite(stored[k])&&stored[k]>=1&&stored[k]<=100)alertLimits[k]=stored[k]}catch(e){}
function setupAlertSettings(){const root=el('alertSettings');for(const [key,name] of Object.entries({cpu:'CPU warning °C',wifi:'Wi-Fi warning °C',ssd:'SSD warning °C',ram:'RAM used warning %',disk:'Free disk warning %'})){const label=tag('label',name+' '),input=tag('input','');input.type='number';input.min=1;input.max=100;input.value=alertLimits[key];input.onchange=()=>{const n=Number(input.value);if(!Number.isFinite(n)||n<1||n>100){input.value=alertLimits[key];return}alertLimits[key]=n;try{localStorage.setItem('opensurround.alerts.v1',JSON.stringify(alertLimits))}catch(e){}if(lastHealth)resourceView(lastHealth)};label.append(input);const p=tag('p','');p.append(label);root.append(p)}}
function resourceView(d){lastHealth=d;const v=d.system_energy||{},storage=d.storage_health||{},alerts=[];const check=(condition,message)=>{if(condition)alerts.push(message)};
 const num=(x,digits=1)=>Number.isFinite(x)?x.toFixed(digits):'—';
 function resourceTable(id,headers,rows){const root=el(id);root.replaceChildren();if(!rows.length){root.textContent='No supported measurements available';return}const wrap=tag('div','');wrap.className='hardwareTable';const table=tag('table',''),head=tag('tr','');for(const h of headers)head.append(tag('th',h));table.append(head);for(const row of rows){const tr=tag('tr','');for(const value of row)tr.append(tag('td',String(value)));table.append(tr)}wrap.append(table);root.append(wrap)}
 resourceTable('serviceResources',['Service','CPU (% one core)','Memory (MiB)'],Object.values(v.services||{}).map(r=>[r.name,num(r.cpu_one_core_pct),num(Number.isFinite(r.memory_bytes)?r.memory_bytes/1048576:null)]));
 resourceTable('diskResources',['Disk','Read MiB/s','Write MiB/s','Read ms','Write ms','Busy %'],Object.entries(v.disk_io||{}).map(([k,r])=>[k,num(Number.isFinite(r.read_bytes_s)?r.read_bytes_s/1048576:null,2),num(Number.isFinite(r.write_bytes_s)?r.write_bytes_s/1048576:null,2),num(r.read_latency_ms,2),num(r.write_latency_ms,2),num(r.busy_pct)]));
 check(!v.available,'System telemetry unavailable or stale');check(!storage.available,'Optional SMART telemetry unavailable or stale');
 check(Number.isFinite(v.temperature_c)&&v.temperature_c>=alertLimits.cpu,'CPU temperature exceeds warning threshold');
 for(const t of v.thermal_sensors||[])check(t.driver.startsWith('iwlwifi')&&t.temperature_c>=alertLimits.wifi,'Wi-Fi temperature exceeds warning threshold');
 check(v.memory_total>0&&100*v.memory_used/v.memory_total>=alertLimits.ram,'Memory usage exceeds warning threshold');check(v.disk_total>0&&100*v.disk_free/v.disk_total<=alertLimits.disk,'Free filesystem space below warning threshold');
 for(const disk of storage.devices||[]){check(disk.passed===false,'SMART FAILED: '+disk.device);check(!disk.available,'SMART unavailable: '+disk.device);check(Number.isFinite(disk.temperature_c)&&disk.temperature_c>=alertLimits.ssd,'Storage temperature exceeds warning threshold: '+disk.device)}
 for(const [k,n] of Object.entries(v.throttle_increases||{}))check(n>0,'Thermal throttle counter increased: '+k+' (+'+n+')');
 for(const id of ['overviewAlerts','hardwareAlerts']){const root=el(id);root.replaceChildren();if(!alerts.length)root.textContent='No current threshold warnings';for(const a of alerts){const p=tag('p',a);p.className='error';root.append(p)}}
}
setupAlertSettings();

let hardwareRequest=0;
async function hardwareHistory(){
 const request=++hardwareRequest;
 const hours=Number(el('hardwareHours').value),metric=el('hardwareMetric').value;
 const legend=el('hardwareLegend'),warnings=el('smartWarnings'),canvas=el('hardwareChart'),g=canvas.getContext('2d');
 try{
  const response=await fetch('/api/hardware/history/'+hours,{cache:'no-store'});if(!response.ok)throw Error(response.status);
  const d=await response.json();if(request!==hardwareRequest)return;const baseline=d.low_load_baseline||{};el('idleBaseline').textContent=baseline.available?'Low-load package baseline: '+baseline.mean_w.toFixed(3)+' W ('+baseline.samples+' samples; CPU ≤10%, not verified idle)':'Low-load package baseline: insufficient samples';
  g.clearRect(0,0,canvas.width,canvas.height);legend.replaceChildren();warnings.replaceChildren();
  const series=new Map(),add=(key,ts,value)=>{if(!Number.isFinite(value))return;if(!series.has(key))series.set(key,[]);series.get(key).push([ts,value])};
  const match=k=>metric==='thermal'?(k==='temperature_c'||k.startsWith('thermal:')):metric==='cpu'?k==='cpu_percent':metric==='memory'?k==='memory_used':metric==='frequency'?k.startsWith('frequency:'):metric==='throttle'?k.startsWith('throttle:'):metric==='space'?k==='disk_free':metric==='servicecpu'?k.startsWith('service:')&&k.endsWith(':cpu_one_core_pct'):metric==='serviceram'?k.startsWith('service:')&&k.endsWith(':memory_bytes'):metric==='diskrate'?k.startsWith('diskio:')&&k.endsWith('_bytes_s'):metric==='disklatency'?k.startsWith('diskio:')&&k.endsWith('_latency_ms'):false;
  const scale=metric==='memory'||metric==='space'?1073741824:metric==='serviceram'||metric==='diskrate'?1048576:1;
  for(const [ts,k,avg] of d.rows||[])if(match(k))add(k,ts,avg/scale);
  for(const [id,disk] of Object.entries(d.storage||{})){
   for(const sample of disk.samples||[])if(metric==='storage')add((sample.model||sample.device)+' '+id.slice(0,6),sample.timestamp,sample.temperature_c);
   for(const w of disk.warnings||[])warnings.append(tag('p',new Date(w.timestamp*1000).toLocaleString()+' · '+(disk.samples?.[0]?.model||id)+' · '+w.metric+' increased '+w.previous+' → '+w.current));
  }
  if(!warnings.children.length)warnings.textContent=d.available?'No increases observed in selected history (requires multiple valid samples).':'History unavailable';
  const values=[...series.values()].flat().map(x=>x[1]);if(!values.length){legend.textContent='No samples for this metric yet';return}
  const W=canvas.width,H=canvas.height,left=64,right=W-15,top=24,bottom=H-30,end=Date.now()/1000,start=end-hours*3600;
  const requestedScale=el('hardwareScale').value;
  let actualScale=requestedScale,lo=Infinity,hi=-Infinity;
  for(const v of values){lo=Math.min(lo,v);hi=Math.max(hi,v)}
  // A true logarithmic axis cannot represent zero or negative samples.
  if(actualScale==='log'&&lo<=0)actualScale='auto';
  const transform=v=>actualScale==='log'?Math.log10(v):v;
  const inverse=v=>actualScale==='log'?10**v:v;
  let min=transform(lo),max=transform(hi);
  if(actualScale==='linear'){min=Math.min(0,min);max=Math.max(0,max);if(max===min)max=min+1}
  else if(actualScale==='log'){const pad=Math.max((max-min)*.08,.05);min-=pad;max+=pad}
  else {
   const floorSpan=metric==='thermal'||metric==='storage'?10:metric==='cpu'||metric==='servicecpu'?10:metric==='frequency'?100:Math.max(Math.abs(hi)*.05,.001);
   const span=Math.max((hi-lo)*1.16,floorSpan),mid=(hi+lo)/2;
   min=mid-span/2;max=mid+span/2;
   if(metric!=='thermal'&&metric!=='storage'&&lo>=0)min=Math.max(0,min);
   if(metric==='cpu')max=Math.min(100,max);
   if(max<=min)max=min+1;
   // Round temperature bounds to readable 5-degree intervals.
   if(metric==='thermal'||metric==='storage'){min=Math.floor(min/5)*5;max=Math.ceil(max/5)*5}
  }
  const x=t=>left+(t-start)/(end-start)*(right-left),y=v=>bottom-(transform(v)-min)/(max-min)*(bottom-top);
  const palette=['#60a5fa','#79bfa8','#e9b55f','#c4a5ed','#f58e8e','#8fcbe0'];
  g.font='12px system-ui';g.fillStyle='#a7b5c8';
  for(let i=0;i<5;i++){const value=inverse(min+(max-min)*i/4);const label=Math.abs(value)>=1000?value.toFixed(0):Math.abs(value)>0&&Math.abs(value)<.01?value.toExponential(1):Number(value.toPrecision(4)).toString();g.fillText(label,4,y(value));g.strokeStyle='#344256';g.beginPath();g.moveTo(left,y(value));g.lineTo(right,y(value));g.stroke()}
  g.save();g.beginPath();g.rect(left,top,right-left,bottom-top);g.clip();
  for(const b of d.benchmarks||[]){const windows=b.pipeline_windows?.filter(w=>Number.isFinite(w.started)&&Number.isFinite(w.finished))||[];for(const w of windows.length?windows:[b]){if(!Number.isFinite(w.started)||!Number.isFinite(w.finished)||w.finished<start||w.started>end)continue;g.fillStyle='#79bfa81a';g.fillRect(x(w.started),top,Math.max(1,x(w.finished)-x(w.started)),bottom-top);g.fillStyle='#a7b5c8';g.fillText(w.render_mode||b.mode||'benchmark',Math.max(left,x(w.started))+3,top+12)}}
  let idx=0;for(const [key,points] of series){const color=palette[idx++%palette.length];g.strokeStyle=color;g.lineWidth=2;g.beginPath();let prev=null;for(const [ts,v] of points){if(prev===null||ts-prev>(metric==='storage'?900:d.step*2.5))g.moveTo(x(ts),y(v));else g.lineTo(x(ts),y(v));prev=ts}g.stroke();const item=tag('span','');item.className='historyLegendItem';item.title=key;const dot=tag('span','');dot.className='historyLegendDot';dot.style.background=color;item.append(dot,tag('span',historyMetricLabel(key)));legend.append(item)}
  g.restore();g.fillStyle='#a7b5c8';g.fillText(new Date(start*1000).toLocaleString(),left,H-7);g.fillText(new Date(end*1000).toLocaleTimeString(),right-75,H-7);
  if(requestedScale==='log'&&actualScale!=='log')legend.append(tag('p','Logarithmic scale requires positive values; using Auto for this dataset.'));
  legend.append(tag('p',({thermal:'°C',cpu:'%',memory:'GiB',frequency:'MHz',throttle:'Cumulative counters (not proof of active throttling)',storage:'°C',space:'GiB',servicecpu:'% of one core',serviceram:'MiB',diskrate:'MiB/s',disklatency:'ms'})[metric]+' · '+(actualScale==='auto'?'Auto scale':actualScale==='log'?'Logarithmic scale':'Linear zero-based scale')));
 }catch(e){if(request===hardwareRequest)legend.textContent='Hardware history unavailable: '+e.message}
}
el('hardwareRefresh').onclick=hardwareHistory;el('hardwareHours').onchange=hardwareHistory;el('hardwareMetric').onchange=hardwareHistory;el('hardwareScale').onchange=hardwareHistory;
window.addEventListener('hashchange',()=>{if(location.hash==='#energy'&&!el('quietBenchmark').checked)hardwareHistory()});if(location.hash==='#energy'&&!el('quietBenchmark').checked)hardwareHistory();
setInterval(()=>{if(!document.hidden&&location.hash==='#energy'&&!el('quietBenchmark').checked)hardwareHistory()},60000);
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
    from node_updates import NodeUpdates
    node_updates = NodeUpdates(Path.home()/'.local/share/opensurround/node-updates')
    from dashboard_test_controller import TestController
    from engine_client import engine_request, engine_status
    from control_center import Monitor
    from acoustic_lab import AcousticLab
    acoustic = AcousticLab(Path.home() / ".local/share/opensurround/acoustic")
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
    from host_power import request_power
    from stress_controller import StressController
    stress = StressController()
    import threading
    power_lock = threading.RLock()
    power_state = {"pending": False}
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
            with power_lock:
                self.handle_post()

        def handle_post(self):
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
                if power_state["pending"]:
                    raise RuntimeError("Host power action pending")
                if self.path == "/api/stress/stop":
                    stress.stop()
                    self.reply_json({"accepted":True})
                    return
                if stress.active:
                    raise RuntimeError("Cancel local stress benchmark first")
                if self.path == "/api/stress/start":
                    with controller.lock:
                        engine = engine_request(engine_socket)
                        if engine.get("active") or sync.active or acoustic.active or controller.status()["active"] or updater.active():
                            raise RuntimeError("Stop audio and maintenance first")
                        if subprocess.run(["systemctl","--user","is-active","--quiet","opensurround-terminal.service"],timeout=2).returncode == 0:
                            raise RuntimeError("Close maintenance terminal first")
                        stress.start(data)
                    self.reply_json({"accepted":True})
                    return
                if self.path in ("/api/terminal/start", "/api/terminal/stop"):
                    if not a.password_file:
                        raise RuntimeError("Authenticated dashboard required")
                    action = self.path.rsplit("/",1)[1]
                    with controller.lock:
                        if action == "start":
                            engine = engine_request(engine_socket)
                            if engine.get("active") or sync.active or acoustic.active or controller.status()["active"] or updater.active():
                                raise RuntimeError("Stop audio and maintenance first")
                        result = subprocess.run(["systemctl","--user",action,"opensurround-terminal.service"],capture_output=True,text=True,timeout=10)
                        if result.returncode:
                            raise RuntimeError(result.stderr[:400])
                    self.reply_json({"accepted":True})
                    return
                if self.path == "/api/host/power":
                    with controller.lock:
                        engine = engine_request(engine_socket)
                        result = request_power(data.get("action"), data.get("confirmation"), authenticated=bool(a.enable_tests and a.password_file), busy=bool(engine.get("active") or sync.active or acoustic.active or controller.status()["active"] or updater.active()), pending=power_state["pending"])
                        power_state["pending"] = True
                    self.reply_json(result, 202)
                    return
                if self.path in ("/api/update/check","/api/update/apply","/api/update/channel"):
                    with controller.lock:
                        if not a.password_file or sync.active or acoustic.active or controller.status()["active"]:
                            raise RuntimeError("Updater requires password file and idle services")
                        engine = engine_request(engine_socket)
                        if engine.get("active"):
                            raise RuntimeError("Stop audio first")
                        action = self.path.rsplit("/",1)[1]
                        if action == "channel":
                            result = updater.set_channel(update_root,data.get("channel"))
                        elif action == "apply":
                            checked = updater.status()
                            if checked.get("state")!="available" or checked.get("target")!=data.get("target") or checked.get("manual_required") or checked.get("channel")!=updater.selected_channel(update_root):
                                raise ValueError("Check for updates first")
                        if action != "channel":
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
                        sync.start(data.get("cycles",3),data.get("mic_channel",0),level,data.get("purpose","timing"),data.get("fit_channel"),data.get("fit_phase","unlabelled"),data.get("fit_endpoint"),data.get("fit_mode","left"),data.get("broadband_ack",False),data.get("render_mode","prerender"),data.get("pacing","legacy"))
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
                if self.path.startswith("/api/node-updates/"):
                    kind = self.path.rsplit("/",1)[1]
                    with controller.lock:
                        if kind == "stop":
                            result = node_updates.stop()
                        else:
                            engine = engine_status(engine_socket)
                            if controller.status()["active"] or engine.get("active") or sync.active or acoustic.active or stress.status().get("active") or updater.active():
                                raise RuntimeError("Stop audio and diagnostics first")
                            if kind == "fetch":
                                result = node_updates.start_fetch(data.get("channel"))
                            elif kind == "distribute":
                                policy = network_policy()
                                if not policy.get("active"):
                                    raise RuntimeError("Network policy must be active")
                                neighbors = snapshot(config, a.log, a.interface)["stations"]
                                approved = {n["ip"] for n in neighbors if n.get("ip") and n.get("mac") in policy.get("macs",[])}
                                targets = data.get("targets",[])
                                if not isinstance(targets,list) or not all(isinstance(t,str) and t in approved for t in targets):
                                    raise ValueError("Select currently observed approved nodes")
                                result = node_updates.distribute(targets)
                            else:
                                raise ValueError("Unknown node update action")
                    self.reply_json(result)
                    return
                if self.path in ("/api/native/start", "/api/native/stop"):
                    with controller.lock:
                        if self.path.endswith("/stop"):
                            if controller.status()["kind"] != "native":
                                raise RuntimeError("No native test")
                            result = controller.stop()
                        else:
                            engine = engine_status(engine_socket)
                            if sync.active or acoustic.active or engine.get("active") or stress.status().get("active") or updater.active() or node_updates.status().get("serving"):
                                raise RuntimeError("Stop other tests and updates first")
                            policy = network_policy()
                            if not policy.get("active") or not policy.get("native_rtp"):
                                raise RuntimeError("Enable Native RTP access first")
                            result = controller.start_native(data.get("peer"), data.get("seconds",60), data.get("packet_us",5000), data.get("lead_ms",40))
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
            elif self.path in ("/fonts/manrope.ttf", "/fonts/inter.ttf", "/fonts/ibm-plex-mono.ttf", "/fonts/jetbrains-mono.ttf"):
                font = Path.home() / ".local/share/opensurround/fonts" / self.path.rsplit("/", 1)[1]
                try:
                    body, mime = font.read_bytes(), "font/ttf"
                except OSError:
                    self.send_error(404)
                    return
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
            elif self.path == "/api/acoustic/meter":
                self.reply_json(acoustic.meter_status())
                return
            elif self.path in ("/api/hardware/history/1", "/api/hardware/history/24", "/api/hardware/history/168", "/api/hardware/history/720"):
                from system_energy import read_hardware_history
                result = read_hardware_history(int(self.path.rsplit("/", 1)[1]))
                result["benchmarks"] = stress.history()
                from system_energy import low_load_baseline
                result["low_load_baseline"] = low_load_baseline()
                self.reply_json(result)
                return
            elif self.path in ("/api/energy/history/1", "/api/energy/history/24", "/api/energy/history/168"):
                from system_energy import read_history
                self.reply_json(read_history(int(self.path.rsplit("/", 1)[1])))
                return
            elif self.path == "/api/stress/history":
                self.reply_json(stress.history())
                return
            elif self.path.startswith("/api/stress/result/"):
                try:
                    self.reply_json(stress.read(self.path.rsplit("/",1)[1]))
                except (OSError,ValueError):
                    self.send_error(404)
                return
            elif self.path == "/api/status/light":
                from system_energy import read_live, read_storage
                self.reply_json({"stress":stress.status(),"system_energy":read_live(),
                    "storage_health":read_storage(),"token":token if a.enable_tests else None,
                    "light":True})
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
                data.update(test=job, test_log=controller.tail(), native_report=controller.native_report() if job.get('kind') == 'native' else '', token=token if a.enable_tests else None, network_policy=policy, engine=engine, engine_log=engine_log)
                data["node_updates"] = node_updates.status()
                data["monitor"] = monitor.snapshot(data)
                data["acoustic"] = acoustic.status()
                data["sync"] = sync.status()
                update_status = updater.status()
                try:
                    installed = updater.git(update_root,"rev-parse","HEAD",timeout=3)
                except Exception:
                    installed = "unknown"
                try:
                    selected = updater.selected_channel(update_root)
                    source = updater.CHANNELS[selected]
                except (ValueError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
                    selected,source = None,None
                    update_status = {**update_status,"error":str(exc)}
                from system_energy import read_live, read_storage
                data["system_energy"] = read_live()
                data["storage_health"] = read_storage()
                data["stress"] = stress.status()
                terminal_unit = Path.home()/".config/systemd/user/opensurround-terminal.service"
                terminal_active = False
                if terminal_unit.is_file():
                    try:
                        terminal_active = subprocess.run(["systemctl","--user","is-active","--quiet","opensurround-terminal.service"],timeout=2).returncode == 0
                    except (OSError,subprocess.SubprocessError):
                        pass
                data["terminal"] = {"installed":terminal_unit.is_file(),"active":terminal_active}
                data["host_power"] = {"enabled":bool(a.enable_tests and a.password_file),"pending":power_state["pending"]}
                data["updater"] = {**update_status,"installed":installed,"running":updater.active(),"enabled":bool(a.enable_tests and a.password_file),"selected_channel":selected,"source_branch":source}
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
            stress.stop()
            sync.stop()
            acoustic.stop_monitor()
            controller.stop()

if __name__ == "__main__":
    main()
