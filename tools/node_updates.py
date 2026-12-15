"""Explicit, local staging of signed Node releases from the fixed GitHub repository."""
import json
import re
import shutil
import tempfile
import threading
from pathlib import Path
from urllib.request import Request, urlopen
from serve_endpoint_updates import validate, APK, MANIFEST, MAX_APK

REPO = "sin7ek/sendspinlite-ows"
API = f"https://api.github.com/repos/{REPO}/releases?per_page=50"
CHANNELS = ("stable", "beta", "development")

def fetch(url, limit):
    with urlopen(Request(url, headers={"User-Agent":"OpenSurround-Node-Manager"}), timeout=30) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Download exceeds limit")
    return data

def candidates(releases, channel):
    if channel not in CHANNELS:
        raise ValueError("Unknown channel")
    for row in releases:
        tag = row.get("tag_name", "")
        if row.get("draft"):
            continue
        dev = bool(re.fullmatch(r"native-dev-[0-9a-f]{40}", tag))
        regular = bool(re.fullmatch(r"v[0-9]+\.[0-9]+-ows\.[0-9]+", tag))
        if not (dev and channel == "development" or regular and channel != "development" and bool(row.get("prerelease")) == (channel == "beta")):
            continue
        names = {a["name"] for a in row.get("assets", [])}
        if {APK, MANIFEST} <= names:
            yield tag

def asset(tag, name):
    return f"https://github.com/{REPO}/releases/download/{tag}/{name}"

class NodeUpdates:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.lock = threading.RLock()
        self.state = {"phase":"idle"}
        self.server = None
        self.release = None
        self.targets = set()
        self.requests = {}
        self.reports = {}

    def status(self):
        with self.lock:
            return {**self.state, "serving":self.server is not None, "targets":sorted(self.targets),
                    "requests":dict(self.requests),"reports":dict(self.reports)}

    def start_fetch(self, channel):
        if channel not in CHANNELS:
            raise ValueError("Unknown channel")
        with self.lock:
            if self.server or self.state["phase"] == "fetching":
                raise RuntimeError("Stop distribution or wait for current download")
            self.state = {"phase":"fetching","channel":channel}
            threading.Thread(target=self._fetch, args=(channel,), daemon=True).start()
            return self.status()

    def _fetch(self, channel):
        try:
            rows = json.loads(fetch(API, 4*1024*1024))
            choices = []
            for tag in candidates(rows, channel):
                raw = fetch(asset(tag, MANIFEST), 65536)
                m = json.loads(raw)
                if m.get("package") != "com.sendspinlite.ows" or type(m.get("versionCode")) is not int:
                    continue
                choices.append((m["versionCode"], tag, raw))
            if not choices:
                raise RuntimeError("No compatible release published for this channel")
            code, tag, raw = max(choices, key=lambda x:x[0])
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(dir=self.directory) as tmp:
                stage = Path(tmp)
                (stage/MANIFEST).write_bytes(raw)
                (stage/APK).write_bytes(fetch(asset(tag, APK), MAX_APK))
                validate(stage)
                final = self.directory / tag
                if not final.exists():
                    stage.rename(final)
                cached_raw, _ = validate(final)
            if cached_raw != raw:
                raise ValueError('Published manifest differs from cached release')
            with self.lock:
                self.release = final
                self.state = {"phase":"ready","channel":channel,"tag":tag,"manifest":json.loads(raw)}
        except Exception as exc:
            with self.lock:
                self.release = None
                self.state = {"phase":"failed","error":str(exc),"channel":channel}

    def distribute(self, targets):
        import ipaddress
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        if not isinstance(targets,list) or not targets or len(targets)>64:
            raise ValueError("Select one or more node IPs")
        ips = {str(ipaddress.IPv4Address(x)) for x in targets}
        if any(ipaddress.IPv4Address(x) not in ipaddress.IPv4Network("10.77.0.0/24") or x.split(".")[-1] in ("0","1","255") for x in ips):
            raise ValueError("Only dedicated AP nodes allowed")
        with self.lock:
            if self.server or self.state["phase"]!="ready" or self.release is None:
                raise RuntimeError("Stage a release first; stop existing distribution")
            raw, apk = validate(self.release)
            manager = self
            class Handler(BaseHTTPRequestHandler):
                def do_POST(self):
                    ip = self.client_address[0]
                    if ip not in ips or self.path != "/status":
                        self.send_error(404)
                        return
                    try:
                        size = int(self.headers.get("Content-Length","0"))
                        if not 0 < size <= 16384:
                            raise ValueError("Invalid status size")
                        report = json.loads(self.rfile.read(size))
                        if not isinstance(report,dict) or report.get("package") != "com.sendspinlite.ows" or type(report.get("versionCode")) is not int:
                            raise ValueError("Invalid report")
                        with manager.lock:
                            manager.reports[ip] = {"versionCode":report["versionCode"],"version":str(report.get("version",""))[:80],"status":str(report.get("status",""))[:300],"owner":report.get("owner") is True}
                        self.send_response(204)
                        self.end_headers()
                    except (ValueError,TypeError):
                        self.send_error(400)

                def do_GET(self):
                    ip = self.client_address[0]
                    if ip not in ips:
                        self.send_error(404)
                        return
                    if self.path not in ("/"+MANIFEST, "/"+APK):
                        self.send_error(404)
                        return
                    with manager.lock:
                        manager.requests[ip] = "Manifest requested" if self.path.endswith(MANIFEST) else "APK download started"
                    self.send_response(200)
                    self.send_header("Cache-Control","no-store")
                    self.send_header("Content-Length",str(len(raw) if self.path.endswith(MANIFEST) else apk.stat().st_size))
                    self.send_header("Content-Type","application/json" if self.path.endswith(MANIFEST) else "application/vnd.android.package-archive")
                    self.end_headers()
                    if self.path.endswith(MANIFEST):
                        self.wfile.write(raw)
                    else:
                        try:
                            with apk.open("rb") as stream:
                                shutil.copyfileobj(stream,self.wfile)
                            with manager.lock:
                                manager.requests[ip]="APK sent; installation unconfirmed"
                        except OSError:
                            with manager.lock:
                                manager.requests[ip]="Download interrupted"
            self.server = ThreadingHTTPServer(("10.77.0.1",8938), Handler)
            self.targets = ips
            self.requests = {ip:"Waiting for managed poll" for ip in ips}
            threading.Thread(target=self.server.serve_forever,daemon=True).start()
            return self.status()

    def stop(self):
        with self.lock:
            server,self.server = self.server,None
        if server:
            server.shutdown()
            server.server_close()
        return self.status()
