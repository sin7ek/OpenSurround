"""Simulated ALSA input through the real bounded capture worker."""
import io
from pathlib import Path
import sys
import time
from unittest.mock import MagicMock, patch

import numpy as np
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import acoustic_lab
from acoustic_lab import AcousticLab, RATE


def make_lab(tmp_path):
    lab = AcousticLab(tmp_path, tmp_path / "mic.lock")
    lines = ['"Sens Factor =-1.303dB, SERNO: 123"']
    lines.extend(f"{f} 0" for f in (20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000))
    lab.import_profile("\n".join(lines), 90)
    return lab


class TestSPLCapture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp_path = Path(tmp.name)

    def test_spl_capture(self):
        tmp_path = self.tmp_path
        lab = make_lab(tmp_path)
        x = np.rint(.1 * np.sqrt(2) * np.sin(2*np.pi*1000*np.arange(RATE)/RATE) * 8388608).astype(int)
        # First channel is silent, selected second channel has a known 1 kHz RMS.
        raw = b"".join(b"\x00\x00\x00" + int(v).to_bytes(3, "little", signed=True) for v in x)
        process = MagicMock()
        process.stdout = io.BytesIO(raw)
        process.wait.return_value = process.poll.return_value = 0
        with patch.object(acoustic_lab, "detect", return_value=[{"device": "synthetic"}]), \
             patch.object(acoustic_lab.subprocess, "Popen", return_value=process) as popen:
            lab.start_spl(1, 1, 90, 100, "Synthetic anchor")
            deadline = time.monotonic() + 3
            while lab.active and time.monotonic() < deadline:
                time.sleep(.01)
            assert not lab.active
            assert lab.result["state"] == "completed", lab.result
            self.assertAlmostEqual(lab.result["spl"]["levels"]["LCeq_db"], 80, delta=.001)
            assert lab.result["spl"]["channel"] == 1
            assert lab.result["spl"]["orientation"] == 90
            assert lab.result["spl"]["validation"].endswith("not independently validated")
            assert len(lab.result["spl"]["calibration_sha256"]) == 64
            assert popen.call_args.args[0][0] == "arecord"
            assert not list(lab.library.directory.glob("*.json"))


    def test_spl_rejects_invalid_request(self):
        lab = make_lab(self.tmp_path)
        for channel, orientation, offset, provenance in (
            (True, 90, 100, "anchor"), (0, 0, 100, "anchor"),
            (0, 90, None, "anchor"), (0, 90, float("nan"), "anchor"),
            (0, 90, 100, ""), (0, 90, 100, "x"*161),
        ):
            with self.subTest(channel=channel, orientation=orientation, offset=offset, provenance=provenance):
                with patch.object(acoustic_lab, "detect") as detect:
                    with self.assertRaises(ValueError):
                        lab.start_spl(1, channel, orientation, offset, provenance)
                    detect.assert_not_called()
                    self.assertFalse(lab.active)
