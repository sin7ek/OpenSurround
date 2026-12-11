"""Local derived measurement history; never stores microphone audio."""
import json
import os
import re
import tempfile
import time
import uuid
from pathlib import Path


class MeasurementLibrary:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)

    def save(self, response, label=""):
        if not isinstance(label, str) or len(label) > 120:
            raise ValueError("Invalid measurement label")
        if len(list(self.directory.glob("*.json"))) >= 500:
            raise RuntimeError("Measurement library full (500 runs)")
        label = label.strip() or time.strftime("%Y-%m-%d %H:%M:%S") + " | " + response.get("kind", "measurement")
        run = dict(response, id=uuid.uuid4().hex, created=time.time(), label=label)
        self._write(run)
        return run

    def rename(self, run_id, label):
        if not isinstance(label, str) or not label.strip() or len(label) > 120:
            raise ValueError("Invalid measurement label")
        run = self.read(run_id)
        run["label"] = label.strip()
        self._write(run)
        return run

    def protect(self, run_id, protected):
        if type(protected) is not bool:
            raise ValueError("Invalid protection flag")
        run = self.read(run_id)
        run["protected"] = protected
        self._write(run)
        return run

    def _write(self, run):
        fd, tmp = tempfile.mkstemp(dir=self.directory)
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(run, f, allow_nan=False)
            os.replace(tmp, self.directory / (run["id"] + ".json"))
        finally:
            Path(tmp).unlink(missing_ok=True)

    def read(self, run_id):
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
            raise ValueError("Invalid measurement ID")
        return json.loads((self.directory / (run_id + ".json")).read_text())

    def list(self):
        rows = []
        for path in self.directory.glob("*.json"):
            try:
                run = self.read(path.stem)
                rows.append({**{k: run[k] for k in ("id","created","label","kind","correlation")}, "protected": bool(run.get("protected", False))})
            except (OSError, ValueError, KeyError):
                continue
        return sorted(rows, key=lambda x:x["created"], reverse=True)

    def _trash_path(self, run_id):
        if not isinstance(run_id, str) or not re.fullmatch(r"[a-f0-9]{32}", run_id):
            raise ValueError("Invalid measurement ID")
        directory = self.directory / "trash"
        directory.mkdir(mode=0o700, exist_ok=True)
        return directory / (run_id + ".json")

    def trash(self, run_id):
        if self.read(run_id).get("protected"):
            raise ValueError("Protected measurement; unprotect first")
        destination = self._trash_path(run_id)
        if destination.exists():
            raise ValueError("Measurement already in trash")
        os.rename(self.directory / (run_id + ".json"), destination)

    def restore(self, run_id):
        source = self._trash_path(run_id)
        destination = self.directory / (run_id + ".json")
        if destination.exists():
            raise ValueError("Measurement already exists")
        if len(list(self.directory.glob("*.json"))) >= 500:
            raise RuntimeError("Measurement library full (500 runs)")
        os.rename(source, destination)

    def trashed(self):
        directory = self.directory / "trash"
        if not directory.exists():
            return []
        rows = []
        for path in directory.glob("*.json"):
            try:
                run = json.loads(path.read_text())
                rows.append({**{k: run[k] for k in ("id","created","label","kind","correlation")}, "protected": bool(run.get("protected", False))})
            except (OSError, ValueError, KeyError):
                continue
        return sorted(rows, key=lambda x:x["created"], reverse=True)

    def text_export(self, run_id):
        run = self.read(run_id)
        return "* Frequency (Hz) Relative transfer (dB); not SPL; no phase\n" + "".join(
            f"{f:.5f} {db:.5f}\n" for f, db in run["points"])
