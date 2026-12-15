"""Serve one staged OWS release on the dedicated endpoint network."""
import argparse
import hashlib
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import re
import shutil

APK = "SendspinLite-OWS.apk"
MANIFEST = "update.json"
MAX_APK = 150 * 1024 * 1024


def validate(directory):
    manifest = directory / MANIFEST
    apk = directory / APK
    if not apk.is_file():
        apk = directory / "OpenSurround-Node-native-signed.apk"
    if manifest.stat().st_size > 65536 or apk.stat().st_size > MAX_APK:
        raise ValueError("Release exceeds size limits")
    raw = manifest.read_bytes()
    data = json.loads(raw)
    if data["package"] != "com.sendspinlite.ows":
        raise ValueError("Wrong package")
    if not re.fullmatch(r"[0-9]+\.[0-9]+-ows\.[0-9]+", data["version"]):
        raise ValueError("Wrong release version")
    if type(data["versionCode"]) is not int or data["versionCode"] < 1:
        raise ValueError("Invalid version code")
    with apk.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if actual != data["sha256"].lower():
        raise ValueError("APK checksum mismatch")
    return raw, apk


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--host", default="10.77.0.1")
    parser.add_argument("--port", type=int, default=8938)
    args = parser.parse_args()
    raw, apk = validate(args.directory.resolve())

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/" + MANIFEST:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(raw)
            elif self.path == "/" + APK:
                with apk.open("rb") as stream:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/vnd.android.package-archive")
                    self.send_header("Content-Length", str(apk.stat().st_size))
                    self.end_headers()
                    shutil.copyfileobj(stream, self.wfile)
            else:
                self.send_error(404)

    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        print(f"OWS update source: http://{args.host}:{args.port}", flush=True)
        print("Keep staged assets unchanged while serving. Clients verify APK signer.", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
