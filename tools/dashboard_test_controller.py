"""Allowlisted local test jobs; never execute browser-supplied commands."""
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

class TestController:
    def __init__(self, root, config, port, logdir, command):
        self.root = Path(root).resolve()
        self.config = Path(config).resolve()
        self.port = port
        self.logdir = Path(logdir).resolve()
        self.command = command
        self.lock = threading.RLock()
        self.process = None
        self.log = None
        self.kind = None
        self.started = None
        self.stopping = False

    def status(self):
        with self.lock:
            code = self.process.poll() if self.process else None
            active = self.process is not None and code is None
            return {"active": active, "kind": self.kind, "exit_code": code,
                    "started": self.started, "stopping": active and self.stopping,
                    "log": str(self.log) if self.log else None}

    def start(self, kind, cycles=2):
        if kind not in ("audio", "devicefit"):
            raise ValueError("Unknown test")
        if type(cycles) is not int or not 1 <= cycles <= 20:
            raise ValueError("Cycles must be 1–20")
        with self.lock:
            if self.status()["active"]:
                raise RuntimeError("A dashboard test is already running")
            python = self.root / ".venv/bin/python"
            if not python.is_file():
                raise RuntimeError("OpenSurround virtual environment missing")
            if kind == "audio":
                output, error = self.command("ss", "-ltnH", f"( sport = :{self.port} )")
                if error or output.strip():
                    raise RuntimeError("Audio port busy or listener check failed")
            self.logdir.mkdir(parents=True, exist_ok=True)
            stamp = str(time.time_ns())
            log = self.logdir / f"{kind}-{stamp}.log"
            args = [str(python), str(self.root / "tools/dashboard_test_worker.py"),
                    kind, "--config", str(self.config), "--cycles", str(cycles),
                    "--wav", str(self.logdir / f"audio-{stamp}.wav"),
                    "--port", str(self.port)]
            with log.open("xb") as f:
                process = subprocess.Popen(args, cwd=self.root, stdout=f,
                                           stderr=subprocess.STDOUT, start_new_session=True,
                                           env={**os.environ, "PYTHONUNBUFFERED":"1"})
            self.process, self.log, self.kind = process, log, kind
            self.started, self.stopping = time.time(), False
            return self.status()

    def start_native(self, peer, seconds=60, packet_us=5000, lead_ms=40):
        import ipaddress
        ip = ipaddress.IPv4Address(peer)
        if ip not in ipaddress.IPv4Network("10.77.0.0/24") or int(ip) & 255 in (0, 1, 255):
            raise ValueError("Select an endpoint on the dedicated AP")
        if type(seconds) is not int or seconds not in (10, 60, 300) or (packet_us, lead_ms) not in ((5000, 40), (2500, 20), (1000, 10)):
            raise ValueError("Unsupported native profile")
        with self.lock:
            if self.status()["active"]:
                raise RuntimeError("A dashboard test is already running")
            binary = self.root / "rust/target/release/session_lab"
            if not binary.is_file():
                raise RuntimeError("Build session_lab first")
            output, error = self.command("ss", "-lunH", "( sport = :5005 )")
            if error or output.strip():
                raise RuntimeError("Native port busy or listener check failed")
            self.logdir.mkdir(parents=True, exist_ok=True)
            log = self.logdir / f"native-{time.time_ns()}.log"
            args = [str(binary), "server", "10.77.0.1:5005", f"{ip}:5006", str(seconds), str(packet_us), str(lead_ms)]
            with log.open("xb") as f:
                self.process = subprocess.Popen(args, cwd=self.root, stdout=f, stderr=subprocess.STDOUT, start_new_session=True)
            self.log, self.kind = log, "native"
            self.started, self.stopping = time.time(), False
            return self.status()

    def stop(self):
        with self.lock:
            if not self.status()["active"]:
                return self.status()
            if not self.stopping:
                self.stopping = True
                self.process.send_signal(signal.SIGINT)
            return self.status()

    def native_report(self):
        """Preserve the complete bounded native run, not only the UI tail."""
        with self.lock:
            if self.kind != "native" or not self.log:
                return ""
            with self.log.open("rb") as f:
                return f.read(1024 * 1024).decode("utf-8", "replace")

    def tail(self):
        with self.lock:
            if not self.log:
                return ""
            with self.log.open("rb") as f:
                f.seek(0, 2)
                f.seek(max(0, f.tell() - 32768))
                return f.read().decode("utf-8", "replace")
