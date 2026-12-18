"""No hardware capture: test actual flock across processes and capture workers."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1]/"tools"
sys.path.insert(0, str(TOOLS))
import acoustic_lab
from acoustic_mic_lock import MicrophoneLease


class MicrophoneLeaseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.path = self.directory/"microphone.lock"

    def test_cross_process_release_and_crash(self):
        env = dict(os.environ, PYTHONPATH=str(TOOLS))
        script = ("from acoustic_mic_lock import MicrophoneLease; import sys; "
                  "lease=MicrophoneLease(sys.argv[1]); print('locked', flush=True); sys.stdin.read()")
        with subprocess.Popen([sys.executable, "-c", script, str(self.path)],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, env=env) as child:
            try:
                self.assertEqual(child.stdout.readline(), b"locked\n")
                with self.assertRaisesRegex(RuntimeError, "Microphone is in use"):
                    MicrophoneLease(self.path)
            finally:
                child.kill()
                child.wait(timeout=5)
        MicrophoneLease(self.path).close()
        self.assertTrue(self.path.exists())

    def test_capture_and_monitor_share_lock(self):
        a = acoustic_lab.AcousticLab(self.directory/"a", self.path)
        b = acoustic_lab.AcousticLab(self.directory/"b", self.path)
        data = {"device":"synthetic"}
        release, started = threading.Event(), threading.Event()
        def fake_capture(*args):
            started.set()
            release.wait(5)
        with patch.object(acoustic_lab, "detect", return_value=[data]), \
             patch.object(a, "capture", side_effect=fake_capture), \
             patch.object(b, "monitor_capture", side_effect=fake_capture):
            a.start(1)
            try:
                self.assertTrue(started.wait(2))
                with self.assertRaisesRegex(RuntimeError, "Microphone is in use"):
                    b.start_monitor()
                self.assertFalse(b.active)
            finally:
                release.set()
            deadline = time.monotonic()+3
            while a.active and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertFalse(a.active)
            release.clear()
            started.clear()
            b.start_monitor()
            try:
                self.assertTrue(started.wait(2))
                with self.assertRaisesRegex(RuntimeError, "Microphone is in use"):
                    a.start(1)
            finally:
                release.set()
            deadline = time.monotonic()+3
            while b.active and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertFalse(b.active)
            MicrophoneLease(self.path).close()

    def test_failed_worker_launch_releases_lease(self):
        lab = acoustic_lab.AcousticLab(self.directory/"a", self.path)
        with patch.object(acoustic_lab, "detect", return_value=[{"device":"synthetic"}]), \
             patch.object(threading.Thread, "start", side_effect=RuntimeError("thread failure")):
            with self.assertRaisesRegex(RuntimeError, "thread failure"):
                lab.start_monitor()
        self.assertFalse(lab.active)
        MicrophoneLease(self.path).close()

    def test_insecure_file_refused(self):
        self.path.touch()
        self.path.chmod(0o644)
        with self.assertRaisesRegex(RuntimeError, "Unsafe microphone lock"):
            MicrophoneLease(self.path)


if __name__ == "__main__":
    unittest.main()
